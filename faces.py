from __future__ import annotations

import gc
import hashlib
import json
import logging
import math
import os
import shutil
import threading
import time
import urllib.parse
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import psutil
import requests
from PIL import Image, ImageOps
from psycopg2.extras import Json, RealDictCursor

import config
import db

try:  # HEIC/HEIF support
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover
    pass

logger = logging.getLogger("inkpick.faces")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _norm_vec(values) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(arr))
    if n <= 0:
        return arr
    return arr / n


def _prepare_image(path: Path, max_edge: int) -> Image.Image:
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGB")
        max_edge = int(max_edge or 0)
        if max_edge and max(im.size) > max_edge:
            im.thumbnail((max_edge, max_edge), Image.LANCZOS)
        return im.copy()


def _save_face_thumb(img: Image.Image, bbox_px: tuple[float, float, float, float]) -> str:
    w, h = img.size
    x1, y1, x2, y2 = bbox_px
    x1 = max(0.0, min(float(x1), w - 1.0))
    y1 = max(0.0, min(float(y1), h - 1.0))
    x2 = max(x1 + 1.0, min(float(x2), float(w)))
    y2 = max(y1 + 1.0, min(float(y2), float(h)))
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    pad = 0.28 * max(bw, bh)
    crop_box = (
        int(max(0, x1 - pad)),
        int(max(0, y1 - pad)),
        int(min(w, x2 + pad)),
        int(min(h, y2 + pad)),
    )
    if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
        crop_box = (0, 0, w, h)
    crop = img.crop(crop_box)
    crop.thumbnail((256, 256), Image.LANCZOS)
    name = f"{uuid.uuid4().hex}.jpg"
    config.FACE_THUMB_DIR.mkdir(parents=True, exist_ok=True)
    crop.save(config.FACE_THUMB_DIR / name, "JPEG", quality=86, optimize=True)
    return name


def _remove_thumb_name(name: Optional[str]) -> None:
    if not name:
        return
    try:
        p = config.FACE_THUMB_DIR / name
        if p.exists():
            p.unlink()
    except Exception:
        logger.exception("failed to remove face thumbnail %s", name)


def _normalize_bbox(bbox, w: int, h: int) -> list[float]:
    x1, y1, x2, y2 = [float(x) for x in bbox]
    w = max(1, int(w))
    h = max(1, int(h))
    return [
        round(max(0.0, min(1.0, x1 / w)), 6),
        round(max(0.0, min(1.0, y1 / h)), 6),
        round(max(0.0, min(1.0, x2 / w)), 6),
        round(max(0.0, min(1.0, y2 / h)), 6),
    ]


# ---------------------------------------------------------------------------
# 资源保护
# ---------------------------------------------------------------------------


class ResourceGuard:
    def __init__(self) -> None:
        self.last_sample: Optional[dict] = None

    def sample(self) -> dict:
        cpu = float(psutil.cpu_percent(interval=0.2))
        vm = psutil.virtual_memory()
        data = {
            "cpu_percent": round(cpu, 1),
            "memory_percent": round(float(vm.percent), 1),
            "available_mb": round(float(vm.available) / 1048576.0, 1),
        }
        self.last_sample = data
        return data

    def violation(self, settings: dict) -> Optional[str]:
        if not settings.get("resource_guard_enabled", True):
            return None
        try:
            sample = self.sample()
        except Exception:
            return None
        cpu = float(sample["cpu_percent"])
        cpu_threshold = float(settings.get("cpu_threshold_percent") or 80.0)
        if cpu >= cpu_threshold:
            return f"系统 CPU 占用 {cpu:.1f}% ≥ 阈值 {cpu_threshold:.0f}%"
        mem = float(sample["memory_percent"])
        mem_threshold = float(settings.get("memory_threshold_percent") or 85.0)
        if mem >= mem_threshold:
            return f"系统内存占用 {mem:.1f}% ≥ 阈值 {mem_threshold:.0f}%"
        free_mb = float(sample["available_mb"])
        min_free = float(settings.get("min_free_memory_mb") or 0.0)
        if min_free > 0 and free_mb < min_free:
            return f"系统可用内存 {free_mb:.0f} MB < 阈值 {min_free:.0f} MB"
        return None


# ---------------------------------------------------------------------------
# 本地人脸引擎
# ---------------------------------------------------------------------------


def _patch_onnxruntime_threads(threads: int) -> None:
    """Limit InsightFace session threads (ONNX Runtime defaults to all cores)."""
    try:
        import onnxruntime as ort
        from insightface.model_zoo import model_zoo

        base = getattr(model_zoo, "PickableInferenceSession", None)
        if base is None:
            return
        if getattr(base, "_inkpick_thread_patch_done", False) and getattr(base, "_inkpick_threads", None) == int(threads):
            return

        class LimitedSession(base):  # type: ignore[misc, valid-type]
            _inkpick_thread_patch_done = True
            _inkpick_threads = max(1, int(threads))

            def __init__(self, model_path, **kwargs):
                opts = kwargs.pop("sess_options", None) or ort.SessionOptions()
                opts.intra_op_num_threads = max(1, int(threads))
                opts.inter_op_num_threads = 1
                kwargs["sess_options"] = opts
                super().__init__(model_path, **kwargs)

        model_zoo.PickableInferenceSession = LimitedSession
    except Exception:
        logger.warning("无法限制 ONNX Runtime 线程数，将使用默认线程设置", exc_info=True)


def _safe_proxy_label(proxy_url: str) -> str:
    if not proxy_url:
        return "直连"
    try:
        parsed = urllib.parse.urlsplit(proxy_url)
        host = parsed.hostname or ""
        if not host:
            return "已配置代理"
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{host}{port}"
    except Exception:
        return "已配置代理"


# 加速源只下载 InsightFace 检测/识别所需的两个模型文件；官方 zip 里其它
# 关键点/年龄性别模型不在本应用的 allowed_modules 中，下载它们只会浪费流量。
# 每个来源都是 Hugging Face 兼容仓库：<accelerator>/<repo>/resolve/main/<path>。
_MODEL_PACK_FILES = {
    "buffalo_sc": {
        "repo": "WePrompt/buffalo_sc",
        "prefix": "",
        "files": [("det_500m.onnx", 2524817), ("w600k_mbf.onnx", 13616099)],
    },
    "buffalo_s": {
        "repo": "deepghs/insightface",
        "prefix": "buffalo_s",
        "files": [("det_500m.onnx", 2524817), ("w600k_mbf.onnx", 13616099)],
    },
    "buffalo_l": {
        "repo": "deepghs/insightface",
        "prefix": "buffalo_l",
        "files": [("det_10g.onnx", 16923827), ("w600k_r50.onnx", 174383860)],
    },
    "antelopev2": {
        "repo": "Arpit-Bansal/insightface_models",
        "prefix": "antelopev2",
        "files": [("scrfd_10g_bnkps.onnx", 16923827), ("glintr100.onnx", 260665334)],
    },
}
_OFFICIAL_ZIP_SIZES = {
    "buffalo_sc": 14969382,
    "buffalo_s": 127607557,
    "buffalo_l": 288621354,
    "antelopev2": 360662982,
}

_MODEL_DOWNLOAD_STATE_LOCK = threading.Lock()
_MODEL_DOWNLOAD_LOCK = threading.Lock()
_MANUAL_DOWNLOAD_LOCK = threading.Lock()
_MODEL_DOWNLOAD_STATE: dict[str, Any] = {
    "state": "idle",
    "pack": None,
    "source": "",
    "accelerator_url": "",
    "current_file": "",
    "file_index": 0,
    "files_total": 0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "percent": 0.0,
    "speed_bps": 0.0,
    "message": "",
    "error": None,
    "started_at": None,
    "finished_at": None,
}
_MODEL_DOWNLOAD_SPEED = {"t": None, "bytes": 0, "bps": 0.0}


def _model_pack_dir(pack: str) -> Path:
    return config.FACE_MODEL_DIR / "models" / pack


def _model_pack_ready(pack: str) -> bool:
    pack_dir = _model_pack_dir(pack)
    spec = _MODEL_PACK_FILES.get(pack)
    if not spec:
        return pack_dir.is_dir() and any(pack_dir.rglob("*.onnx"))
    try:
        return all(
            (pack_dir / name).is_file() and (pack_dir / name).stat().st_size > 0
            for name, _ in spec["files"]
        )
    except OSError:
        return False


def model_pack_installed(pack: str) -> bool:
    return _model_pack_ready(pack)


def _normalize_proxy_url(proxy_url: str) -> str:
    proxy = str(proxy_url or "").strip()
    if not proxy:
        return ""
    if "://" not in proxy:
        proxy = "http://" + proxy
    parsed = urllib.parse.urlsplit(proxy)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or not parsed.port:
        raise ValueError("模型下载代理格式应为 http://主机:端口")
    return proxy


def _normalize_accelerator_url(accelerator_url: str) -> str:
    url = str(accelerator_url or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("模型下载加速地址仅支持 http:// 或 https://")
    return url.rstrip("/")


def model_download_status() -> dict:
    with _MODEL_DOWNLOAD_STATE_LOCK:
        return dict(_MODEL_DOWNLOAD_STATE)


def _begin_download_state(
    pack: str,
    source: str,
    accelerator_url: str,
    total_bytes: int,
    files_total: int,
    phase: str = "downloading",
    message: str = "准备下载",
) -> None:
    with _MODEL_DOWNLOAD_STATE_LOCK:
        _MODEL_DOWNLOAD_SPEED.update(t=None, bytes=0, bps=0.0)
        _MODEL_DOWNLOAD_STATE.update(
            state=phase,
            pack=pack,
            source=source,
            accelerator_url=accelerator_url,
            current_file="",
            file_index=0,
            files_total=int(files_total),
            downloaded_bytes=0,
            total_bytes=int(total_bytes or 0),
            percent=0.0,
            speed_bps=0.0,
            message=message,
            error=None,
            started_at=time.time(),
            finished_at=None,
        )


def _emit_download(
    downloaded: int,
    total: int,
    *,
    phase: str | None = None,
    current_file: str | None = None,
    file_index: int | None = None,
    files_total: int | None = None,
    message: str | None = None,
) -> None:
    downloaded = max(0, int(downloaded))
    total = max(0, int(total))
    now = time.monotonic()
    with _MODEL_DOWNLOAD_STATE_LOCK:
        state = _MODEL_DOWNLOAD_STATE
        if phase:
            state["state"] = phase
        state["downloaded_bytes"] = downloaded
        state["total_bytes"] = total
        if current_file is not None:
            state["current_file"] = current_file
        if file_index is not None:
            state["file_index"] = int(file_index)
        if files_total is not None:
            state["files_total"] = int(files_total)
        if message is not None:
            state["message"] = message
        if total > 0:
            state["percent"] = round(min(100.0, max(0.0, downloaded * 100.0 / total)), 1)
        elif phase in ("extracting", "done"):
            state["percent"] = 100.0
        if state["state"] == "downloading":
            ref = _MODEL_DOWNLOAD_SPEED
            if ref["t"] is None:
                ref["t"] = now
                ref["bytes"] = downloaded
            else:
                elapsed = now - ref["t"]
                if elapsed >= 0.25:
                    instant = max(0.0, (downloaded - ref["bytes"]) / elapsed)
                    ref["bps"] = instant if ref["bps"] <= 0 else ref["bps"] * 0.7 + instant * 0.3
                    ref["t"] = now
                    ref["bytes"] = downloaded
                    state["speed_bps"] = ref["bps"]
        else:
            state["speed_bps"] = 0.0
            if phase in ("extracting",):
                state["percent"] = 100.0 if total <= 0 else round(min(100.0, downloaded * 100.0 / total), 1)


def _finish_download(pack: str, ok: bool, error: str | None = None) -> None:
    with _MODEL_DOWNLOAD_STATE_LOCK:
        state = _MODEL_DOWNLOAD_STATE
        if state.get("pack") != pack:
            return
        state["speed_bps"] = 0.0
        state["finished_at"] = time.time()
        if ok:
            state["state"] = "done"
            state["percent"] = 100.0
            state["message"] = f"模型已下载：{pack}"
            state["error"] = None
        else:
            state["state"] = "failed"
            state["message"] = "下载失败"
            state["error"] = str(error or "未知错误")


def _install_model_pack(tmp_dir: Path, pack_dir: Path, pack: str) -> Path:
    if pack_dir.exists():
        if _model_pack_ready(pack):
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return pack_dir
        shutil.rmtree(pack_dir, ignore_errors=True)
    os.replace(tmp_dir, pack_dir)
    if not _model_pack_ready(pack):
        shutil.rmtree(pack_dir, ignore_errors=True)
        raise RuntimeError("模型文件不完整（缺少检测或识别模型）")
    return pack_dir


def _download_from_mirror(pack: str, accelerator: str, proxies, tmp_dir: Path) -> int:
    spec = _MODEL_PACK_FILES[pack]
    files = spec["files"]
    total = sum(int(size) for _, size in files)
    downloaded = 0
    last_log_pct = -1
    for index, (filename, expected_size) in enumerate(files, 1):
        path = "/".join(part for part in (spec.get("prefix") or "", filename) if part)
        url = f"{accelerator}/{spec['repo']}/resolve/main/{path}"
        _emit_download(
            downloaded,
            total,
            phase="downloading",
            current_file=filename,
            file_index=index,
            files_total=len(files),
            message="正在下载",
        )
        with requests.get(
            url,
            stream=True,
            timeout=(20, 300),
            proxies=proxies,
            headers={"User-Agent": "InkPick"},
        ) as response:
            response.raise_for_status()
            header_size = int(response.headers.get("content-length") or 0)
            if header_size and expected_size and header_size != expected_size:
                logger.warning(
                    "模型文件大小与清单不一致：%s（%s != %s）", filename, header_size, expected_size
                )
            part_path = tmp_dir / f"{filename}.part"
            with part_path.open("wb") as fh:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)
                    _emit_download(
                        downloaded,
                        total,
                        phase="downloading",
                        current_file=filename,
                        file_index=index,
                        files_total=len(files),
                        message="正在下载",
                    )
                    pct = int(downloaded * 100 / total) if total else 0
                    if pct >= last_log_pct + 10:
                        last_log_pct = pct
                        logger.info(
                            "人脸模型下载中：%s %s%%（%s）", pack, min(pct, 100), filename
                        )
            if part_path.stat().st_size <= 0:
                raise RuntimeError(f"下载的文件为空：{filename}")
            os.replace(part_path, tmp_dir / filename)
    return total


def _download_from_github(pack: str, proxies, models_dir: Path, tmp_dir: Path) -> Path:
    try:
        from insightface.utils import storage

        url = storage.model_zoo_download_url(f"{pack}.zip")
    except Exception:
        url = f"https://github.com/deepinsight/insightface/releases/download/model-zoo/{pack}.zip"
    total = int(_OFFICIAL_ZIP_SIZES.get(pack, 0))
    zip_path = models_dir / f"{pack}.zip"
    part_path = models_dir / f"{pack}.zip.part"
    _emit_download(
        0,
        total,
        phase="downloading",
        current_file=f"{pack}.zip",
        file_index=1,
        files_total=1,
        message="正在下载官方压缩包",
    )
    logger.info(
        "开始下载人脸模型：%s（来源：GitHub 官方，约 %.1f MB）",
        pack,
        (total / 1048576) if total else 0,
    )
    try:
        with requests.get(
            url,
            stream=True,
            timeout=(20, 300),
            proxies=proxies,
            headers={"User-Agent": "InkPick"},
        ) as response:
            response.raise_for_status()
            header_total = int(response.headers.get("content-length") or 0)
            if header_total:
                total = header_total
            done = 0
            last_pct = -1
            with part_path.open("wb") as fh:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    done += len(chunk)
                    _emit_download(
                        done,
                        total,
                        phase="downloading",
                        current_file=f"{pack}.zip",
                        file_index=1,
                        files_total=1,
                        message="正在下载官方压缩包",
                    )
                    if total:
                        pct = int(done * 100 / total)
                        if pct >= last_pct + 10:
                            last_pct = pct
                            logger.info("人脸模型下载中：%s %s%%", pack, min(pct, 100))
        if not part_path.exists() or part_path.stat().st_size <= 0:
            raise RuntimeError("下载的官方模型压缩包为空")
        os.replace(part_path, zip_path)
        _emit_download(
            total,
            total,
            phase="extracting",
            current_file=f"{pack}.zip",
            file_index=1,
            files_total=1,
            message="正在解压官方压缩包",
        )
        pack_root = tmp_dir.resolve()
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                target = (tmp_dir / info.filename).resolve()
                target.relative_to(pack_root)  # reject zip entries escaping the directory
            zf.extractall(tmp_dir)
        return zip_path
    except Exception:
        for p in (part_path, zip_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise


def _ensure_face_model_pack(pack: str, proxy_url: str = "", accelerator_url: str = "") -> Path:
    """Download a model pack ourselves so mirror/proxy settings can be honored."""
    if _model_pack_ready(pack):
        return _model_pack_dir(pack)
    proxy = _normalize_proxy_url(proxy_url)
    accelerator = _normalize_accelerator_url(accelerator_url)
    with _MODEL_DOWNLOAD_LOCK:
        if _model_pack_ready(pack):
            return _model_pack_dir(pack)
        spec = _MODEL_PACK_FILES.get(pack)
        use_accel = bool(accelerator and spec)
        source = "accelerated" if use_accel else "github"
        if use_accel:
            total = sum(int(size) for _, size in spec["files"])
            files_total = len(spec["files"])
        else:
            total = int(_OFFICIAL_ZIP_SIZES.get(pack, 0))
            files_total = 1
        _begin_download_state(
            pack,
            source,
            accelerator if use_accel else "",
            total,
            files_total,
            phase="downloading",
            message="正在准备下载",
        )
        models_dir = config.FACE_MODEL_DIR / "models"
        pack_dir = models_dir / pack
        tmp_dir = models_dir / f"{pack}.tmp-{uuid.uuid4().hex}"
        zip_path: Path | None = None
        logger.info(
            "开始下载人脸模型：%s（来源：%s，约 %.1f MB）",
            pack,
            ("HF 镜像 " + accelerator) if use_accel else "GitHub 官方",
            (total / 1048576) if total else 0,
        )
        try:
            models_dir.mkdir(parents=True, exist_ok=True)
            tmp_dir.mkdir(parents=True, exist_ok=False)
            proxies = {"http": proxy, "https": proxy} if proxy else None
            if use_accel:
                _download_from_mirror(pack, accelerator, proxies, tmp_dir)
            else:
                zip_path = _download_from_github(pack, proxies, models_dir, tmp_dir)
            _emit_download(
                total,
                total,
                phase="extracting",
                message="正在校验并安装模型文件",
            )
            _install_model_pack(tmp_dir, pack_dir, pack)
            if zip_path is not None:
                try:
                    zip_path.unlink()
                except OSError:
                    pass
            _finish_download(pack, True)
            logger.info("人脸模型下载完成：%s", pack)
            return pack_dir
        except Exception as exc:
            if zip_path is not None:
                try:
                    zip_path.unlink()
                except OSError:
                    pass
            shutil.rmtree(tmp_dir, ignore_errors=True)
            _finish_download(pack, False, str(exc))
            logger.warning("人脸模型下载失败：%s（%s）", pack, exc)
            raise


def _manual_download_worker(pack: str, proxy: str, accelerator: str) -> None:
    try:
        _ensure_face_model_pack(pack, proxy, accelerator)
        with _MODEL_DOWNLOAD_STATE_LOCK:
            state = _MODEL_DOWNLOAD_STATE
            if state.get("pack") == pack and state.get("state") == "preparing":
                state.update(
                    state="done",
                    downloaded_bytes=state.get("total_bytes", 0),
                    percent=100.0,
                    speed_bps=0.0,
                    message=f"模型已下载：{pack}",
                    error=None,
                    finished_at=time.time(),
                )
    except Exception:
        with _MODEL_DOWNLOAD_STATE_LOCK:
            state = _MODEL_DOWNLOAD_STATE
            if state.get("pack") == pack and state.get("state") == "preparing":
                state.update(
                    state="failed",
                    speed_bps=0.0,
                    message="下载失败",
                    error="模型下载失败",
                    finished_at=time.time(),
                )


def start_model_download(settings: dict) -> dict:
    """Start a background model-pack download. Works even when face is disabled."""
    pack = str(settings.get("model_pack") or "buffalo_l")
    proxy = _normalize_proxy_url(settings.get("download_proxy") or "")
    accelerator = _normalize_accelerator_url(settings.get("download_accelerator_url") or "")
    spec = _MODEL_PACK_FILES.get(pack)
    use_accel = bool(accelerator and spec)
    total = sum(int(size) for _, size in spec["files"]) if use_accel else int(_OFFICIAL_ZIP_SIZES.get(pack, 0))
    files_total = len(spec["files"]) if use_accel else 1
    with _MANUAL_DOWNLOAD_LOCK:
        snapshot = model_download_status()
        if snapshot.get("state") in ("preparing", "downloading", "extracting"):
            if snapshot.get("pack") == pack:
                return snapshot
            raise RuntimeError("正在下载其他模型，请稍后再试")
        if _model_pack_ready(pack):
            with _MODEL_DOWNLOAD_STATE_LOCK:
                _MODEL_DOWNLOAD_STATE.update(
                    state="done",
                    pack=pack,
                    source="accelerated" if use_accel else "github",
                    accelerator_url=accelerator if use_accel else "",
                    current_file="",
                    file_index=0,
                    files_total=files_total,
                    downloaded_bytes=total,
                    total_bytes=total,
                    percent=100.0,
                    speed_bps=0.0,
                    message=f"模型已下载：{pack}",
                    error=None,
                    started_at=None,
                    finished_at=time.time(),
                )
            return model_download_status()
        _begin_download_state(
            pack,
            "accelerated" if use_accel else "github",
            accelerator if use_accel else "",
            total,
            files_total,
            phase="preparing",
            message="准备下载",
        )
        thread = threading.Thread(
            target=_manual_download_worker,
            args=(pack, proxy, accelerator),
            name="inkpick-model-download",
            daemon=True,
        )
        thread.start()
        return model_download_status()


class InsightFaceEngine:
    def __init__(
        self,
        model_pack: str,
        det_size: int,
        det_thresh: float,
        threads: int,
        download_proxy: str = "",
        download_accelerator_url: str = "",
    ):
        self.model_pack = model_pack
        self.det_size = int(det_size)
        self.det_thresh = float(det_thresh)
        self.threads = max(1, int(threads))
        self.download_proxy = str(download_proxy or "").strip()
        self.download_accelerator_url = str(download_accelerator_url or "").strip()
        self.app = None

    def load(self) -> None:
        os.environ.setdefault("OMP_NUM_THREADS", str(self.threads))
        os.environ.setdefault("OPENBLAS_NUM_THREADS", str(self.threads))
        os.environ.setdefault("MKL_NUM_THREADS", str(self.threads))
        try:
            import cv2

            cv2.setNumThreads(self.threads)
        except Exception:
            pass
        _patch_onnxruntime_threads(self.threads)
        from insightface.app import FaceAnalysis

        config.FACE_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        _ensure_face_model_pack(self.model_pack, self.download_proxy, self.download_accelerator_url)
        self.app = FaceAnalysis(
            name=self.model_pack,
            root=str(config.FACE_MODEL_DIR),
            allowed_modules=["detection", "recognition"],
            providers=["CPUExecutionProvider"],
        )
        self.app.prepare(
            ctx_id=-1,
            det_size=(self.det_size, self.det_size),
            det_thresh=self.det_thresh,
        )

    def recognize(self, path: Path, settings: dict) -> list[dict]:
        if self.app is None:
            raise RuntimeError("人脸模型尚未加载")
        img = _prepare_image(path, int(settings.get("image_max_edge") or 0))
        rgb = np.asarray(img, dtype=np.uint8)
        bgr = rgb[:, :, ::-1].copy()
        raw = self.app.get(bgr)
        w, h = img.size
        min_face = float(settings.get("min_face_size_px") or 0)
        det_threshold = float(settings.get("det_score_threshold") or 0.5)
        max_faces = max(1, int(settings.get("max_faces_per_photo") or 20))
        found: list[dict] = []
        for face in raw or []:
            try:
                det = float(getattr(face, "det_score", 0.0) or 0.0)
                if det < det_threshold:
                    continue
                bbox = [float(x) for x in face.bbox]
                x1, y1, x2, y2 = bbox
                if min(x2 - x1, y2 - y1) < min_face:
                    continue
                emb = getattr(face, "normed_embedding", None)
                if emb is None:
                    emb = getattr(face, "embedding", None)
                if emb is None:
                    continue
                emb = _norm_vec(emb)
                if float(np.linalg.norm(emb)) <= 0:
                    continue
                area_ratio = max(0.0, (x2 - x1) * (y2 - y1)) / max(1.0, float(w * h))
                quality = det * math.sqrt(area_ratio)
                found.append(
                    {
                        "bbox": bbox,
                        "det_score": det,
                        "quality": quality,
                        "embedding": emb.tolist(),
                    }
                )
            except Exception:
                logger.debug("skip malformed face result", exc_info=True)
                continue
        found.sort(key=lambda x: (x["quality"], x["det_score"]), reverse=True)
        results: list[dict] = []
        for item in found[:max_faces]:
            bbox = item["bbox"]
            thumb_name = _save_face_thumb(img, (bbox[0], bbox[1], bbox[2], bbox[3]))
            results.append(
                {
                    "bbox": _normalize_bbox(bbox, w, h),
                    "det_score": round(float(item["det_score"]), 4),
                    "quality": round(float(item["quality"]), 6),
                    "embedding": item["embedding"],
                    "thumb_name": thumb_name,
                    "source_width": int(w),
                    "source_height": int(h),
                }
            )
        return results


def _mock_embedding(label: str) -> list[float]:
    seed = int.from_bytes(hashlib.sha256(label.encode("utf-8")).digest()[:8], "big")
    rng = np.random.default_rng(seed)
    vec = rng.normal(size=512).astype(np.float32)
    return _norm_vec(vec).tolist()


class MockFaceEngine:
    """Deterministic test engine. Enabled only with INKPICK_FACE_MOCK=1."""

    def load(self) -> None:
        return

    def recognize(self, path: Path, settings: dict) -> list[dict]:
        img = _prepare_image(path, int(settings.get("image_max_edge") or 0))
        w, h = img.size
        name = Path(path).name.lower()
        if "family" in name:
            specs = [
                ("mock-family-a", (0.08, 0.10, 0.38, 0.55)),
                ("mock-family-b", (0.55, 0.12, 0.88, 0.58)),
            ]
        elif "trip" in name:
            specs = [("mock-trip-c", (0.30, 0.15, 0.70, 0.70))]
        else:
            specs = [("mock-other-d", (0.15, 0.15, 0.55, 0.65))]
        min_face = float(settings.get("min_face_size_px") or 0)
        results: list[dict] = []
        for label, (nx1, ny1, nx2, ny2) in specs:
            bbox = (nx1 * w, ny1 * h, nx2 * w, ny2 * h)
            if min(bbox[2] - bbox[0], bbox[3] - bbox[1]) < min_face:
                continue
            thumb_name = _save_face_thumb(img, bbox)
            area_ratio = max(0.0, (nx2 - nx1) * (ny2 - ny1))
            results.append(
                {
                    "bbox": [nx1, ny1, nx2, ny2],
                    "det_score": 0.99,
                    "quality": round(0.99 * math.sqrt(area_ratio), 6),
                    "embedding": _mock_embedding(label),
                    "thumb_name": thumb_name,
                    "source_width": int(w),
                    "source_height": int(h),
                }
            )
        return results


# ---------------------------------------------------------------------------
# 人物索引与匹配
# ---------------------------------------------------------------------------


class FaceIndex:
    """Cached embedding index over already-person-assigned faces."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loaded = False
        self._rows: list[tuple[int, np.ndarray]] = []
        self._matrix: Optional[np.ndarray] = None
        self._pids: Optional[np.ndarray] = None

    def invalidate(self) -> None:
        with self._lock:
            self._loaded = False
            self._rows = []
            self._matrix = None
            self._pids = None

    def _ensure_loaded(self) -> None:
        with self._lock:
            if self._loaded:
                return
            rows: list[tuple[int, np.ndarray]] = []
            try:
                with db.conn() as c:
                    cur = c.cursor()
                    cur.execute("SELECT person_id, embedding FROM faces WHERE person_id IS NOT NULL")
                    for pid, emb in cur.fetchall():
                        try:
                            vec = _norm_vec(emb)
                            if float(np.linalg.norm(vec)) > 0:
                                rows.append((int(pid), vec))
                        except Exception:
                            continue
            except Exception:
                logger.exception("failed to load face index")
                rows = []
            self._rows = rows
            self._loaded = True
            self._matrix = None
            self._pids = None

    def add(self, person_id: int, embedding) -> None:
        vec = _norm_vec(embedding)
        with self._lock:
            self._rows.append((int(person_id), vec))
            self._matrix = None
            self._pids = None

    def match(self, embedding, threshold: float) -> Optional[tuple[int, float]]:
        query = _norm_vec(embedding)
        if float(np.linalg.norm(query)) <= 0:
            return None
        self._ensure_loaded()
        with self._lock:
            rows = self._rows
            if not rows:
                return None
            if self._matrix is None or self._pids is None:
                self._pids = np.asarray([r[0] for r in rows], dtype=np.int64)
                self._matrix = np.vstack([r[1] for r in rows]).astype(np.float32)
            sims = self._matrix @ query
            uniq, inv = np.unique(self._pids, return_inverse=True)
            best = np.full(len(uniq), -1.0, dtype=np.float32)
            np.maximum.at(best, inv, sims)
            idx = int(np.argmax(best))
            score = float(best[idx])
            if score >= float(threshold):
                return int(uniq[idx]), score
        return None


face_index = FaceIndex()


def invalidate_index() -> None:
    face_index.invalidate()


def _normalize_tags(tags) -> list[str]:
    if isinstance(tags, str):
        tags = [x.strip() for x in tags.replace("，", ",").split(",") if x.strip()]
    if not isinstance(tags, list):
        return []
    out: list[str] = []
    for tag in tags:
        s = str(tag).strip()
        if s and s not in out:
            out.append(s[:40])
    return out[:30]


def _person_context(photo_id: int) -> str:
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "SELECT DISTINCT p.id, p.name, p.tags FROM faces f "
                "JOIN persons p ON p.id = f.person_id WHERE f.photo_id = %s ORDER BY p.id",
                (photo_id,),
            )
            rows = cur.fetchall()
            person_ids = [int(r[0]) for r in rows]
            relation_rows = []
            if person_ids:
                cur.execute(
                    "SELECT r.id, r.person_id, r.related_person_id, r.relation, r.note, "
                    "pa.name AS person_name, pb.name AS related_name "
                    "FROM person_relations r "
                    "JOIN persons pa ON pa.id = r.person_id "
                    "JOIN persons pb ON pb.id = r.related_person_id "
                    "WHERE r.person_id = ANY(%s) OR r.related_person_id = ANY(%s) "
                    "ORDER BY r.id",
                    (person_ids, person_ids),
                )
                relation_rows = cur.fetchall()
    except Exception:
        logger.exception("failed to build face context for photo %s", photo_id)
        return ""
    lines: list[str] = []
    visible = {int(r[0]) for r in rows}
    for _pid, name, tags in rows:
        name = (name or "").strip()
        tags = _normalize_tags(tags)
        if not name and not tags:
            continue
        label = name or "未命名人物"
        if tags:
            label += "（标签：" + "、".join(tags) + "）"
        lines.append(f"- {label}")
    relation_lines: list[str] = []
    seen_relations: set[int] = set()
    for rid, person_id, related_id, relation, note, person_name, related_name in relation_rows:
        if int(rid) in seen_relations:
            continue
        seen_relations.add(int(rid))
        relation = str(relation or "").strip()
        if not relation:
            continue
        subject = (person_name or "").strip() or "未命名人物"
        other = (related_name or "").strip() or "未命名人物"
        if int(related_id) not in visible:
            other += "（本照片未出现）"
        line = f"- {subject} 是 {other} 的 {relation}"
        note = str(note or "").strip()
        if note:
            line += f"（备注：{note}）"
        relation_lines.append(line)
    if relation_lines:
        lines.append("【已识别人物关系（来自本地人物关系设置，仅供参考；若与画面不符，请以画面为准）】")
        lines.extend(relation_lines)
    if not lines:
        return ""
    return (
        "【已识别人物（来自本地人脸识别，仅供参考；若与画面不符，请以画面为准）】\n"
        + "\n".join(lines)
    )


# ---------------------------------------------------------------------------
# Face 数据写入（由管理器/API 共用）
# ---------------------------------------------------------------------------


def recover_orphans() -> None:
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute("UPDATE photos SET face_status='pending' WHERE face_status='processing'")
    except Exception:
        logger.exception("failed to recover face processing status")


def _delete_faces_for_photo(photo_id: int) -> list[str]:
    names: list[str] = []
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT thumb_name FROM faces WHERE photo_id = %s", (photo_id,))
        names = [r[0] for r in cur.fetchall() if r[0]]
        cur.execute("DELETE FROM faces WHERE photo_id = %s", (photo_id,))
    for name in names:
        _remove_thumb_name(name)
    return names


def reset_photos_for_face(photo_ids: list[int]) -> int:
    ids = [int(x) for x in photo_ids if str(x).strip()]
    if not ids:
        return 0
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT thumb_name FROM faces WHERE photo_id = ANY(%s)", (ids,))
        names = [r[0] for r in cur.fetchall() if r[0]]
        cur.execute("DELETE FROM faces WHERE photo_id = ANY(%s)", (ids,))
        cur.execute(
            "UPDATE photos SET face_status='pending', face_attempts=0, face_error=NULL, "
            "face_count=0, face_recognized_at=NULL, updated_at=now() WHERE id = ANY(%s)",
            (ids,),
        )
    for name in names:
        _remove_thumb_name(name)
    face_index.invalidate()
    return len(ids)


def delete_photo_face_data(photo_ids: list[int]) -> None:
    ids = [int(x) for x in photo_ids]
    if not ids:
        return
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT thumb_name FROM faces WHERE photo_id = ANY(%s)", (ids,))
        names = [r[0] for r in cur.fetchall() if r[0]]
        cur.execute("DELETE FROM faces WHERE photo_id = ANY(%s)", (ids,))
    for name in names:
        _remove_thumb_name(name)
    face_index.invalidate()


def _refresh_cover(c, person_id: int) -> None:
    cur = c.cursor()
    cur.execute(
        """
        UPDATE persons SET cover_face_id = (
            SELECT id FROM faces WHERE person_id = %s
            ORDER BY quality DESC NULLS LAST, det_score DESC NULLS LAST, id ASC LIMIT 1
        ) WHERE id = %s AND (
            cover_face_id IS NULL OR NOT EXISTS (
                SELECT 1 FROM faces WHERE id = persons.cover_face_id AND person_id = %s
            )
        )
        """,
        (person_id, person_id, person_id),
    )


def _assign_new_faces(photo_id: int, detected: list[dict], settings: dict) -> int:
    threshold = float(settings.get("match_threshold") or 0.42)
    old_thumbs = _delete_faces_for_photo(photo_id)
    if old_thumbs:
        face_index.invalidate()
    assigned = 0
    with db.conn() as c:
        cur = c.cursor()
        for item in detected:
            match = face_index.match(item["embedding"], threshold)
            person_id = match[0] if match else None
            cur.execute(
                """
                INSERT INTO faces(photo_id, person_id, bbox, det_score, quality, embedding, thumb_name,
                                  source_width, source_height)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
                """,
                (
                    photo_id,
                    person_id,
                    Json(item["bbox"]),
                    item["det_score"],
                    item["quality"],
                    Json(item["embedding"]),
                    item.get("thumb_name"),
                    item.get("source_width"),
                    item.get("source_height"),
                ),
            )
            face_id = cur.fetchone()[0]
            if person_id:
                assigned += 1
                cur.execute(
                    "UPDATE persons SET cover_face_id = COALESCE(cover_face_id, %s), updated_at=now() "
                    "WHERE id = %s",
                    (face_id, person_id),
                )
                face_index.add(person_id, item["embedding"])
    return assigned


def _mark_face_done(photo_id: int, count: int) -> None:
    with db.conn() as c:
        cur = c.cursor()
        cur.execute(
            "UPDATE photos SET face_status='done', face_count=%s, face_attempts=face_attempts+1, "
            "face_error=NULL, face_recognized_at=now(), updated_at=now() WHERE id=%s",
            (int(count), photo_id),
        )


def _mark_face_failed(photo_id: int, error: str) -> None:
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "UPDATE photos SET face_status='failed', face_attempts=face_attempts+1, "
                "face_error=%s, updated_at=now() WHERE id=%s",
                (str(error)[:2000], photo_id),
            )
    except Exception:
        logger.exception("failed to mark face status for photo %s", photo_id)


# ---------------------------------------------------------------------------
# 人物/人脸管理操作
# ---------------------------------------------------------------------------


def _serialize_tags(tags) -> list[str]:
    return _normalize_tags(tags)


def list_persons(search: str = "", limit: int = 500) -> list[dict]:
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        sql = (
            "SELECT p.id, p.name, p.tags, p.note, p.cover_face_id, p.created_at, p.updated_at, "
            "(SELECT COUNT(*) FROM faces f WHERE f.person_id = p.id) AS face_count, "
            "(SELECT COUNT(*) FROM person_relations r WHERE r.person_id = p.id OR r.related_person_id = p.id) AS relation_count "
            "FROM persons p"
        )
        params: list = []
        if search:
            sql += " WHERE COALESCE(p.name,'') ILIKE %s OR p.tags::text ILIKE %s"
            params.extend([f"%{search}%", f"%{search}%"])
        sql += " ORDER BY face_count DESC, COALESCE(p.name,'') = '', p.id LIMIT %s"
        params.append(max(1, min(2000, int(limit))))
        cur.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        r["tags"] = _normalize_tags(r.get("tags"))
        r["face_count"] = int(r.get("face_count") or 0)
    return rows


def get_person(pid: int) -> Optional[dict]:
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM persons WHERE id = %s", (pid,))
        row = cur.fetchone()
        if not row:
            return None
        person = dict(row)
        person["tags"] = _normalize_tags(person.get("tags"))
        cur.execute(
            "SELECT f.id, f.photo_id, f.bbox, f.det_score, f.quality, f.thumb_name, "
            "ph.filename, ph.path, ph.face_status "
            "FROM faces f JOIN photos ph ON ph.id = f.photo_id WHERE f.person_id = %s "
            "ORDER BY f.quality DESC NULLS LAST, f.id DESC",
            (pid,),
        )
        person["faces"] = [dict(r) for r in cur.fetchall()]
        cur.execute(
            "SELECT r.id, r.person_id, r.related_person_id, r.relation, r.note, "
            "CASE WHEN r.person_id = %s THEN 'out' ELSE 'in' END AS direction, "
            "other.id AS other_id, other.name AS other_name "
            "FROM person_relations r JOIN persons other ON other.id = "
            "CASE WHEN r.person_id = %s THEN r.related_person_id ELSE r.person_id END "
            "WHERE r.person_id = %s OR r.related_person_id = %s "
            "ORDER BY r.id",
            (pid, pid, pid, pid),
        )
        person["relations"] = [dict(r) for r in cur.fetchall()]
    return person


def list_unassigned_faces(limit: int = 120, offset: int = 0) -> tuple[list[dict], int]:
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT COUNT(*) AS n FROM faces WHERE person_id IS NULL")
        total = int(cur.fetchone()["n"])
        cur.execute(
            "SELECT f.id, f.photo_id, f.bbox, f.det_score, f.quality, f.thumb_name, "
            "ph.filename, ph.face_status "
            "FROM faces f JOIN photos ph ON ph.id = f.photo_id "
            "WHERE f.person_id IS NULL ORDER BY f.quality DESC NULLS LAST, f.id DESC "
            "LIMIT %s OFFSET %s",
            (max(1, min(500, int(limit))), max(0, int(offset))),
        )
        rows = [dict(r) for r in cur.fetchall()]
    return rows, total


def list_photo_faces(photo_id: int) -> list[dict]:
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT f.id, f.photo_id, f.person_id, f.bbox, f.det_score, f.quality, f.thumb_name, "
            "p.name AS person_name, p.tags AS person_tags, p.cover_face_id "
            "FROM faces f LEFT JOIN persons p ON p.id = f.person_id "
            "WHERE f.photo_id = %s ORDER BY f.quality DESC NULLS LAST, f.id ASC",
            (photo_id,),
        )
        rows = [dict(r) for r in cur.fetchall()]
    for row in rows:
        row["person_tags"] = _normalize_tags(row.get("person_tags"))
    return rows


def update_person(pid: int, fields: dict) -> Optional[dict]:
    allowed = {}
    if "name" in fields:
        allowed["name"] = str(fields.get("name") or "").strip()[:80] or None
    if "tags" in fields:
        allowed["tags"] = _serialize_tags(fields.get("tags"))
    if "note" in fields:
        allowed["note"] = str(fields.get("note") or "").strip()[:500] or None
    if "cover_face_id" in fields:
        cover = fields.get("cover_face_id")
        allowed["cover_face_id"] = None if cover in (None, "") else int(cover)
    if not allowed:
        return get_person(pid)
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT id FROM persons WHERE id = %s", (pid,))
        if not cur.fetchone():
            return None
        if "cover_face_id" in allowed and allowed["cover_face_id"] is not None:
            cur.execute(
                "SELECT 1 FROM faces WHERE id = %s AND person_id = %s",
                (allowed["cover_face_id"], pid),
            )
            if not cur.fetchone():
                raise ValueError("封面人脸不属于该人物")
        if "tags" in allowed:
            allowed["tags"] = Json(allowed["tags"])
        sets = ", ".join(f"{k} = %s" for k in allowed)
        cur.execute(f"UPDATE persons SET {sets}, updated_at=now() WHERE id=%s", list(allowed.values()) + [pid])
    return get_person(pid)


def delete_person(pid: int) -> bool:
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM persons WHERE id = %s RETURNING id", (pid,))
        if not cur.fetchone():
            return False
    face_index.invalidate()
    return True


def assign_faces(face_ids: list[int], person_id: int) -> int:
    ids = [int(x) for x in face_ids]
    if not ids:
        return 0
    with db.conn() as c:
        cur = c.cursor()
        cur.execute(
            "UPDATE faces SET person_id=%s, updated_at=now() WHERE id = ANY(%s)",
            (int(person_id), ids),
        )
        affected = cur.rowcount
        cur.execute(
            "UPDATE persons SET updated_at=now() WHERE id = %s", (int(person_id),)
        )
        _refresh_cover(c, int(person_id))
    face_index.invalidate()
    return affected


def unassign_faces(face_ids: list[int]) -> int:
    ids = [int(x) for x in face_ids]
    if not ids:
        return 0
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT DISTINCT person_id FROM faces WHERE id = ANY(%s) AND person_id IS NOT NULL", (ids,))
        pids = [int(r[0]) for r in cur.fetchall()]
        cur.execute("UPDATE faces SET person_id=NULL, updated_at=now() WHERE id = ANY(%s)", (ids,))
        affected = cur.rowcount
        for pid in pids:
            _refresh_cover(c, pid)
    face_index.invalidate()
    return affected


def create_person(face_ids: Optional[list[int]] = None, name: Optional[str] = None, tags=None) -> dict:
    ids = [int(x) for x in (face_ids or [])]
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "INSERT INTO persons(name, tags) VALUES (%s, %s) RETURNING id",
            ((name or "").strip()[:80] or None, Json(_serialize_tags(tags))),
        )
        pid = int(cur.fetchone()["id"])
        if ids:
            cur.execute("UPDATE faces SET person_id=%s, updated_at=now() WHERE id = ANY(%s)", (pid, ids))
            _refresh_cover(c, pid)
    face_index.invalidate()
    return get_person(pid) or {"id": pid}


def merge_persons(source_id: int, target_id: int) -> dict:
    if source_id == target_id:
        raise ValueError("不能合并同一个人物")
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM persons WHERE id IN (%s,%s)", (source_id, target_id))
        rows = {int(r["id"]): dict(r) for r in cur.fetchall()}
        if source_id not in rows or target_id not in rows:
            raise ValueError("人物不存在")
        src, tgt = rows[source_id], rows[target_id]
        tags = _serialize_tags(tgt.get("tags"))
        for tag in _serialize_tags(src.get("tags")):
            if tag not in tags:
                tags.append(tag)
        name = (tgt.get("name") or "").strip() or (src.get("name") or "").strip() or None
        note = (tgt.get("note") or "").strip() or (src.get("note") or "").strip() or None
        cover = tgt.get("cover_face_id") or src.get("cover_face_id")
        # 收集两边的关系，映射 source -> target，去掉合并后指向自身的关系。
        cur.execute(
            "SELECT person_id, related_person_id, relation, note FROM person_relations "
            "WHERE person_id IN (%s,%s) OR related_person_id IN (%s,%s)",
            (source_id, target_id, source_id, target_id),
        )
        rels = [dict(r) for r in cur.fetchall()]
        mapped: list[tuple[int, int, str, Optional[str]]] = []
        seen: set[tuple[int, int, str]] = set()
        for rel in rels:
            a = target_id if int(rel["person_id"]) == source_id else int(rel["person_id"])
            b = target_id if int(rel["related_person_id"]) == source_id else int(rel["related_person_id"])
            if a == b:
                continue
            key = (a, b, str(rel["relation"]))
            if key in seen:
                continue
            seen.add(key)
            mapped.append((a, b, str(rel["relation"]), rel.get("note")))
        cur.execute(
            "DELETE FROM person_relations WHERE person_id IN (%s,%s) OR related_person_id IN (%s,%s)",
            (source_id, target_id, source_id, target_id),
        )
        for a, b, relation, rel_note in mapped:
            cur.execute(
                "INSERT INTO person_relations(person_id, related_person_id, relation, note) "
                "VALUES (%s,%s,%s,%s) ON CONFLICT (person_id, related_person_id, relation) DO NOTHING",
                (a, b, relation, rel_note),
            )
        cur.execute(
            "UPDATE faces SET person_id=%s, updated_at=now() WHERE person_id=%s",
            (target_id, source_id),
        )
        cur.execute(
            "UPDATE persons SET name=%s, tags=%s, note=%s, cover_face_id=%s, updated_at=now() WHERE id=%s",
            (name, Json(tags), note, cover, target_id),
        )
        cur.execute("DELETE FROM persons WHERE id=%s", (source_id,))
        _refresh_cover(c, target_id)
    face_index.invalidate()
    return get_person(target_id) or {"id": target_id}


def add_relation(person_id: int, related_person_id: int, relation: str, note: str = "") -> dict:
    if int(person_id) == int(related_person_id):
        raise ValueError("不能给同一个人添加关系")
    relation = str(relation or "").strip()[:40]
    if not relation:
        raise ValueError("关系名称不能为空")
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id FROM persons WHERE id IN (%s,%s)", (person_id, related_person_id))
        found = {int(r["id"]) for r in cur.fetchall()}
        if len(found) != 2:
            raise ValueError("人物不存在")
        cur.execute(
            "INSERT INTO person_relations(person_id, related_person_id, relation, note) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT (person_id, related_person_id, relation) "
            "DO UPDATE SET note=EXCLUDED.note, updated_at=now() RETURNING *",
            (person_id, related_person_id, relation, str(note or "").strip()[:200] or None),
        )
        return dict(cur.fetchone())


def delete_relation(rid: int) -> bool:
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM person_relations WHERE id = %s RETURNING id", (rid,))
        return bool(cur.fetchone())


def match_unassigned(threshold: float) -> int:
    """Re-match unassigned faces against existing persons (does not re-detect)."""
    face_index.invalidate()
    matched = 0
    affected: set[int] = set()
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT id, embedding FROM faces WHERE person_id IS NULL ORDER BY id")
        rows = list(cur.fetchall())
        for fid, emb in rows:
            hit = face_index.match(emb, threshold)
            if not hit:
                continue
            pid, _score = hit
            cur.execute(
                "UPDATE faces SET person_id=%s, updated_at=now() WHERE id=%s",
                (pid, fid),
            )
            affected.add(pid)
            matched += 1
            face_index.add(pid, emb)
        for pid in affected:
            cur.execute(
                "UPDATE persons SET updated_at=now() WHERE id=%s",
                (pid,),
            )
            _refresh_cover(c, pid)
    if matched:
        logger.info("重新匹配未分组人脸：%s 张", matched)
    return matched


def cluster_unassigned(cluster_threshold: float, match_threshold: Optional[float] = None) -> dict:
    """Match then cluster remaining unassigned faces into new (unnamed) persons."""
    matched = match_unassigned(match_threshold) if match_threshold is not None else 0
    with db.conn() as c:
        cur = c.cursor()
        cur.execute(
            "SELECT id, embedding, quality FROM faces WHERE person_id IS NULL "
            "ORDER BY quality DESC NULLS LAST, id"
        )
        rows = list(cur.fetchall())
        centroids: list[np.ndarray] = []
        sums: list[np.ndarray] = []
        counts: list[int] = []
        clusters: list[list[tuple[int, float]]] = []
        for fid, emb, quality in rows:
            vec = _norm_vec(emb)
            if float(np.linalg.norm(vec)) <= 0:
                continue
            if centroids:
                mat = np.vstack(centroids)
                sims = mat @ vec
                idx = int(np.argmax(sims))
                if float(sims[idx]) >= float(cluster_threshold):
                    clusters[idx].append((int(fid), float(quality or 0.0)))
                    sums[idx] = sums[idx] + vec
                    counts[idx] += 1
                    centroids[idx] = _norm_vec(sums[idx])
                    continue
            centroids.append(vec)
            sums.append(vec.copy())
            counts.append(1)
            clusters.append([(int(fid), float(quality or 0.0))])
        created = 0
        clustered_faces = 0
        for cluster in clusters:
            if not cluster:
                continue
            cur.execute("INSERT INTO persons(name, tags) VALUES (NULL, %s) RETURNING id", (Json([]),))
            pid = int(cur.fetchone()[0])
            fids = [x[0] for x in cluster]
            cur.execute(
                "UPDATE faces SET person_id=%s, updated_at=now() WHERE id = ANY(%s)",
                (pid, fids),
            )
            cover = max(cluster, key=lambda x: x[1])[0]
            cur.execute(
                "UPDATE persons SET cover_face_id=%s WHERE id=%s",
                (cover, pid),
            )
            created += 1
            clustered_faces += len(fids)
    face_index.invalidate()
    logger.info(
        "自动聚合未分组人脸：匹配已有 %s 张，新建人物 %s 个，聚入 %s 张",
        matched,
        created,
        clustered_faces,
    )
    return {"matched": matched, "created_persons": created, "faces": clustered_faces}


def photo_face_context(photo_id: int) -> str:
    return _person_context(photo_id)


def _family_review_info(photo_id: int) -> Optional[dict]:
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                """
                SELECT
                  EXISTS (SELECT 1 FROM faces f WHERE f.photo_id = ph.id),
                  EXISTS (
                    SELECT 1 FROM faces f JOIN persons p ON p.id = f.person_id
                    WHERE f.photo_id = ph.id AND p.tags @> '["家人"]'::jsonb
                  ),
                  EXISTS (
                    SELECT 1 FROM faces f JOIN persons p ON p.id = f.person_id
                    WHERE f.photo_id = ph.id AND p.tags @> '["亲属"]'::jsonb
                  ),
                  EXISTS (
                    SELECT 1 FROM faces f JOIN persons p ON p.id = f.person_id
                    WHERE f.photo_id = ph.id AND COALESCE(p.name, '') LIKE '%%跃跃%%'
                  )
                FROM photos ph WHERE ph.id = %s
                """,
                (int(photo_id),),
            )
            row = cur.fetchone()
    except Exception:
        logger.exception("failed to inspect family tags for photo %s", photo_id)
        return None
    if not row:
        return None
    return {
        "has_faces": bool(row[0]),
        "family": bool(row[1]),
        "relative": bool(row[2]),
        "yaoyue": bool(row[3]),
    }


def photo_memory_cap(photo_id: int) -> Optional[float]:
    """Safety cap for the 'neither family nor relative' rule.

    The VLM prompt is the primary implementation. This deterministic cap keeps
    a photo with detected faces but no exact 家人/亲属 tag from exceeding 55.
    A person named 跃跃 keeps its special 75 floor.
    """
    info = _family_review_info(photo_id)
    if not info or not info["has_faces"]:
        return None
    if info["family"] or info["relative"] or info["yaoyue"]:
        return None
    return 55.0


def apply_family_review(photo_id: int, memory_score: Optional[float]) -> None:
    """Reset review metadata after an analysis run.

    The review page covers photos with faces, no exact 家人/亲属 tag, a
    deducted score and a final score above 50 (the pre-deduction score was
    above 70).  All other photos are reset to review_status='none'.
    """
    info = _family_review_info(photo_id)
    penalty = 0
    if info and info["has_faces"] and not info["family"] and not info["relative"] and not info["yaoyue"]:
        penalty = 20
    try:
        score = float(memory_score) if memory_score is not None else 0.0
    except Exception:
        score = 0.0
    status = "pending" if penalty == 20 and score > 50.0 else "none"
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "UPDATE photos SET family_penalty=%s, review_status=%s, reviewed_at=NULL, "
                "updated_at=now() WHERE id=%s",
                (penalty, status, int(photo_id)),
            )
    except Exception:
        logger.exception("failed to update family review status for photo %s", photo_id)


def reconcile_family_review() -> int:
    """Backfill the review queue for analyses made before 1.9.0.

    Only scores in (50, 55] are considered: that is the result of a high
    pre-penalty score after the -20 rule and the 55 ceiling. Older 70+ scores
    that predate the rule are left untouched until they are reanalyzed.
    """
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                """
                UPDATE photos ph
                SET family_penalty=20, review_status='pending', reviewed_at=NULL, updated_at=now()
                WHERE ph.status='analyzed' AND ph.duplicate_of IS NULL
                  AND ph.review_status='none' AND ph.family_penalty=0
                  AND ph.memory_score > 50 AND ph.memory_score <= 55
                  AND EXISTS (SELECT 1 FROM faces f WHERE f.photo_id = ph.id)
                  AND NOT EXISTS (
                    SELECT 1 FROM faces f JOIN persons p ON p.id = f.person_id
                    WHERE f.photo_id = ph.id AND p.tags @> '["家人"]'::jsonb
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM faces f JOIN persons p ON p.id = f.person_id
                    WHERE f.photo_id = ph.id AND p.tags @> '["亲属"]'::jsonb
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM faces f JOIN persons p ON p.id = f.person_id
                    WHERE f.photo_id = ph.id AND COALESCE(p.name, '') LIKE '%%跃跃%%'
                  )
                """
            )
            return int(cur.rowcount or 0)
    except Exception:
        logger.exception("failed to reconcile family review queue")
        return 0


def face_status_counts() -> dict:
    counts: dict = {
        "photos": 0,
        "face_pending": 0,
        "face_processing": 0,
        "face_done": 0,
        "face_failed": 0,
        "faces": 0,
        "persons": 0,
        "unassigned_faces": 0,
    }
    try:
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                "SELECT COUNT(*) AS photos, "
                "COUNT(*) FILTER (WHERE face_status='pending') AS face_pending, "
                "COUNT(*) FILTER (WHERE face_status='processing') AS face_processing, "
                "COUNT(*) FILTER (WHERE face_status='done') AS face_done, "
                "COUNT(*) FILTER (WHERE face_status='failed') AS face_failed FROM photos "
                "WHERE duplicate_of IS NULL"
            )
            row = cur.fetchone()
            counts.update({k: int(v or 0) for k, v in (row or {}).items()})
            cur.execute("SELECT COUNT(*) AS n FROM faces")
            counts["faces"] = int(cur.fetchone()["n"])
            cur.execute("SELECT COUNT(*) AS n FROM persons")
            counts["persons"] = int(cur.fetchone()["n"])
            cur.execute("SELECT COUNT(*) AS n FROM faces WHERE person_id IS NULL")
            counts["unassigned_faces"] = int(cur.fetchone()["n"])
    except Exception:
        logger.exception("failed to get face counts")
    return counts


class FaceManager:
    def __init__(self) -> None:
        self._cond = threading.Condition(threading.RLock())
        self._stop = False
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._state = "disabled"
        self._engine = None
        self._engine_sig = None
        self._last_work_at = time.monotonic()
        self._current: Optional[dict] = None
        self._guard_reason: Optional[str] = None
        self._last_error: Optional[str] = None
        self._priority: set[int] = set()
        self._cluster_dirty = True
        self._guard = ResourceGuard()
        self._paused_logged = False

    def start(self) -> None:
        with self._cond:
            if self._running:
                return
            self._stop = False
            self._running = True
            self._thread = threading.Thread(target=self._loop, name="inkpick-face-manager", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def prioritize(self, photo_id: int) -> None:
        with self._cond:
            self._priority.add(int(photo_id))
            self._cond.notify_all()

    def prioritize_many(self, photo_ids: list[int]) -> None:
        ids = {int(i) for i in photo_ids}
        if not ids:
            return
        with self._cond:
            self._priority.update(ids)
            self._cond.notify_all()

    def _set_state(self, state: str) -> None:
        with self._cond:
            self._state = state

    def _set_guard(self, reason: Optional[str]) -> None:
        with self._cond:
            self._guard_reason = reason

    def _set_error(self, error: Optional[str]) -> None:
        with self._cond:
            self._last_error = error

    def _sleep(self, seconds: float) -> None:
        end = time.time() + max(0.0, float(seconds))
        while time.time() < end and not self._stop:
            time.sleep(min(0.5, max(0.0, end - time.time())))

    def _idle_wait(self, seconds: float = 2.0) -> None:
        with self._cond:
            if self._stop:
                return
            self._cond.wait(timeout=max(0.2, float(seconds)))

    def _has_pending(self, max_attempts: int) -> bool:
        try:
            with db.conn() as c:
                cur = c.cursor()
                cur.execute(
                    "SELECT 1 FROM photos WHERE face_status IN ('pending','failed') "
                    "AND duplicate_of IS NULL AND face_attempts < %s LIMIT 1",
                    (int(max_attempts),),
                )
                return cur.fetchone() is not None
        except Exception:
            logger.exception("failed to check pending face photos")
            return False

    def _claim_next(self, max_attempts: int) -> Optional[dict]:
        max_attempts = max(1, int(max_attempts))
        with self._cond:
            priority = list(self._priority)
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            if priority:
                cur.execute(
                    "SELECT id, path, filename FROM photos WHERE id = ANY(%s) "
                    "AND duplicate_of IS NULL AND face_status IN ('pending','failed') AND face_attempts < %s "
                    "ORDER BY CASE face_status WHEN 'pending' THEN 0 ELSE 1 END, id "
                    "LIMIT 1 FOR UPDATE SKIP LOCKED",
                    (priority, max_attempts),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        "UPDATE photos SET face_status='processing', face_error=NULL, updated_at=now() "
                        "WHERE id=%s",
                        (row["id"],),
                    )
                    return dict(row)
            cur.execute(
                "SELECT id, path, filename FROM photos WHERE duplicate_of IS NULL "
                "AND face_status IN ('pending','failed') AND face_attempts < %s "
                "ORDER BY CASE face_status WHEN 'pending' THEN 0 ELSE 1 END, face_attempts ASC, id ASC "
                "LIMIT 1 FOR UPDATE SKIP LOCKED",
                (max_attempts,),
            )
            row = cur.fetchone()
            if not row:
                return None
            cur.execute(
                "UPDATE photos SET face_status='processing', face_error=NULL, updated_at=now() WHERE id=%s",
                (row["id"],),
            )
            return dict(row)

    @staticmethod
    def _engine_signature(settings: dict) -> tuple:
        return (
            str(settings.get("model_pack") or "buffalo_l"),
            int(settings.get("det_size") or 640),
            float(settings.get("det_score_threshold") or 0.5),
            int(settings.get("threads") or 1),
            bool(config.FACE_MOCK),
        )

    @staticmethod
    def _make_engine(settings: dict):
        if config.FACE_MOCK:
            return MockFaceEngine()
        return InsightFaceEngine(
            model_pack=str(settings.get("model_pack") or "buffalo_l"),
            det_size=int(settings.get("det_size") or 640),
            det_thresh=float(settings.get("det_score_threshold") or 0.5),
            threads=int(settings.get("threads") or 1),
            download_proxy=str(settings.get("download_proxy") or ""),
            download_accelerator_url=str(settings.get("download_accelerator_url") or ""),
        )

    def _drop_engine(self) -> None:
        with self._cond:
            had = self._engine is not None
            self._engine = None
            self._engine_sig = None
        if had:
            gc.collect()
            # ONNX Runtime / InsightFace can leave freed arena pages mapped.
            # Return reclaimable glibc heap pages to the OS on Linux containers.
            try:
                import ctypes

                libc = ctypes.CDLL("libc.so.6")
                libc.malloc_trim(0)
            except Exception:
                pass

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stop:
                    self._running = False
                    return
            try:
                settings = db.get_settings().get("face") or {}
                if not settings.get("enabled"):
                    with self._cond:
                        had_engine = self._engine is not None
                        self._priority.clear()
                    if had_engine or self._state not in ("disabled",):
                        self._drop_engine()
                        logger.info("人脸识别已关闭")
                    engine = None
                    self._set_state("disabled")
                    self._set_guard(None)
                    self._set_error(None)
                    self._current = None
                    self._paused_logged = False
                    self._idle_wait(2.5)
                    continue

                sig = self._engine_signature(settings)
                engine = self._engine
                if engine is not None and sig != self._engine_sig:
                    self._drop_engine()
                    engine = None

                max_attempts = max(1, int(settings.get("max_attempts") or 2))
                if not self._has_pending(max_attempts):
                    if bool(settings.get("auto_cluster", True)) and self._cluster_dirty:
                        self._cluster_dirty = False
                        self._set_state("processing")
                        self._current = None
                        try:
                            cluster_unassigned(
                                float(settings.get("cluster_threshold") or 0.38),
                                float(settings.get("match_threshold") or 0.42),
                            )
                        except Exception:
                            logger.exception("自动聚合未分组人脸失败")
                        finally:
                            self._last_work_at = time.monotonic()
                            self._set_state("idle")
                        self._idle_wait(0.5)
                        continue
                    idle_seconds = float(settings.get("idle_unload_seconds") or 0)
                    if (
                        self._engine is not None
                        and idle_seconds > 0
                        and time.monotonic() - self._last_work_at >= idle_seconds
                    ):
                        self._drop_engine()
                        engine = None
                        logger.info("人脸识别已空闲 %.0f 秒，释放模型内存", idle_seconds)
                    self._set_state("idle")
                    self._current = None
                    self._set_guard(None)
                    self._paused_logged = False
                    self._idle_wait(2.0)
                    continue

                # Only load the model when there is actual face work, and reload
                # when the user changes the model/thread settings.
                if engine is None or sig != self._engine_sig:
                    self._drop_engine()
                    engine = None
                    self._set_state("loading")
                    self._set_error(None)
                    logger.info(
                        "加载人脸模型：pack=%s det_size=%s threads=%s（首次启用需要下载模型）",
                        sig[0], sig[1], sig[3],
                    )
                    engine = self._make_engine(settings)
                    engine.load()
                    with self._cond:
                        self._engine = engine
                        self._engine_sig = sig
                    logger.info("人脸模型加载完成：%s", sig[0])
                    self._set_state("idle")

                guard_reason = self._guard.violation(settings)
                if guard_reason:
                    self._set_state("paused")
                    self._set_guard(guard_reason)
                    if not self._paused_logged:
                        logger.warning("人脸识别已自动暂停（资源保护）：%s", guard_reason)
                        self._paused_logged = True
                    self._current = None
                    self._idle_wait(float(settings.get("guard_resume_seconds") or 30))
                    continue

                if self._paused_logged:
                    logger.info("系统资源恢复正常，人脸识别继续")
                    self._paused_logged = False
                self._set_guard(None)
                if self._state == "paused":
                    self._set_state("idle")

                photo = self._claim_next(max_attempts)
                if not photo:
                    self._idle_wait(1.0)
                    continue
                self._current = {"id": int(photo["id"]), "filename": photo.get("filename")}
                self._set_state("processing")
                self._last_work_at = time.monotonic()
                try:
                    path = Path(str(photo["path"]))
                    if not path.exists():
                        raise FileNotFoundError(f"文件不存在：{path}")
                    detected = engine.recognize(path, settings)
                    assigned = _assign_new_faces(int(photo["id"]), detected, settings)
                    if len(detected) > assigned:
                        self._cluster_dirty = True
                    _mark_face_done(int(photo["id"]), len(detected))
                    logger.info(
                        "[%s] 人脸识别完成：%s 张脸，自动匹配到人物 %s 张",
                        photo.get("filename") or "", len(detected), assigned,
                    )
                    with self._cond:
                        self._priority.discard(int(photo["id"]))
                except Exception as exc:
                    _mark_face_failed(int(photo["id"]), str(exc))
                    logger.warning("[%s] 人脸识别失败：%s", photo.get("filename") or "", exc)
                    with self._cond:
                        self._priority.discard(int(photo["id"]))
                finally:
                    self._last_work_at = time.monotonic()
                    self._current = None
                    self._set_state("idle")
            except Exception as exc:
                logger.exception("face manager error")
                self._set_error(str(exc))
                self._set_state("error")
                self._current = None
                self._sleep(30.0)

    def wait_until_ready(self, photo_id: int, cancel_check: Optional[Callable[[], bool]] = None) -> str:
        """Wait for one photo's face recognition.

        Returns: done | failed | disabled | cancelled | missing
        """
        while True:
            if self._stop:
                return "cancelled"
            if cancel_check and cancel_check():
                return "cancelled"
            if not self._running:
                return "disabled"
            try:
                settings = db.get_settings().get("face") or {}
            except Exception:
                settings = {}
            if not settings.get("enabled"):
                return "disabled"
            row = None
            try:
                with db.conn() as c:
                    cur = c.cursor()
                    cur.execute(
                        "SELECT face_status, face_attempts FROM photos WHERE id = %s",
                        (int(photo_id),),
                    )
                    row = cur.fetchone()
            except Exception:
                logger.exception("failed to read face status for photo %s", photo_id)
            if row is None:
                return "missing"
            status = str(row[0] if not isinstance(row, dict) else row.get("face_status") or "")
            attempts = int((row[1] if not isinstance(row, dict) else row.get("face_attempts")) or 0)
            if status == "done":
                return "done"
            if status == "failed" and attempts >= int(settings.get("max_attempts") or 2):
                return "failed"
            self.prioritize(int(photo_id))
            time.sleep(0.8)

    def status(self) -> dict:
        with self._cond:
            state = self._state
            engine_loaded = self._engine is not None
            current = dict(self._current) if self._current else None
            guard_reason = self._guard_reason
            last_error = self._last_error
            positive = len(self._priority)
            sample = dict(self._guard.last_sample) if self._guard.last_sample else None
        counts = face_status_counts()
        total = int(counts.get("photos") or 0)
        succeeded = int(counts.get("face_done") or 0)
        failed = int(counts.get("face_failed") or 0)
        completed = succeeded + failed
        progress = {
            "total": total,
            "completed": completed,
            "succeeded": succeeded,
            "failed": failed,
            "pending": int(counts.get("face_pending") or 0),
            "processing": int(counts.get("face_processing") or 0),
            "percent": round((completed / total) * 100, 1) if total else 0.0,
        }
        return {
            "state": state,
            "running": self._running,
            "engine_loaded": engine_loaded,
            "engine": "mock" if config.FACE_MOCK else "insightface",
            "current_photo": current,
            "guard_reason": guard_reason,
            "last_error": last_error,
            "priority_count": positive,
            "resource": sample,
            "counts": counts,
            "progress": progress,
        }


manager = FaceManager()
