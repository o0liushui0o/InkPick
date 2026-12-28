from __future__ import annotations

import csv
import hmac
import io
import json
import logging
import os
import platform
import re
import secrets
import socket
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psutil
from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
)
from flask.json.provider import DefaultJSONProvider
from PIL import Image, ImageOps
from psycopg2.errors import UniqueViolation
from psycopg2.extras import Json, RealDictCursor
from werkzeug.exceptions import HTTPException

import analyzer
import backup
import config
import db
import defaults
import faces
import inkframe
import jobs

# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
try:
    from logging.handlers import RotatingFileHandler

    _handler = RotatingFileHandler(
        str(config.LOG_FILE), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    _handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    )
    logging.getLogger().addHandler(_handler)
except Exception:
    pass

logger = logging.getLogger("inkpick.app")

START_TIME = time.time()
_thumb_lock = threading.Lock()


class ISOJSONProvider(DefaultJSONProvider):
    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, date):
            return obj.isoformat()
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, Path):
            return str(obj)
        return super().default(obj)


def _secret_key() -> str:
    if config.SECRET_KEY:
        return config.SECRET_KEY
    key_file = config.DATA_DIR / ".secret_key"
    try:
        if key_file.exists():
            val = key_file.read_text(encoding="utf-8").strip()
            if val:
                return val
        val = secrets.token_hex(32)
        key_file.write_text(val, encoding="utf-8")
        return val
    except Exception:
        return secrets.token_hex(32)


app = Flask(__name__, static_folder="static", template_folder="templates")
app.json = ISOJSONProvider(app)
app.secret_key = _secret_key()
app.config.update(
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

job_manager = jobs.JobManager()
scheduler = jobs.Scheduler(job_manager)
jobs.manager = job_manager  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 启动引导
# ---------------------------------------------------------------------------


def _bootstrap() -> None:
    for attempt in range(1, 31):
        try:
            db.ensure_schema()
            logger.info("database schema ready (attempt %s)", attempt)
            break
        except Exception as exc:
            logger.warning("waiting for database (%s/30): %s", attempt, exc)
            time.sleep(2)
    else:
        logger.error("database not ready after retries; app will keep serving health check failures")
    try:
        jobs.recover_orphans()
    except Exception:
        logger.exception("recover_orphans failed")
    try:
        db.reconcile_frame_displayed()
    except Exception:
        logger.exception("reconcile frame displayed flags failed")
    if not config.DISABLE_BACKGROUND:
        job_manager.start()
        scheduler.start()
        faces.manager.start()
        inkframe.manager.start()
        backup.manager.start()
        try:
            review_backfill = faces.reconcile_family_review()
            if review_backfill:
                logger.info("family review queue backfilled: %s photos", review_backfill)
        except Exception:
            logger.exception("family review backfill failed")
        logger.info("job manager, scheduler and face manager started")
        logger.info("电子相框选片服务已启动")
    logger.info("InkPick %s started (%s)", config.APP_VERSION, config.ALBUMS_DIR)


_bootstrap()


# ---------------------------------------------------------------------------
# 鉴权
# ---------------------------------------------------------------------------


def _auth_enabled() -> bool:
    return bool(config.ADMIN_PASSWORD)


@app.before_request
def _check_auth():
    if not _auth_enabled():
        return None
    path = request.path
    if path in ("/login", "/healthz") or path.startswith("/static/"):
        return None
    if session.get("auth"):
        return None
    if path.startswith("/api/"):
        return jsonify(error="未登录或会话已过期"), 401
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    if not _auth_enabled():
        return redirect("/")
    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        if hmac.compare_digest(password, config.ADMIN_PASSWORD):
            session["auth"] = True
            session.permanent = True
            logger.info("web console login success")
            return redirect(request.args.get("next") or "/")
        error = "密码错误"
    return render_template("login.html", error=error)


@app.route("/logout", methods=["POST", "GET"])
def logout():
    session.clear()
    if _auth_enabled():
        return redirect("/login")
    return redirect("/")


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/healthz")
def healthz():
    try:
        db.ping()
        return jsonify(status="ok", app=config.APP_NAME, version=config.APP_VERSION, db="connected")
    except Exception as exc:
        return jsonify(status="error", app=config.APP_NAME, version=config.APP_VERSION, db="disconnected", error=str(exc)), 503


@app.errorhandler(Exception)
def _handle_exception(exc):
    if isinstance(exc, HTTPException):
        if request.path.startswith("/api/"):
            return jsonify(error=exc.description), exc.code
        return exc
    logger.exception("unhandled exception on %s", request.path)
    return jsonify(error=str(exc)), 500


def _bad(message: str, code: int = 400):
    return jsonify(error=message), code


def _to_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "y")
    return default


def _body() -> dict:
    data = request.get_json(silent=True)
    if data is None:
        data = request.form.to_dict()
    if not isinstance(data, dict):
        raise ValueError("请求体必须是 JSON 对象")
    return data


def _int_list(value) -> list[int]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [x for x in re.split(r"[,\s]+", value) if x]
    out = []
    for item in value:
        try:
            out.append(int(item))
        except Exception:
            continue
    return out


# ---------------------------------------------------------------------------
# 设置
# ---------------------------------------------------------------------------


def _validate_section(section: str, payload: dict) -> dict:
    if section not in defaults.DEFAULT_SETTINGS:
        raise ValueError("未知设置分区")
    if not isinstance(payload, dict):
        raise ValueError("设置内容必须是对象")
    allowed = defaults.SECTION_KEYS.get(section, [])
    # 以当前值为基础做局部更新，避免只提交某几个键时把同分区其它设置重置为默认值。
    merged = dict(db.get_settings().get(section, defaults.DEFAULT_SETTINGS[section]))
    for key in allowed:
        if key in payload:
            merged[key] = payload[key]

    value: dict = {}
    for key in allowed:
        default = defaults.DEFAULT_SETTINGS[section].get(key)
        cur = merged.get(key)
        if isinstance(default, bool):
            cur = _to_bool(cur, default)
        elif isinstance(default, int) and not isinstance(default, bool):
            cur = int(cur)
        elif isinstance(default, float):
            cur = float(cur)
        elif isinstance(default, list):
            if isinstance(cur, str):
                cur = [x.strip() for x in re.split(r"[,\n]+", cur) if x.strip()]
            if not isinstance(cur, list):
                cur = []
        elif isinstance(default, str):
            cur = "" if cur is None else str(cur)
        elif default is None:
            cur = None
        if key in defaults.NUMERIC_BOUNDS and cur is not None:
            lo, hi = defaults.NUMERIC_BOUNDS[key]
            if float(cur) < lo or float(cur) > hi:
                raise ValueError(f"{key} 超出允许范围 [{lo}, {hi}]")
        value[key] = cur

    if section == "scan":
        exts: list[str] = []
        for e in value.get("extensions") or []:
            e = str(e).strip().lower()
            if not e:
                continue
            if not e.startswith("."):
                e = "." + e
            exts.append(e)
        value["extensions"] = exts or list(defaults.DEFAULT_SETTINGS["scan"]["extensions"])
        value["exclude_patterns"] = [
            str(x).strip() for x in (value.get("exclude_patterns") or []) if str(x).strip()
        ]
    elif section == "schedule":
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(value.get("daily_full_time") or "")):
            raise ValueError("daily_full_time 必须是 HH:MM 格式")
    elif section == "prompts":
        if not str(value.get("scoring_system") or "").strip():
            raise ValueError("打分标准提示词不能为空")
        if not str(value.get("scoring_user") or "").strip():
            raise ValueError("打分用户提示词不能为空")
    elif section == "face":
        if value.get("model_pack") not in defaults.VALID_FACE_MODEL_PACKS:
            raise ValueError("model_pack 必须是 buffalo_sc / buffalo_s / buffalo_l / antelopev2")
        if int(value.get("det_size") or 0) < 320 or int(value.get("det_size") or 0) > 1280:
            raise ValueError("det_size 需要在 320~1280 之间")
        if float(value.get("cluster_threshold") or 0) > 0.95 or float(value.get("match_threshold") or 0) > 0.95:
            raise ValueError("人脸匹配/聚合阈值需要在 0.1~0.95 之间")
        proxy = str(value.get("download_proxy") or "").strip()
        if proxy:
            if "://" not in proxy:
                proxy = "http://" + proxy
            if not re.match(r"^https?://", proxy, re.IGNORECASE):
                raise ValueError("模型下载代理仅支持 http:// 或 https:// 地址")
            parsed = urllib.parse.urlparse(proxy)
            if not parsed.hostname or not parsed.port:
                raise ValueError("模型下载代理格式应为 http://主机:端口，例如 http://host.docker.internal:7890")
            value["download_proxy"] = proxy
        accelerator = str(value.get("download_accelerator_url") or "").strip()
        if accelerator:
            if "://" not in accelerator:
                accelerator = "https://" + accelerator
            if not re.match(r"^https?://", accelerator, re.IGNORECASE):
                raise ValueError("模型下载加速地址仅支持 http:// 或 https:// 地址")
            parsed_accel = urllib.parse.urlparse(accelerator)
            if not parsed_accel.netloc:
                raise ValueError("模型下载加速地址格式不正确，例如 https://hf-mirror.com")
            value["download_accelerator_url"] = accelerator.rstrip("/")
    elif section == "photo_frame":
        raw_url = str(value.get("webdav_url") or "").strip()
        if raw_url:
            if not re.match(r"^https?://", raw_url, re.IGNORECASE):
                raise ValueError("坚果云 WebDAV 地址必须以 http:// 或 https:// 开头")
            parsed_url = urllib.parse.urlparse(raw_url)
            if not parsed_url.netloc:
                raise ValueError("坚果云 WebDAV 地址格式不正确")
        value["webdav_url"] = raw_url
        value["webdav_username"] = str(value.get("webdav_username") or "").strip()
        raw_dir = str(value.get("webdav_directory") or "").replace("\\", "/").strip()
        if ".." in [p for p in raw_dir.split("/") if p]:
            raise ValueError("坚果云数据目录不能包含 ..")
        clean_dir = "/".join(p for p in raw_dir.strip("/").split("/") if p)
        value["webdav_directory"] = ("/" + clean_dir) if clean_dir else ""
        if bool(value.get("enabled")):
            if not value["webdav_url"] or not value["webdav_username"] or not value.get("webdav_password"):
                raise ValueError("开启电子相框前，请填写坚果云 WebDAV 地址、账号和应用密码")
    return value


def _photo_frame_public(pf: dict) -> dict:
    out = dict(pf or {})
    password = str(out.get("webdav_password") or "")
    out["webdav_password"] = ""
    out["webdav_password_set"] = bool(password)
    return out


def _settings_public() -> dict:
    settings = db.get_settings()
    if isinstance(settings.get("photo_frame"), dict):
        settings["photo_frame"] = _photo_frame_public(settings["photo_frame"])
    return settings


@app.get("/api/settings")
def api_settings_get():
    return jsonify(settings=_settings_public())


@app.get("/api/defaults")
def api_defaults():
    return jsonify(
        settings=defaults.DEFAULT_SETTINGS,
        providers=defaults.PROVIDERS,
        face_model_packs=defaults.FACE_MODEL_PACKS,
    )


@app.put("/api/settings/<section>")
def api_settings_put(section: str):
    try:
        body = _body()
        if section == "photo_frame":
            body = dict(body)
            clear_password = _to_bool(body.pop("clear_webdav_password", False), False)
            password = str(body.get("webdav_password") or "").strip()
            if clear_password:
                body["webdav_password"] = ""
            elif not password or set(password) <= set("•*"):
                # The UI never receives the saved password.  Leaving the field
                # blank means "keep the existing password", not "clear it".
                body.pop("webdav_password", None)
        value = _validate_section(section, body)
        if section == "schedule":
            current = db.get_settings().get("schedule", {})
            for k in ("last_incremental_at", "last_daily_full_date"):
                value[k] = current.get(k)
        if section == "backup":
            current = db.get_settings().get("backup", {})
            for k in (
                "last_backup_at", "last_backup_attempt_at", "last_backup_status",
                "last_backup_error", "last_backup_size",
            ):
                value[k] = current.get(k)
        saved = db.save_setting_section(section, value)
        if section == "photo_frame":
            return jsonify(settings=_photo_frame_public(saved))
        return jsonify(settings=saved)
    except ValueError as exc:
        return _bad(str(exc))


@app.post("/api/settings/<section>/reset")
def api_settings_reset(section: str):
    if section not in defaults.DEFAULT_SETTINGS:
        return _bad("未知设置分区", 404)
    if section == "schedule":
        current = db.get_settings().get("schedule", {})
        value = dict(defaults.DEFAULT_SETTINGS["schedule"])
        for k in ("last_incremental_at", "last_daily_full_date"):
            value[k] = current.get(k)
        saved = db.save_setting_section("schedule", value)
    else:
        saved = db.reset_setting_section(section)
    if section == "photo_frame":
        return jsonify(settings=_photo_frame_public(saved))
    return jsonify(settings=saved)


# ---------------------------------------------------------------------------
# 模型渠道
# ---------------------------------------------------------------------------


@app.get("/api/channels")
def api_channels_list():
    rows = db.list_channels()
    return jsonify(channels=[db.channel_public(r) for r in rows])


@app.get("/api/ai/availability")
def api_ai_availability():
    channels = [
        ch for ch in db.list_channels(only_enabled=True)
        if ch.get("base_url") and ch.get("model_name")
    ]
    now = datetime.now()
    rows = []
    for ch in channels:
        ok = analyzer.channel_available(ch, now)
        rows.append({
            "id": ch.get("id"),
            "name": ch.get("name") or ch.get("model_name") or "",
            "available": ok,
        })
    return jsonify(
        enabled_count=len(channels),
        available_count=sum(1 for r in rows if r["available"]),
        available=any(r["available"] for r in rows),
        channels=rows,
    )


@app.get("/api/providers")
def api_providers():
    return jsonify(providers=defaults.PROVIDERS)


@app.get("/api/presets")
def api_presets():
    # 兼容旧前端/脚本
    return jsonify(providers=defaults.PROVIDERS)


def _channel_payload(body: dict, existing: dict | None = None) -> dict:
    existing = existing or {}
    out: dict = {}
    for key in ("name", "provider", "base_url", "model_name", "note"):
        if key in body:
            out[key] = "" if body[key] is None else str(body[key]).strip()
    if "priority" in body:
        out["priority"] = int(body["priority"])
    if "enabled" in body:
        out["enabled"] = _to_bool(body["enabled"])
    if "timeout_sec" in body:
        v = int(body["timeout_sec"])
        if v < 5 or v > 3600:
            raise ValueError("timeout_sec 需在 5~3600 秒之间")
        out["timeout_sec"] = v
    for key in ("temperature_main", "temperature_side"):
        if key in body:
            v = float(body[key])
            if v < 0 or v > 2:
                raise ValueError(f"{key} 需在 0~2 之间")
            out[key] = v
    if "extra_headers" in body:
        eh = body["extra_headers"]
        if isinstance(eh, str):
            eh = eh.strip()
            eh = json.loads(eh) if eh else None
        if eh is not None and not isinstance(eh, dict):
            raise ValueError("extra_headers 必须是 JSON 对象")
        out["extra_headers"] = eh
    if "extra_body" in body:
        eb = body["extra_body"]
        if isinstance(eb, str):
            eb = eb.strip()
            eb = json.loads(eb) if eb else None
        if eb is not None and not isinstance(eb, dict):
            raise ValueError("extra_body 必须是 JSON 对象")
        out["extra_body"] = eb
    if "availability" in body:
        out["availability"] = analyzer.parse_availability_rules(body.get("availability"))
    if "api_key" in body:
        val = body["api_key"]
        if val:
            out["api_key"] = str(val).strip()
        elif _to_bool(body.get("clear_api_key"), False):
            out["api_key"] = ""
        elif existing:
            pass  # 留空表示保持原值
        else:
            out["api_key"] = ""

    if existing:
        merged = {**existing, **out}
    else:
        merged = {
            "name": out.get("name") or "",
            "provider": out.get("provider", ""),
            "base_url": out.get("base_url", ""),
            "api_key": out.get("api_key", ""),
            "model_name": out.get("model_name", ""),
            "priority": out.get("priority", 100),
            "enabled": out.get("enabled", False),
            "timeout_sec": out.get("timeout_sec", 600),
            "temperature_main": out.get("temperature_main", 0.2),
            "temperature_side": out.get("temperature_side", 0.7),
            "extra_headers": out.get("extra_headers"),
            "extra_body": out.get("extra_body"),
            "availability": out.get("availability") or [],
            "note": out.get("note", ""),
        }
    if not str(merged.get("base_url") or "").strip():
        raise ValueError("base_url 不能为空")
    if not str(merged.get("model_name") or "").strip():
        raise ValueError("model_name 不能为空")
    if not str(merged.get("name") or "").strip():
        provider = str(merged.get("provider") or "").strip() or "模型"
        model_name = str(merged.get("model_name") or "").strip()
        merged["name"] = f"{provider} · {model_name}" if model_name else provider
    return merged


@app.post("/api/channels")
def api_channels_create():
    try:
        body = _body()
        data = _channel_payload(body)
        if "priority" not in body:
            with db.conn() as c:
                cur = c.cursor()
                cur.execute("SELECT COALESCE(MAX(priority), 0) + 10 AS p FROM channels")
                data["priority"] = int(cur.fetchone()[0])
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                "INSERT INTO channels(name, provider, base_url, api_key, model_name, priority, enabled, "
                "timeout_sec, temperature_main, temperature_side, extra_headers, extra_body, availability, note) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (
                    data.get("name"),
                    data.get("provider"),
                    data.get("base_url"),
                    data.get("api_key"),
                    data.get("model_name"),
                    int(data.get("priority", 100)),
                    bool(data.get("enabled", False)),
                    int(data.get("timeout_sec", 600)),
                    float(data.get("temperature_main", 0.2)),
                    float(data.get("temperature_side", 0.7)),
                    Json(data.get("extra_headers")) if data.get("extra_headers") is not None else None,
                    Json(data.get("extra_body")) if data.get("extra_body") is not None else None,
                    Json(data.get("availability") or []),
                    data.get("note"),
                ),
            )
            row = dict(cur.fetchone())
        return jsonify(channel=db.channel_public(row)), 201
    except ValueError as exc:
        return _bad(str(exc))


@app.put("/api/channels/<int:cid>")
def api_channels_update(cid: int):
    try:
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM channels WHERE id = %s", (cid,))
            existing = cur.fetchone()
            if not existing:
                return _bad("渠道不存在", 404)
            data = _channel_payload(_body(), dict(existing))
            fields = [
                "name", "provider", "base_url", "api_key", "model_name", "priority", "enabled",
                "timeout_sec", "temperature_main", "temperature_side", "extra_headers", "extra_body",
                "availability", "note",
            ]
            sets = ", ".join(f"{f} = %s" for f in fields)
            vals = []
            for f in fields:
                v = data.get(f)
                if f in ("extra_headers", "extra_body", "availability") and v is not None:
                    v = Json(v)
                vals.append(v)
            vals.append(cid)
            cur.execute(f"UPDATE channels SET {sets}, updated_at = now() WHERE id = %s RETURNING *", vals)
            row = dict(cur.fetchone())
        return jsonify(channel=db.channel_public(row))
    except ValueError as exc:
        return _bad(str(exc))


@app.delete("/api/channels/<int:cid>")
def api_channels_delete(cid: int):
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM channels WHERE id = %s RETURNING id", (cid,))
        row = cur.fetchone()
    if not row:
        return _bad("渠道不存在", 404)
    return jsonify(ok=True)


@app.post("/api/channels/<int:cid>/test")
def api_channels_test(cid: int):
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM channels WHERE id = %s", (cid,))
        row = cur.fetchone()
    if not row:
        return _bad("渠道不存在", 404)
    result = analyzer.test_channel(dict(row))
    return jsonify(result)


# ---------------------------------------------------------------------------
# 相册
# ---------------------------------------------------------------------------


def _album_with_counts(row: dict) -> dict:
    out = dict(row)
    for k in ("total", "analyzed", "pending", "failed"):
        out[k] = int(out.get(k) or 0)
    return out


@app.get("/api/albums")
def api_albums_list():
    settings = db.get_settings()
    exts = settings["scan"].get("extensions") or []
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT a.*, COUNT(p.id) AS total, "
            "COUNT(p.id) FILTER (WHERE p.status = 'analyzed') AS analyzed, "
            "COUNT(p.id) FILTER (WHERE p.status = 'pending') AS pending, "
            "COUNT(p.id) FILTER (WHERE p.status = 'failed') AS failed "
            "FROM albums a LEFT JOIN photos p ON p.album_id = a.id "
            "GROUP BY a.id ORDER BY a.id"
        )
        albums = [_album_with_counts(r) for r in cur.fetchall()]
    existing_paths = {a["path"] for a in albums}
    discovered = []
    base = config.ALBUMS_DIR
    if base.exists() and base.is_dir():
        extset = {
            str(e).lower() if str(e).startswith(".") else "." + str(e).lower()
            for e in exts
            if str(e).strip()
        }
        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            count, truncated = _count_images_limited(child, extset)
            discovered.append(
                {
                    "name": child.name,
                    "path": str(child),
                    "added": str(child) in existing_paths,
                    "image_count": count,
                    "count_truncated": truncated,
                }
            )
    return jsonify(albums=albums, discovered=discovered, albums_dir=str(config.ALBUMS_DIR))


def _count_images_limited(root: Path, exts: set[str], max_count: int = 5000) -> tuple[int, bool]:
    count = 0
    truncated = False
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                ext = os.path.splitext(name)[1].lower()
                if ext in exts:
                    count += 1
                    if count > max_count:
                        return max_count, True
    except Exception:
        pass
    return count, truncated


def _validate_album_path(raw: str) -> Path:
    raw = (raw or "").strip()
    if not raw:
        raise ValueError("相册路径不能为空")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError("请填写容器内的绝对路径，例如 /albums/family")
    try:
        rp = p.resolve(strict=True)
    except FileNotFoundError:
        raise ValueError(f"目录不存在：{raw}（请先在 compose 的 volumes 中挂载）")
    if not rp.is_dir():
        raise ValueError(f"路径不是目录：{raw}")
    if not config.ALLOW_ANY_ALBUM_PATH:
        base = config.ALBUMS_DIR.resolve()
        try:
            rp.relative_to(base)
        except ValueError:
            raise ValueError(
                f"路径必须位于相册根目录 {config.ALBUMS_DIR} 内；请把照片挂载到 /albums/<名称> 后重试"
            )
    return rp


def _normalize_extensions(value) -> list[str] | None:
    if value in (None, ""):
        return None
    if isinstance(value, str):
        value = [x.strip() for x in re.split(r"[,\n]+", value) if x.strip()]
    exts = []
    for e in value:
        e = str(e).strip().lower()
        if not e:
            continue
        if not e.startswith("."):
            e = "." + e
        exts.append(e)
    return exts or None


@app.post("/api/albums")
def api_albums_create():
    try:
        body = _body()
        settings = db.get_settings()
        rp = _validate_album_path(str(body.get("path", "")))
        name = str(body.get("name") or rp.name or "相册").strip()
        exts = _normalize_extensions(body.get("extensions"))
        recursive = _to_bool(body.get("recursive"), bool(settings["scan"].get("recursive", True)))
        skip_shots = _to_bool(
            body.get("skip_screenshots"), bool(settings["scan"].get("skip_screenshots", True))
        )
        enabled = _to_bool(body.get("enabled"), True)
        note = str(body.get("note") or "").strip() or None
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                "INSERT INTO albums(name, path, enabled, recursive, skip_screenshots, extensions, note) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (path) DO NOTHING RETURNING *",
                (
                    name,
                    str(rp),
                    enabled,
                    recursive,
                    skip_shots,
                    Json(exts) if exts else None,
                    note,
                ),
            )
            row = cur.fetchone()
            if not row:
                return _bad("该目录已经添加为相册", 409)
            row = dict(row)
        return jsonify(album=_album_with_counts(row)), 201
    except ValueError as exc:
        return _bad(str(exc))


@app.patch("/api/albums/<int:aid>")
@app.put("/api/albums/<int:aid>")
def api_albums_update(aid: int):
    try:
        body = _body()
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT * FROM albums WHERE id = %s", (aid,))
            existing = cur.fetchone()
            if not existing:
                return _bad("相册不存在", 404)
            fields = []
            vals = []
            if "name" in body:
                name = str(body["name"] or "").strip()
                if not name:
                    raise ValueError("相册名称不能为空")
                fields.append("name = %s")
                vals.append(name)
            for key in ("enabled", "recursive", "skip_screenshots"):
                if key in body:
                    fields.append(f"{key} = %s")
                    vals.append(_to_bool(body[key], bool(existing.get(key))))
            if "extensions" in body:
                exts = _normalize_extensions(body["extensions"])
                fields.append("extensions = %s")
                vals.append(Json(exts) if exts else None)
            if "note" in body:
                fields.append("note = %s")
                vals.append(str(body["note"] or "").strip() or None)
            if not fields:
                return jsonify(album=_album_with_counts(dict(existing)))
            vals.append(aid)
            cur.execute(f"UPDATE albums SET {', '.join(fields)} WHERE id = %s RETURNING *", vals)
            row = dict(cur.fetchone())
        return jsonify(album=_album_with_counts(row))
    except ValueError as exc:
        return _bad(str(exc))


@app.delete("/api/albums/<int:aid>")
def api_albums_delete(aid: int):
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM albums WHERE id = %s RETURNING id", (aid,))
        row = cur.fetchone()
    if not row:
        return _bad("相册不存在", 404)
    try:
        db.recompute_photo_groups()
    except Exception:
        logger.exception("failed to recompute groups after album delete")
    logger.info("album %s deleted (with its photo records)", aid)
    return jsonify(ok=True)


@app.post("/api/albums/<int:aid>/scan")
def api_albums_scan(aid: int):
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM albums WHERE id = %s", (aid,))
        album = cur.fetchone()
    if not album:
        return _bad("相册不存在", 404)
    settings = db.get_settings()
    try:
        counts = analyzer.sync_album(
            dict(album),
            settings["scan"],
            cleanup_deleted=bool(settings["scan"].get("cleanup_deleted", True)),
        )
    except Exception as exc:
        return _bad(f"扫描失败：{exc}", 500)
    return jsonify(counts=counts)


@app.post("/api/albums/<int:aid>/analyze")
def api_albums_analyze(aid: int):
    body = _body()
    mode = str(body.get("mode") or "pending")
    if mode not in ("pending", "full"):
        return _bad("mode 只能是 pending 或 full")
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT id FROM albums WHERE id = %s", (aid,))
        if not cur.fetchone():
            return _bad("相册不存在", 404)
    options: dict = {"force": mode == "full"}
    if body.get("concurrency") is not None:
        options["concurrency"] = int(body["concurrency"])
    if body.get("batch_limit") is not None:
        options["batch_limit"] = int(body["batch_limit"])
    if _to_bool(body.get("allow_outside_window"), False):
        options["allow_outside_window"] = True
    job_id = job_manager.enqueue("album", [aid], options)
    return jsonify(job_id=job_id)


@app.get("/api/photo-reviews")
def api_photo_reviews():
    try:
        after_id = int(request.args.get("after_id") or 0)
    except Exception:
        after_id = 0
    try:
        limit = max(1, min(50, int(request.args.get("limit") or 10)))
    except Exception:
        limit = 10
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT COUNT(*) AS n FROM photos WHERE status='analyzed' AND duplicate_of IS NULL "
            "AND review_status='pending' AND family_penalty >= 20"
        )
        total = int(cur.fetchone()["n"] or 0)
        cur.execute(
            "SELECT id, filename, album_id, width, height, memory_score, family_penalty, review_status "
            "FROM photos WHERE status='analyzed' AND duplicate_of IS NULL "
            "AND review_status='pending' AND family_penalty >= 20 AND id > %s "
            "ORDER BY id ASC LIMIT %s",
            (after_id, limit),
        )
        items = [dict(r) for r in cur.fetchall()]
    next_after_id = int(items[-1]["id"]) if items else after_id
    return jsonify(items=items, total=total, next_after_id=next_after_id,
                   has_more=bool(items and next_after_id < (items[-1]["id"] + 1)) and len(items) == limit)


@app.post("/api/photo-reviews/<int:pid>/action")
def api_photo_review_action(pid: int):
    body = _body()
    action = str(body.get("action") or "").strip()
    if action not in ("discard", "discard_above", "approve"):
        return _bad("不支持的审核动作")
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, filename, memory_score, review_status, family_penalty FROM photos "
            "WHERE id=%s FOR UPDATE",
            (pid,),
        )
        row = cur.fetchone()
        if not row:
            return _bad("照片不存在", 404)
        if row["review_status"] != "pending" or int(row["family_penalty"] or 0) < 20:
            return _bad("该照片已经不在待审核队列中", 409)
        if action == "discard_above":
            cur.execute(
                "SELECT id, filename, memory_score, review_status, reviewed_at FROM photos "
                "WHERE status='analyzed' AND duplicate_of IS NULL AND review_status='pending' "
                "AND family_penalty >= 20 AND id <= %s ORDER BY id ASC FOR UPDATE",
                (pid,),
            )
            rows = [dict(r) for r in cur.fetchall()]
        else:
            rows = [dict(row)]
        details = []
        before_status = "pending"
        for item in rows:
            before_score = item.get("memory_score")
            after_score = before_score
            after_status = "discarded"
            if action == "approve":
                after_score = min(100.0, float(before_score or 0.0) + 20.0)
                after_status = "approved"
            details.append({
                "id": int(item["id"]),
                "filename": item.get("filename"),
                "memory_score_before": before_score,
                "memory_score_after": after_score,
                "review_status_before": before_status,
                "review_status_after": after_status,
            })
        ids = [int(item["id"]) for item in rows]
        if action == "approve":
            cur.execute(
                "UPDATE photos SET memory_score=LEAST(100.0, COALESCE(memory_score,0)+20.0), "
                "review_status='approved', reviewed_at=now(), frame_selection_status='pending', "
                "updated_at=now() WHERE id = ANY(%s) AND review_status='pending'",
                (ids,),
            )
        else:
            cur.execute(
                "UPDATE photos SET review_status='discarded', reviewed_at=now(), updated_at=now() "
                "WHERE id = ANY(%s) AND review_status='pending'",
                (ids,),
            )
        cur.execute(
            "INSERT INTO photo_review_history(action, trigger_photo_id, trigger_filename, affected_count, details) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (action, pid, row.get("filename"), len(ids), Json(details)),
        )
        history_id = int(cur.fetchone()["id"])
        cur.execute(
            "SELECT COUNT(*) AS n FROM photos WHERE status='analyzed' AND duplicate_of IS NULL "
            "AND review_status='pending' AND family_penalty >= 20"
        )
        total = int(cur.fetchone()["n"] or 0)
    return jsonify(ok=True, action=action, affected_count=len(ids), review_total=total,
                   history_id=history_id, ids=ids)


@app.get("/api/photo-reviews/history")
def api_photo_review_history():
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, action, trigger_photo_id, trigger_filename, affected_count, created_at, undone_at "
            "FROM photo_review_history ORDER BY id DESC LIMIT 200"
        )
        rows = [dict(r) for r in cur.fetchall()]
    return jsonify(items=rows)


@app.post("/api/photo-reviews/history/<int:hid>/undo")
def api_photo_review_undo(hid: int):
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, details, undone_at FROM photo_review_history WHERE id=%s FOR UPDATE",
            (hid,),
        )
        row = cur.fetchone()
        if not row:
            return _bad("处理记录不存在", 404)
        if row.get("undone_at"):
            return _bad("这条处理记录已经撤销过", 409)
        details = row.get("details") or []
        restored = 0
        for item in details:
            try:
                photo_id = int(item.get("id"))
            except Exception:
                continue
            before_score = item.get("memory_score_before")
            cur.execute(
                "UPDATE photos SET memory_score=%s, review_status='pending', reviewed_at=NULL, "
                "frame_selection_status='pending', updated_at=now() WHERE id=%s",
                (before_score, photo_id),
            )
            restored += int(cur.rowcount or 0)
        cur.execute("UPDATE photo_review_history SET undone_at=now() WHERE id=%s", (hid,))
        cur.execute(
            "SELECT COUNT(*) AS n FROM photos WHERE status='analyzed' AND duplicate_of IS NULL "
            "AND review_status='pending' AND family_penalty >= 20"
        )
        total = int(cur.fetchone()["n"] or 0)
    return jsonify(ok=True, restored=restored, review_total=total)


@app.post("/api/albums/<int:aid>/face")
def api_albums_face(aid: int):
    """Prioritize face recognition for scanned but unfinished photos in an album."""
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT id FROM albums WHERE id = %s", (aid,))
        if not cur.fetchone():
            return _bad("相册不存在", 404)
    face_settings = db.get_settings().get("face") or {}
    if not face_settings.get("enabled"):
        return _bad("请先在“打分与文案 → 本地人脸识别”开启人脸识别", 409)
    with db.conn() as c:
        cur = c.cursor()
        cur.execute(
            "SELECT id FROM photos WHERE album_id = %s AND duplicate_of IS NULL "
            "AND face_status IN ('pending', 'failed') ORDER BY id",
            (aid,),
        )
        ids = [int(r[0]) for r in cur.fetchall()]
        if ids:
            cur.execute(
                "UPDATE photos SET face_status='pending', face_attempts=0, face_error=NULL, updated_at=now() "
                "WHERE id = ANY(%s) AND face_status='failed'",
                (ids,),
            )
    faces.manager.prioritize_many(ids)
    return jsonify(queued=len(ids))


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------


def _assign_queue_positions(rows: list[dict]) -> list[dict]:
    active = sorted(
        (r for r in rows if r.get("status") in ("queued", "running")),
        key=lambda r: int(r["id"]),
    )
    positions = {int(r["id"]): i + 1 for i, r in enumerate(active)}
    for row in rows:
        row["queue_position"] = positions.get(int(row["id"]))
    return rows


@app.get("/api/jobs")
def api_jobs_list():
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 100")
        rows = [dict(r) for r in cur.fetchall()]
    return jsonify(jobs=_assign_queue_positions(rows))


@app.post("/api/jobs")
def api_jobs_create():
    try:
        body = _body()
        kind = str(body.get("kind") or "incremental")
        if kind not in ("full", "incremental", "album"):
            return _bad("kind 只能是 full / incremental / album")
        album_ids = _int_list(body.get("album_ids"))
        options = body.get("options") if isinstance(body.get("options"), dict) else {}
        clean_options: dict = {}
        if options.get("force") is not None:
            clean_options["force"] = _to_bool(options.get("force"))
        if options.get("concurrency") is not None:
            cval = int(options["concurrency"])
            if cval < 1 or cval > 32:
                raise ValueError("并发数需在 1~32 之间")
            clean_options["concurrency"] = cval
        if options.get("batch_limit") is not None:
            bval = int(options["batch_limit"])
            if bval < 0:
                raise ValueError("batch_limit 不能为负数")
            clean_options["batch_limit"] = bval
        if _to_bool(options.get("allow_outside_window"), False):
            clean_options["allow_outside_window"] = True
        if kind == "album" and not album_ids:
            return _bad("相册分析需要指定 album_ids")
        job_id = job_manager.enqueue(kind, album_ids or None, clean_options)
        return jsonify(job_id=job_id), 201
    except ValueError as exc:
        return _bad(str(exc))


@app.get("/api/jobs/<int:jid>")
def api_jobs_detail(jid: int):
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT * FROM jobs WHERE id = %s", (jid,))
        job = cur.fetchone()
        if not job:
            return _bad("任务不存在", 404)
        cur.execute(
            "SELECT id, ts, level, message FROM job_logs WHERE job_id = %s ORDER BY id DESC LIMIT 1000",
            (jid,),
        )
        logs = [dict(r) for r in cur.fetchall()]
    return jsonify(job=dict(job), logs=logs)


@app.post("/api/jobs/<int:jid>/cancel")
def api_jobs_cancel(jid: int):
    ok = job_manager.cancel(jid)
    if not ok:
        return _bad("任务无法取消（不存在或已结束）", 409)
    return jsonify(ok=True)


# ---------------------------------------------------------------------------
# 人脸 / 人物管理
# ---------------------------------------------------------------------------


@app.get("/api/faces/status")
def api_faces_status():
    return jsonify(
        face=faces.manager.status(),
        settings=db.get_settings().get("face", {}),
    )


@app.get("/api/faces/model/status")
def api_face_model_status():
    settings = db.get_settings().get("face") or {}
    pack = (request.args.get("pack") or settings.get("model_pack") or "buffalo_l").strip()
    if pack not in defaults.VALID_FACE_MODEL_PACKS:
        return _bad("未知模型包")
    return jsonify(
        download=faces.model_download_status(),
        installed=faces.model_pack_installed(pack),
        model_pack=pack,
    )


@app.post("/api/faces/model/download")
def api_face_model_download():
    settings = db.get_settings().get("face") or {}
    try:
        faces.start_model_download(settings)
    except ValueError as exc:
        return _bad(str(exc))
    except RuntimeError as exc:
        return _bad(str(exc), 409)
    pack = str(settings.get("model_pack") or "buffalo_l")
    return jsonify(
        download=faces.model_download_status(),
        installed=faces.model_pack_installed(pack),
        model_pack=pack,
    )


# ---------------------------------------------------------------------------
# 电子相框：选片、预览、坚果云 WebDAV
# ---------------------------------------------------------------------------


def _iso_value(value) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _frame_date(value: str):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except Exception:
        return None


def _frame_selection_threshold() -> float:
    return float((db.get_settings().get("photo_frame") or {}).get("memory_threshold") or 70.0)


@app.get("/api/frame-selection")
def api_frame_selection():
    try:
        after_id = int(request.args.get("after_id") or 0)
    except Exception:
        after_id = 0
    try:
        limit = max(1, min(50, int(request.args.get("limit") or 10)))
    except Exception:
        limit = 10
    threshold = _frame_selection_threshold()
    items, total = db.list_frame_selection_candidates(threshold, after_id, limit)
    next_after_id = int(items[-1]["id"]) if items else after_id
    return jsonify(
        items=items,
        total=total,
        threshold=threshold,
        next_after_id=next_after_id,
        has_more=bool(items and len(items) == limit and len(items) < total),
    )


@app.post("/api/frame-selection/<int:pid>/action")
def api_frame_selection_action(pid: int):
    body = _body()
    action = str(body.get("action") or "").strip()
    if action not in ("confirm", "confirm_above", "remove"):
        return _bad("不支持的选片库动作")
    threshold = _frame_selection_threshold()
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, filename, memory_score, frame_selection_status FROM photos WHERE id=%s FOR UPDATE",
            (pid,),
        )
        row = cur.fetchone()
        if not row:
            return _bad("照片不存在", 404)
        if row["frame_selection_status"] != "pending" or float(row["memory_score"] or 0) <= threshold:
            return _bad("该照片不在选片库中", 409)
        if action == "confirm_above":
            cur.execute(
                "SELECT id, filename, memory_score, frame_selection_status FROM photos "
                "WHERE status='analyzed' AND duplicate_of IS NULL AND exif_date IS NOT NULL "
                "AND exif_date <> '' AND frame_selection_status='pending' AND memory_score > %s "
                "AND lower(path) NOT LIKE '%%screenshot%%' AND lower(filename) NOT LIKE '%%screenshot%%' "
                "AND id <= %s ORDER BY id ASC FOR UPDATE",
                (threshold, pid),
            )
            rows = [dict(r) for r in cur.fetchall()]
        else:
            rows = [dict(row)]
        details = []
        after_status = "removed" if action == "remove" else "approved"
        for item in rows:
            details.append({
                "id": int(item["id"]),
                "filename": item.get("filename"),
                "frame_selection_status_before": "pending",
                "frame_selection_status_after": after_status,
                "memory_score": item.get("memory_score"),
            })
        ids = [int(item["id"]) for item in rows]
        cur.execute(
            "UPDATE photos SET frame_selection_status=%s, updated_at=now() "
            "WHERE id = ANY(%s) AND frame_selection_status='pending'",
            (after_status, ids),
        )
        cur.execute(
            "INSERT INTO frame_selection_history(action, trigger_photo_id, trigger_filename, "
            "affected_count, details) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (action, pid, row.get("filename"), len(ids), Json(details)),
        )
        history_id = int(cur.fetchone()["id"])
        cur.execute(
            "SELECT COUNT(*) AS n FROM photos WHERE status='analyzed' AND memory_score IS NOT NULL "
            "AND memory_score > %s AND duplicate_of IS NULL AND exif_date IS NOT NULL AND exif_date <> '' "
            "AND frame_selection_status='pending' "
            "AND lower(path) NOT LIKE '%%screenshot%%' AND lower(filename) NOT LIKE '%%screenshot%%'",
            (threshold,),
        )
        total = int(cur.fetchone()["n"] or 0)
    return jsonify(ok=True, action=action, affected_count=len(ids), selection_total=total,
                   history_id=history_id, ids=ids)


@app.get("/api/frame-selection/history")
def api_frame_selection_history():
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, action, trigger_photo_id, trigger_filename, affected_count, created_at, undone_at "
            "FROM frame_selection_history ORDER BY id DESC LIMIT 200"
        )
        rows = [dict(r) for r in cur.fetchall()]
    return jsonify(items=rows)


@app.post("/api/frame-selection/history/<int:hid>/undo")
def api_frame_selection_undo(hid: int):
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, details, undone_at FROM frame_selection_history WHERE id=%s FOR UPDATE",
            (hid,),
        )
        row = cur.fetchone()
        if not row:
            return _bad("处理记录不存在", 404)
        if row.get("undone_at"):
            return _bad("这条处理记录已经撤销过", 409)
        restored = 0
        for item in row.get("details") or []:
            try:
                photo_id = int(item.get("id"))
            except Exception:
                continue
            cur.execute(
                "UPDATE photos SET frame_selection_status='pending', updated_at=now() WHERE id=%s",
                (photo_id,),
            )
            restored += int(cur.rowcount or 0)
        cur.execute("UPDATE frame_selection_history SET undone_at=now() WHERE id=%s", (hid,))
        threshold = _frame_selection_threshold()
        cur.execute(
            "SELECT COUNT(*) AS n FROM photos WHERE status='analyzed' AND memory_score IS NOT NULL "
            "AND memory_score > %s AND duplicate_of IS NULL AND exif_date IS NOT NULL AND exif_date <> '' "
            "AND frame_selection_status='pending' "
            "AND lower(path) NOT LIKE '%%screenshot%%' AND lower(filename) NOT LIKE '%%screenshot%%'",
            (threshold,),
        )
        total = int(cur.fetchone()["n"] or 0)
    return jsonify(ok=True, restored=restored, selection_total=total)


@app.get("/api/inkframe/status")
def api_inkframe_status():
    settings = db.get_settings()
    pf = settings.get("photo_frame") or {}
    days = max(1, int(pf.get("days_ahead") or 30))
    today = date.today()
    window = inkframe._window_dates(days, today)
    start, end = window[0], window[-1]
    local_rows = {r["display_date"]: r for r in db.list_frame_outputs(start, end)}
    refresh = _to_bool(request.args.get("refresh"), False)
    remote_files, remote_error = inkframe.manager.remote_files(force=refresh)
    rows = []
    for d in window:
        filename = f"{d.isoformat()}.bin"
        local = local_rows.get(d)
        remote = remote_files.get(filename) if remote_files is not None else None
        local_info = None
        if local:
            selection = local.get("selection_json") or {}
            local_info = {
                "photo_id": local.get("photo_id"),
                "photo_path": local.get("photo_path"),
                "photo_filename": Path(str(local.get("photo_path") or "")).name,
                "status": local.get("status"),
                "error": local.get("error"),
                "bin_size": local.get("bin_size"),
                "webdav_path": local.get("webdav_path"),
                "updated_at": _iso_value(local.get("updated_at")),
                "uploaded_at": _iso_value(local.get("uploaded_at")),
                "memory_score": selection.get("chosen_memory_score"),
                "used_md": selection.get("used_md"),
                "day_offset": selection.get("day_offset"),
                "fallback_global": selection.get("fallback_global"),
                "attempted_count": selection.get("attempted_count"),
                "ai_ok": bool((local.get("ai_json") or [{}])[-1].get("ok")) if local.get("ai_json") else None,
            }
        preview_exists = bool(local and local.get("preview_path") and Path(str(local["preview_path"])).exists())
        bin_exists = bool(local and local.get("bin_path") and Path(str(local["bin_path"])).exists())
        remote_size = int(remote.get("size") or 0) if remote else None
        rows.append({
            "date": d.isoformat(),
            "filename": filename,
            "local": local_info,
            "remote": {
                "exists": bool(remote),
                "size": remote_size,
                "size_ok": bool(remote and remote_size == inkframe.BIN_BYTES),
            } if remote_files is not None else None,
            "preview_exists": preview_exists or bool(remote and remote_size == inkframe.BIN_BYTES),
            "bin_exists": bin_exists or bool(remote),
            "preview_url": f"/api/inkframe/preview/{d.isoformat()}.png",
            "bin_url": f"/api/inkframe/bin/{filename}",
        })
    return jsonify(
        ok=True,
        today=today.isoformat(),
        days=days,
        expected_bin_bytes=inkframe.BIN_BYTES,
        enabled=bool(pf.get("enabled")),
        webdav_configured=inkframe._webdav_configured(pf),
        webdav_directory=pf.get("webdav_directory") or "",
        remote_error=remote_error,
        state=inkframe.manager.status(),
        dates=rows,
    )


@app.post("/api/inkframe/run")
def api_inkframe_run():
    pf = db.get_settings().get("photo_frame") or {}
    if not inkframe._webdav_configured(pf):
        return _bad("请先填写坚果云 WebDAV 地址、账号和应用密码")
    body = _body()
    queued = inkframe.manager.enqueue_daily(
        manual=True, allow_outside_window=_to_bool(body.get("allow_outside_window"), False)
    )
    return jsonify(queued=queued, state=inkframe.manager.status()), 202


@app.post("/api/inkframe/reselect")
def api_inkframe_reselect():
    try:
        body = _body()
        target = _frame_date(str(body.get("date") or ""))
        if not target:
            return _bad("日期格式应为 YYYY-MM-DD")
        pf = db.get_settings().get("photo_frame") or {}
        if not inkframe._webdav_configured(pf):
            return _bad("请先填写坚果云 WebDAV 地址、账号和应用密码")
        days = max(1, int(pf.get("days_ahead") or 30))
        if target not in inkframe._window_dates(days, date.today()):
            return _bad("只能重新选择未来窗口内的日期")
        queued = inkframe.manager.enqueue_reselect(
            target.isoformat(), manual=True,
            allow_outside_window=_to_bool(body.get("allow_outside_window"), False),
        )
        return jsonify(queued=queued, state=inkframe.manager.status()), 202
    except ValueError as exc:
        return _bad(str(exc))


@app.get("/api/inkframe/preview/<date_str>.png")
def api_inkframe_preview(date_str: str):
    target = _frame_date(date_str)
    if not target:
        abort(404)
    rec = db.get_frame_output(target)
    if rec and rec.get("preview_path"):
        p = Path(str(rec["preview_path"]))
        if p.exists() and p.is_file():
            return send_file(str(p), mimetype="image/png", max_age=0)
    pf = db.get_settings().get("photo_frame") or {}
    if not inkframe._webdav_configured(pf):
        abort(404)
    try:
        client = inkframe._webdav_client(pf)
        data = client.get_file(f"{target.isoformat()}.bin")
        image = inkframe.decode_e6_bin(data)
    except Exception as exc:
        logger.warning("读取电子相框预览失败：%s", exc)
        abort(404)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    p = inkframe.FRAME_PREVIEW_DIR / f"{target.isoformat()}.png"
    try:
        inkframe._atomic_write(p, buf.getvalue())
    except Exception:
        pass
    return Response(buf.getvalue(), mimetype="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/inkframe/bin/<filename>")
def api_inkframe_bin(filename: str):
    match = inkframe.BIN_NAME_RE.match(filename)
    if not match:
        abort(404)
    target = _frame_date(match.group(1))
    if not target:
        abort(404)
    rec = db.get_frame_output(target)
    if rec and rec.get("bin_path"):
        p = Path(str(rec["bin_path"]))
        if p.exists() and p.is_file():
            return send_file(str(p), mimetype="application/octet-stream", as_attachment=True, download_name=filename, max_age=0)
    pf = db.get_settings().get("photo_frame") or {}
    if not inkframe._webdav_configured(pf):
        abort(404)
    try:
        data = inkframe._webdav_client(pf).get_file(filename)
    except Exception:
        abort(404)
    return Response(data, mimetype="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    })


@app.get("/api/persons")
def api_persons_list():
    search = (request.args.get("search") or "").strip()
    try:
        limit = int(request.args.get("limit", "500"))
    except Exception:
        limit = 500
    return jsonify(persons=faces.list_persons(search, limit))


@app.post("/api/persons")
def api_persons_create():
    try:
        body = _body()
        face_ids = _int_list(body.get("face_ids"))
        if face_ids:
            with db.conn() as c:
                cur = c.cursor()
                cur.execute("SELECT COUNT(*) FROM faces WHERE id = ANY(%s)", (face_ids,))
                if int(cur.fetchone()[0]) != len(set(face_ids)):
                    return _bad("部分人脸不存在")
        person = faces.create_person(face_ids, body.get("name"), body.get("tags"))
        return jsonify(person=person), 201
    except Exception as exc:
        return _bad(str(exc))


@app.get("/api/persons/<int:pid>")
def api_person_detail(pid: int):
    person = faces.get_person(pid)
    if not person:
        return _bad("人物不存在", 404)
    return jsonify(person=person)


@app.patch("/api/persons/<int:pid>")
def api_person_update(pid: int):
    if not faces.get_person(pid):
        return _bad("人物不存在", 404)
    try:
        body = _body()
        fields = {k: body[k] for k in ("name", "tags", "note", "cover_face_id") if k in body}
        person = faces.update_person(pid, fields)
        return jsonify(person=person)
    except Exception as exc:
        return _bad(str(exc))


@app.delete("/api/persons/<int:pid>")
def api_person_delete(pid: int):
    if not faces.delete_person(pid):
        return _bad("人物不存在", 404)
    return jsonify(ok=True)


@app.post("/api/persons/merge")
def api_persons_merge():
    try:
        body = _body()
        source_id = int(body.get("source_id"))
        target_id = int(body.get("target_id"))
        person = faces.merge_persons(source_id, target_id)
        return jsonify(person=person)
    except Exception as exc:
        return _bad(str(exc))


@app.post("/api/person-relations")
def api_person_relation_add():
    try:
        body = _body()
        relation = faces.add_relation(
            int(body.get("person_id")),
            int(body.get("related_person_id")),
            str(body.get("relation") or ""),
            str(body.get("note") or ""),
        )
        return jsonify(relation=relation), 201
    except Exception as exc:
        return _bad(str(exc))


@app.delete("/api/person-relations/<int:rid>")
def api_person_relation_delete(rid: int):
    if not faces.delete_relation(rid):
        return _bad("关系不存在", 404)
    return jsonify(ok=True)


@app.get("/api/faces")
def api_faces_list():
    try:
        limit = int(request.args.get("limit", "120"))
        offset = int(request.args.get("offset", "0"))
    except Exception:
        limit, offset = 120, 0
    rows, total = faces.list_unassigned_faces(limit, offset)
    return jsonify(faces=rows, total=total)


@app.get("/api/faces/<int:fid>/thumb")
def api_face_thumb(fid: int):
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("SELECT thumb_name FROM faces WHERE id = %s", (fid,))
        row = cur.fetchone()
    if not row or not row[0]:
        abort(404)
    p = config.FACE_THUMB_DIR / str(row[0])
    if not p.is_file():
        abort(404)
    return send_file(p, mimetype="image/jpeg", max_age=86400)


@app.post("/api/faces/cluster")
def api_faces_cluster():
    try:
        body = _body()
        s = db.get_settings().get("face", {})
        match_threshold = float(body.get("match_threshold", s.get("match_threshold", 0.42)))
        cluster_threshold = float(body.get("cluster_threshold", s.get("cluster_threshold", 0.38)))
        if not (0.1 <= match_threshold <= 0.95 and 0.1 <= cluster_threshold <= 0.95):
            raise ValueError("阈值需要在 0.1~0.95 之间")
        result = faces.cluster_unassigned(cluster_threshold, match_threshold)
        return jsonify(result=result)
    except Exception as exc:
        return _bad(str(exc))


@app.post("/api/faces/rematch")
def api_faces_rematch():
    try:
        body = _body()
        s = db.get_settings().get("face", {})
        threshold = float(body.get("threshold", s.get("match_threshold", 0.42)))
        if not (0.1 <= threshold <= 0.95):
            raise ValueError("阈值需要在 0.1~0.95 之间")
        matched = faces.match_unassigned(threshold)
        return jsonify(matched=matched)
    except Exception as exc:
        return _bad(str(exc))


@app.post("/api/faces/assign")
def api_faces_assign():
    try:
        body = _body()
        face_ids = _int_list(body.get("face_ids"))
        person_id = int(body.get("person_id"))
        if not faces.get_person(person_id):
            return _bad("人物不存在", 404)
        affected = faces.assign_faces(face_ids, person_id)
        return jsonify(affected=affected)
    except Exception as exc:
        return _bad(str(exc))


@app.post("/api/faces/unassign")
def api_faces_unassign():
    try:
        body = _body()
        affected = faces.unassign_faces(_int_list(body.get("face_ids")))
        return jsonify(affected=affected)
    except Exception as exc:
        return _bad(str(exc))


@app.post("/api/faces/redetect")
def api_faces_redetect():
    try:
        body = _body()
        scope = str(body.get("scope") or "")
        ids = _int_list(body.get("photo_ids"))
        if ids:
            pass
        elif scope == "failed":
            with db.conn() as c:
                cur = c.cursor()
                cur.execute("SELECT id FROM photos WHERE face_status = 'failed'")
                ids = [int(r[0]) for r in cur.fetchall()]
        elif scope == "all":
            with db.conn() as c:
                cur = c.cursor()
                cur.execute("SELECT id FROM photos")
                ids = [int(r[0]) for r in cur.fetchall()]
        else:
            return _bad("需要 photo_ids 或 scope=failed/all")
        count = faces.reset_photos_for_face(ids)
        face_enabled = bool(db.get_settings().get("face", {}).get("enabled"))
        return jsonify(reset=count, face_enabled=face_enabled)
    except Exception as exc:
        return _bad(str(exc))


@app.post("/api/photos/<int:pid>/face")
def api_photo_face_redetect(pid: int):
    if not _get_photo(pid):
        return _bad("照片不存在", 404)
    count = faces.reset_photos_for_face([pid])
    return jsonify(reset=count)


# ---------------------------------------------------------------------------
# 照片图库
# ---------------------------------------------------------------------------

PHOTO_SORTS = {
    "memory_desc": "p.memory_score DESC NULLS LAST, p.id DESC",
    "memory_asc": "p.memory_score ASC NULLS LAST, p.id DESC",
    "beauty_desc": "p.beauty_score DESC NULLS LAST, p.id DESC",
    "beauty_asc": "p.beauty_score ASC NULLS LAST, p.id DESC",
    "analyzed_desc": "p.analyzed_at DESC NULLS LAST, p.id DESC",
    "analyzed_asc": "p.analyzed_at ASC NULLS LAST, p.id DESC",
    "date_desc": "p.exif_date DESC NULLS LAST, p.id DESC",
    "date_asc": "p.exif_date ASC NULLS LAST, p.id DESC",
    "filename_asc": "p.filename ASC, p.id ASC",
    "id_desc": "p.id DESC",
    "id_asc": "p.id ASC",
}


def _photo_filters(args) -> tuple[str, list]:
    where: list[str] = []
    params: list = []

    def val(name: str, default: str = "") -> str:
        return (args.get(name) or default).strip()

    album_id = val("album_id")
    if album_id.isdigit() and int(album_id) > 0:
        where.append("p.album_id = %s")
        params.append(int(album_id))
    status = val("status")
    if status in ("analyzed", "pending", "failed", "duplicate"):
        where.append("p.status = %s")
        params.append(status)
    face_status = val("face_status")
    if face_status in ("pending", "processing", "done", "failed"):
        where.append("p.face_status = %s")
        params.append(face_status)
    displayed = val("displayed")
    if displayed in ("yes", "true", "1"):
        where.append("p.frame_displayed = TRUE")
    elif displayed in ("no", "false", "0"):
        where.append("p.frame_displayed = FALSE")
    dedupe = val("dedupe")
    if dedupe == "duplicate":
        where.append("p.duplicate_of IS NOT NULL")
    elif dedupe == "burst":
        where.append("p.duplicate_of IS NULL AND p.burst_group IS NOT NULL")
    elif dedupe == "normal":
        where.append("p.duplicate_of IS NULL AND p.burst_group IS NULL")
    person_id = val("person_id")
    if person_id.isdigit():
        where.append("EXISTS (SELECT 1 FROM faces f WHERE f.photo_id = p.id AND f.person_id = %s)")
        params.append(int(person_id))
    for key, op in (("min_memory", ">="), ("max_memory", "<="), ("min_beauty", ">="), ("max_beauty", "<=")):
        raw = val(key)
        if raw:
            try:
                num = float(raw)
            except ValueError:
                continue
            col = "p.memory_score" if "memory" in key else "p.beauty_score"
            where.append(f"{col} {op} %s")
            params.append(num)
    has_side = val("has_side")
    if has_side in ("yes", "true", "1"):
        where.append("(p.side_caption IS NOT NULL AND p.side_caption <> '')")
    elif has_side in ("no", "false", "0"):
        where.append("(p.side_caption IS NULL OR p.side_caption = '')")
    has_gps = val("has_gps")
    if has_gps in ("yes", "true", "1"):
        where.append("(p.exif_gps_lat IS NOT NULL AND p.exif_gps_lon IS NOT NULL)")
    elif has_gps in ("no", "false", "0"):
        where.append("(p.exif_gps_lat IS NULL OR p.exif_gps_lon IS NULL)")
    typ = val("type")
    if typ:
        where.append("p.type ILIKE %s")
        params.append(f"%{typ}%")
    date_from = val("date_from")
    if date_from:
        where.append("p.exif_date >= %s")
        params.append(date_from)
    date_to = val("date_to")
    if date_to:
        where.append("p.exif_date <= %s")
        params.append(date_to)
    analyzed_from = val("analyzed_from")
    if analyzed_from:
        where.append("p.analyzed_at >= %s::date")
        params.append(analyzed_from)
    analyzed_to = val("analyzed_to")
    if analyzed_to:
        where.append("p.analyzed_at < (%s::date + 1)")
        params.append(analyzed_to)
    search = val("search")
    if search:
        like = f"%{search}%"
        where.append(
            "(p.caption ILIKE %s OR COALESCE(p.side_caption,'') ILIKE %s OR COALESCE(p.reason,'') ILIKE %s "
            "OR p.path ILIKE %s OR p.filename ILIKE %s OR COALESCE(p.type,'') ILIKE %s "
            "OR COALESCE(p.exif_city,'') ILIKE %s OR EXISTS ("
            "SELECT 1 FROM faces sf JOIN persons sp ON sp.id = sf.person_id "
            "WHERE sf.photo_id = p.id AND (COALESCE(sp.name,'') ILIKE %s OR sp.tags::text ILIKE %s)))"
        )
        params.extend([like] * 9)
    return (" AND ".join(where) if where else "TRUE"), params


@app.get("/api/photos")
def api_photos_list():
    where_sql, params = _photo_filters(request.args)
    try:
        page = max(1, int(request.args.get("page", "1")))
    except Exception:
        page = 1
    try:
        page_size = int(request.args.get("page_size", "24"))
    except Exception:
        page_size = 24
    page_size = max(1, min(200, page_size))
    sort = PHOTO_SORTS.get(request.args.get("sort", "analyzed_desc"), PHOTO_SORTS["analyzed_desc"])
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(f"SELECT COUNT(*) AS n FROM photos p WHERE {where_sql}", params)
        total = int(cur.fetchone()["n"])
        offset = (page - 1) * page_size
        cur.execute(
            "SELECT p.id, p.album_id, a.name AS album_name, p.filename, p.path, p.status, "
            "p.memory_score, p.beauty_score, p.type, p.caption, p.side_caption, p.reason, "
            "p.exif_date, p.exif_datetime, p.exif_city, p.exif_gps_lat, p.exif_gps_lon, "
            "p.width, p.height, p.orientation, p.model_used, p.analyzed_at, p.edited_at, "
            "p.updated_at, p.cost_seconds, p.attempts, p.error, p.file_size, "
            "p.face_status, p.face_count, p.face_error, p.frame_displayed, p.frame_displayed_at, "
            "p.duplicate_of, p.burst_group, p.sharpness "
            "FROM photos p JOIN albums a ON a.id = p.album_id "
            f"WHERE {where_sql} ORDER BY {sort} LIMIT %s OFFSET %s",
            params + [page_size, offset],
        )
        items = [dict(r) for r in cur.fetchall()]
    pages = max(1, (total + page_size - 1) // page_size)
    return jsonify(items=items, total=total, page=page, page_size=page_size, pages=pages)


@app.get("/api/photos/export")
def api_photos_export():
    where_sql, params = _photo_filters(request.args)
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT p.id, a.name AS album_name, p.filename, p.path, p.status, p.memory_score, p.beauty_score, "
            "p.type, p.caption, p.side_caption, p.reason, p.exif_datetime, p.exif_date, p.exif_city, "
            "p.exif_make, p.exif_model, p.exif_iso, p.exif_exposure_time, p.exif_f_number, p.exif_focal_length, "
            "p.exif_gps_lat, p.exif_gps_lon, p.exif_gps_alt, p.width, p.height, p.orientation, "
            "p.model_used, p.side_model_used, p.cost_seconds, p.analyzed_at, p.edited_at, p.attempts, p.error, "
            "p.face_status, p.face_count, p.frame_displayed, p.frame_displayed_at, "
            "p.duplicate_of, p.burst_group, p.sharpness "
            "FROM photos p JOIN albums a ON a.id = p.album_id "
            f"WHERE {where_sql} ORDER BY p.id ASC LIMIT 200000",
            params,
        )
        rows = cur.fetchall()
    cols = [
        "id", "album_name", "filename", "path", "status", "memory_score", "beauty_score", "type",
        "caption", "side_caption", "reason", "exif_datetime", "exif_date", "exif_city", "exif_make",
        "exif_model", "exif_iso", "exif_exposure_time", "exif_f_number", "exif_focal_length",
        "exif_gps_lat", "exif_gps_lon", "exif_gps_alt", "width", "height", "orientation",
        "model_used", "side_model_used", "cost_seconds", "analyzed_at", "edited_at", "attempts", "error",
        "face_status", "face_count", "frame_displayed", "frame_displayed_at",
        "duplicate_of", "burst_group", "sharpness",
    ]
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(cols)
    for r in rows:
        writer.writerow([r.get(k) for k in cols])
    filename = f"inkpick-photos-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _get_photo(pid: int):
    with db.conn() as c:
        cur = c.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT p.*, a.name AS album_name, a.path AS album_path "
            "FROM photos p JOIN albums a ON a.id = p.album_id WHERE p.id = %s",
            (pid,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


@app.get("/api/photos/<int:pid>")
def api_photos_detail(pid: int):
    row = _get_photo(pid)
    if not row:
        return _bad("照片不存在", 404)
    face_rows = faces.list_photo_faces(pid)
    return jsonify(photo=row, faces=face_rows)


@app.patch("/api/photos/<int:pid>")
def api_photos_update(pid: int):
    try:
        body = _body()
        row = _get_photo(pid)
        if not row:
            return _bad("照片不存在", 404)
        fields: dict = {}
        for key in ("caption", "side_caption", "reason", "type"):
            if key in body:
                val = body[key]
                fields[key] = None if val is None else str(val).strip()
        for key in ("memory_score", "beauty_score"):
            if key in body:
                val = body[key]
                if val is None or val == "":
                    fields[key] = None
                else:
                    num = float(val)
                    if num < 0 or num > 100:
                        raise ValueError(f"{key} 需在 0~100 之间")
                    fields[key] = round(num, 2)
        if not fields:
            return jsonify(photo=row)
        if "memory_score" in fields:
            fields["frame_selection_status"] = "pending"
        sets = ", ".join(f"{k} = %s" for k in fields)
        vals = list(fields.values()) + [pid]
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                f"UPDATE photos SET {sets}, edited_at = now(), updated_at = now() WHERE id = %s",
                vals,
            )
        return jsonify(photo=_get_photo(pid))
    except ValueError as exc:
        return _bad(str(exc))


@app.delete("/api/photos/<int:pid>")
def api_photos_delete(pid: int):
    faces.delete_photo_face_data([pid])
    with db.conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM photos WHERE id = %s RETURNING id", (pid,))
        row = cur.fetchone()
    if not row:
        return _bad("照片不存在", 404)
    try:
        db.recompute_photo_groups()
    except Exception:
        logger.exception("failed to recompute groups after photo delete")
    return jsonify(ok=True)


@app.post("/api/photos/<int:pid>/analyze")
def api_photos_analyze(pid: int):
    row = _get_photo(pid)
    if not row:
        return _bad("照片不存在", 404)
    body = _body()
    options = {"photo_id": pid}
    if _to_bool(body.get("allow_outside_window"), False):
        options["allow_outside_window"] = True
    job_id = job_manager.enqueue("single", None, options)
    return jsonify(job_id=job_id)


@app.get("/api/photos/<int:pid>/image")
def api_photos_image(pid: int):
    row = _get_photo(pid)
    if not row:
        abort(404)
    p = Path(str(row["path"]))
    if not p.is_file():
        return _bad("文件不存在（可能已被移动或删除）", 404)
    return send_file(p, conditional=True, max_age=3600)


@app.get("/api/photos/<int:pid>/thumbnail")
def api_photos_thumbnail(pid: int):
    try:
        w = int(request.args.get("w", "480"))
    except Exception:
        w = 480
    w = max(64, min(1600, w))
    row = _get_photo(pid)
    if not row:
        abort(404)
    p = Path(str(row["path"]))
    if not p.is_file():
        return _bad("文件不存在", 404)
    cache = config.THUMB_DIR / f"{pid}_{int(float(row.get('file_mtime') or 0))}_{w}.jpg"
    if not cache.exists():
        with _thumb_lock:
            if not cache.exists():
                try:
                    with Image.open(p) as im:
                        im = ImageOps.exif_transpose(im)
                        if im.mode in ("RGBA", "LA"):
                            bg = Image.new("RGB", im.size, (255, 255, 255))
                            bg.paste(im, mask=im.split()[-1])
                            im = bg
                        elif im.mode != "RGB":
                            im = im.convert("RGB")
                        im.thumbnail((w, w), Image.LANCZOS)
                        tmp = cache.with_suffix(".tmp")
                        im.save(tmp, format="JPEG", quality=82, optimize=True)
                        tmp.replace(cache)
                except Exception as exc:
                    return _bad(f"缩略图生成失败：{exc}", 500)
    return send_file(cache, mimetype="image/jpeg", max_age=86400)


# ---------------------------------------------------------------------------
# 数据库 / 系统 / 日志 / 概览
# ---------------------------------------------------------------------------


@app.get("/api/overview")
def api_overview():
    settings = db.get_settings()
    status = db.db_status()
    counts: dict = {}
    active_jobs: list[dict] = []
    recent_jobs: list[dict] = []
    try:
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                "SELECT COUNT(*) AS albums, COUNT(*) FILTER (WHERE enabled) AS albums_enabled FROM albums"
            )
            counts.update(dict(cur.fetchone()))
            cur.execute("SELECT COUNT(*) AS photos FROM photos")
            counts["photos"] = int(cur.fetchone()["photos"])
            for st in ("analyzed", "pending", "failed", "duplicate"):
                cur.execute("SELECT COUNT(*) AS n FROM photos WHERE status = %s", (st,))
                counts[f"photos_{st}"] = int(cur.fetchone()["n"])
            cur.execute(
                "SELECT COUNT(*) AS n FROM photos WHERE side_caption IS NOT NULL AND side_caption <> ''"
            )
            counts["with_side_caption"] = int(cur.fetchone()["n"])
            cur.execute(
                "SELECT COUNT(*) AS n FROM photos WHERE exif_gps_lat IS NOT NULL AND exif_gps_lon IS NOT NULL"
            )
            counts["with_gps"] = int(cur.fetchone()["n"])
            cur.execute("SELECT COUNT(*) AS n FROM channels")
            counts["channels"] = int(cur.fetchone()["n"])
            cur.execute("SELECT COUNT(*) AS n FROM channels WHERE enabled")
            counts["channels_enabled"] = int(cur.fetchone()["n"])
            cur.execute("SELECT MAX(analyzed_at) AS last FROM photos WHERE analyzed_at IS NOT NULL")
            last_analyzed = cur.fetchone()["last"]
            cur.execute("SELECT * FROM jobs WHERE status IN ('queued','running') ORDER BY id ASC")
            active_jobs = [dict(r) for r in cur.fetchall()]
            active_jobs = _assign_queue_positions(active_jobs)
            cur.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 8")
            recent_jobs = [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        logger.exception("overview query failed")
        counts["error"] = str(exc)
        last_analyzed = None
    try:
        counts.update(faces.face_status_counts())
    except Exception:
        logger.exception("overview face counts failed")
    sched = settings.get("schedule", {})
    now_utc = datetime.now(timezone.utc)
    next_incremental = None
    if sched.get("incremental_enabled"):
        interval = float(sched.get("incremental_interval_minutes") or 60)
        raw = sched.get("last_incremental_at")
        last = None
        if raw:
            try:
                last = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
            except Exception:
                last = None
        due = (last + timedelta(minutes=interval)) if last else now_utc
        next_incremental = due.isoformat() if due >= now_utc else now_utc.isoformat()
    return jsonify(
        app={"name": config.APP_NAME, "name_zh": config.APP_NAME_ZH, "version": config.APP_VERSION},
        counts=counts,
        db=status,
        settings=_settings_public(),
        active_jobs=active_jobs,
        recent_jobs=recent_jobs,
        last_analyzed_at=last_analyzed,
        next_incremental_at=next_incremental,
        scheduler_tick_seconds=config.SCHEDULER_TICK_SECONDS,
    )


@app.get("/api/database/backups")
def api_database_backups():
    try:
        return jsonify(backup.describe())
    except Exception as exc:
        return jsonify({
            "configured": False,
            "cloud": {"items": [], "error": str(exc)},
            "error": str(exc),
        }), 200


@app.post("/api/database/backups/run")
def api_database_backup_run():
    settings = db.get_settings()
    if not backup._webdav_configured(settings):  # noqa: SLF001 - same module state
        return _bad("请先在“电子相框”配置坚果云 WebDAV 账号和应用密码", 409)
    if not backup.manager.trigger_backup():
        return _bad("备份或恢复正在运行，请稍候", 409)
    return jsonify(ok=True, started=True, in_progress=True), 202


@app.post("/api/database/backups/restore")
def api_database_backup_restore():
    body = _body()
    if not bool(body.get("confirm")):
        return _bad("恢复数据库需要明确确认")
    meta_name = str(body.get("meta_name") or backup.META_NAME)
    dump_name = str(body.get("dump_name") or backup.DUMP_NAME)
    try:
        result = backup.manager.restore(meta_name, dump_name)
    except backup.BackupError as exc:
        return _bad(str(exc))
    except Exception as exc:
        logger.exception("database restore failed")
        return _bad(f"恢复失败：{exc}", 500)
    return jsonify(result)


@app.get("/api/db/status")
def api_db_status():
    return jsonify(db=db.db_status())


@app.get("/api/system")
def api_system():
    vm = psutil.virtual_memory()
    disk_data = psutil.disk_usage(str(config.DATA_DIR))
    albums_usage = None
    if config.ALBUMS_DIR.exists():
        try:
            albums_usage = psutil.disk_usage(str(config.ALBUMS_DIR))._asdict()
        except Exception:
            albums_usage = None
    try:
        proc = psutil.Process()
        uptime = max(0.0, time.time() - proc.create_time())
    except Exception:
        uptime = time.time() - START_TIME
    return jsonify(
        app={"name": config.APP_NAME, "name_zh": config.APP_NAME_ZH, "version": config.APP_VERSION},
        python=platform.python_version(),
        platform=platform.platform(),
        hostname=socket.gethostname(),
        cpu_count=os.cpu_count(),
        loadavg=list(os.getloadavg()) if hasattr(os, "getloadavg") else None,
        memory={
            "total": vm.total,
            "available": vm.available,
            "percent": vm.percent,
        },
        disk_data={
            "total": disk_data.total,
            "used": disk_data.used,
            "free": disk_data.free,
            "percent": disk_data.percent,
        },
        disk_albums=albums_usage,
        paths={
            "albums_dir": str(config.ALBUMS_DIR),
            "data_dir": str(config.DATA_DIR),
            "log_file": str(config.LOG_FILE),
            "face_model_dir": str(config.FACE_MODEL_DIR),
            "face_thumb_dir": str(config.FACE_THUMB_DIR),
        },
        database={"url": db._mask_url(config.DATABASE_URL)},
        uptime_seconds=round(uptime, 1),
        background_enabled=not config.DISABLE_BACKGROUND,
        scheduler_tick_seconds=config.SCHEDULER_TICK_SECONDS,
        face_mock=config.FACE_MOCK,
    )


_LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ (\w+) \[([^\]]+)\] (.*)$"
)


def _simple_log_message(message: str, technical: bool = False) -> str:
    msg = str(message or "").strip()
    job_match = re.match(r"^\[job (\d+)\]\s*(.*)$", msg, re.S)
    if job_match:
        msg = f"任务 #{job_match.group(1)}：{job_match.group(2)}"
    replacements = [
        (r"^人脸模型下载失败：([^（]+)（.*）$", r"人脸模型下载失败：\1（请检查加速地址或代理，详情请切换到调试模式）"),
        (r"^(.*?)渠道 (.+?) 失败（冷却 ([0-9.]+)s）：.*$", r"\1AI 渠道「\2」调用失败，已自动尝试下一个渠道（冷却 \3 秒）"),
        (r"^所有 (\d+) 个渠道均请求失败（最后错误：.*）$", "所有 AI 渠道都调用失败，请检查模型渠道的 API 设置"),
        (r"^待处理 (\d+) 张，并发 (\d+)，候选渠道 (\d+) 个$", r"准备分析 \1 张照片（并发 \2，可用 AI 渠道 \3 个）"),
        (r"^database schema ready \(attempt \d+\)$", "数据库结构已就绪"),
        (r"^waiting for database \(\d+/30\):.*$", "数据库还没准备好，正在等待重试"),
        (r"^database not ready after retries; app will keep serving health check failures$", "数据库连接失败，程序会继续重试"),
        (r"^job manager, scheduler and face manager started$", "后台任务、定时调度和人脸识别服务已启动"),
        (r"^web console login success$", "已登录 Web 控制台"),
        (r"^album (\d+) deleted \(with its photo records\)$", r"已删除相册 #\1 及其照片记录"),
        (r"^scheduler queued incremental job (\d+)$", r"定时增量任务 #\1 已加入队列"),
        (r"^scheduler queued daily full job (\d+)$", r"每日全量任务 #\1 已加入队列"),
        (r"^InkPick (.+) started \((.*)\)$", r"InkPick \1 已启动，相册目录：\2"),
        (r"^加载人脸模型：pack=(\S+) det_size=(\d+) threads=(\d+)（首次启用需要下载模型）$", r"正在加载人脸模型：\1（线程 \3；首次启用需要下载模型）"),
        (r"^开始下载人脸模型：(.+)（来源：HF 镜像 .*，约 .*）$", r"开始下载人脸模型：\1（来源：HF 镜像）"),
        (r"^开始下载人脸模型：(.+)（来源：GitHub 官方，约 .*）$", r"开始下载人脸模型：\1（来源：GitHub 官方）"),
        (r"^开始下载人脸模型：(.+)（(直连|已配置代理|[^，]+)，https?://.*）$", r"开始下载人脸模型：\1（\2）"),
        (r"^unhandled exception on (.+)$", r"接口 \1 处理出错（详情请切换到调试模式）"),
        (r"^face manager error$", "人脸识别后台出错（详情请切换到调试模式）"),
        (r"^scheduler tick failed$", "定时调度检查出错（详情请切换到调试模式）"),
        (r"^job (\d+) crashed$", r"任务 #\1 异常中断（详情请切换到调试模式）"),
        (r"^overview query failed$", "概览统计读取失败（详情请切换到调试模式）"),
        (r"^overview face counts failed$", "概览人脸统计读取失败（详情请切换到调试模式）"),
        (r"^recover[_ ]orphans failed$", "启动恢复未完成任务失败（详情请切换到调试模式）"),
        (r"^failed to write job log$", "任务日志写入失败（详情请切换到调试模式）"),
        (r"^failed to update job (\d+)$", r"任务 #\1 状态更新失败（详情请切换到调试模式）"),
        (r"^failed to mark photo (\d+) failed$", r"照片 #\1 失败状态记录失败（详情请切换到调试模式）"),
        (r"^job manager: claim failed$", "任务队列读取失败（详情请切换到调试模式）"),
        (r"^failed to record incremental run time$", "增量任务运行时间记录失败（详情请切换到调试模式）"),
        (r"^failed to finish job (\d+)$", r"任务 #\1 结束状态记录失败（详情请切换到调试模式）"),
        (r"^failed to load face index$", "人脸索引加载失败（详情请切换到调试模式）"),
        (r"^failed to build face context for photo (\d+)$", r"照片 #\1 的人脸上下文读取失败（详情请切换到调试模式）"),
        (r"^failed to recover face processing status$", "恢复人脸识别任务状态失败（详情请切换到调试模式）"),
        (r"^failed to mark face status for photo (\d+)$", r"照片 #\1 的人脸状态记录失败（详情请切换到调试模式）"),
        (r"^failed to get face counts$", "人脸统计读取失败（详情请切换到调试模式）"),
        (r"^failed to check pending face photos$", "检查待识别人脸失败（详情请切换到调试模式）"),
        (r"^failed to remove face thumbnail (.+)$", "清理人脸缩略图失败（详情请切换到调试模式）"),
        (r"^failed to read face status for photo (\d+)$", r"读取照片 #\1 的人脸状态失败（详情请切换到调试模式）"),
    ]
    for pattern, replacement in replacements:
        new = re.sub(pattern, replacement, msg)
        if new != msg:
            msg = new
            break
    if technical and re.search(r"[A-Za-z]{4,}", msg) and not re.search(r"[\u4e00-\u9fff]", msg):
        return "程序内部出现错误（详情请切换到调试模式）"
    return msg


def _simple_log_lines(raw_lines: list[str]) -> list[str]:
    records: list[dict] = []
    for line in raw_lines:
        match = _LOG_LINE_RE.match(line)
        if match:
            records.append(
                {
                    "time": match.group(1),
                    "level": match.group(2).upper(),
                    "name": match.group(3),
                    "message": match.group(4),
                    "extra": [],
                }
            )
        elif records:
            records[-1]["extra"].append(line)
    output: list[str] = []
    for rec in records:
        if rec["level"] == "DEBUG":
            continue
        technical = bool(rec["extra"])
        msg = _simple_log_message(rec["message"], technical)
        prefix = "✖ " if rec["level"] in ("ERROR", "CRITICAL") else "⚠ " if rec["level"] == "WARNING" else ""
        output.append(f"{rec['time']}  {prefix}{msg}")
    return output


def _group_raw_log_lines(raw_lines: list[str]) -> list[str]:
    """Keep multi-line traceback blocks together while determining log order."""
    groups: list[str] = []
    for line in raw_lines:
        if _LOG_LINE_RE.match(line) or not groups:
            groups.append(line)
        else:
            groups[-1] += "\n" + line
    return groups


@app.get("/api/logs")
def api_logs():
    try:
        lines = int(request.args.get("lines", "200"))
    except Exception:
        lines = 200
    lines = max(1, min(5000, lines))
    mode = str(request.args.get("mode") or "simple").strip().lower()
    debug = mode in ("debug", "full", "raw", "1", "true")
    path = config.LOG_FILE
    content = ""
    if path.exists():
        try:
            with path.open("rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 1024 * 1024))
                content = f.read().decode("utf-8", errors="replace")
        except Exception:
            content = ""
    all_lines = content.splitlines()
    if debug:
        result = list(reversed(_group_raw_log_lines(all_lines)[-lines:]))
    else:
        result = list(reversed(_simple_log_lines(all_lines)[-lines:]))
    return jsonify(
        lines=result,
        mode="debug" if debug else "simple",
        file=str(path),
        count=len(result),
        raw_count=len(all_lines),
    )


@app.get("/api/logs/download")
def api_logs_download():
    if not config.LOG_FILE.exists():
        return _bad("日志文件不存在", 404)
    return send_file(
        config.LOG_FILE,
        as_attachment=True,
        download_name="inkpick.log",
        mimetype="text/plain",
    )


@app.get("/api/logout")
def api_logout_get():
    session.clear()
    return jsonify(ok=True)


# 兼容 gunicorn 直接引用
application = app

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=config.PORT, debug=False)
