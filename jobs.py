from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from psycopg2.extras import Json, RealDictCursor

import analyzer
import config
import db
import faces

logger = logging.getLogger("inkpick.jobs")

KIND_LABELS = {
    "full": "全量分析",
    "incremental": "增量分析",
    "album": "相册分析",
    "single": "单张重分析",
}


def job_log(job_id: int, level: str, message: str) -> None:
    msg = str(message)[:2000]
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "INSERT INTO job_logs(job_id, level, message) VALUES (%s, %s, %s)",
                (job_id, level, msg),
            )
    except Exception:
        logger.exception("failed to write job log")
    lvl = {"error": logging.ERROR, "warning": logging.WARNING}.get(level, logging.INFO)
    logger.log(lvl, "[job %s] %s", job_id, msg)


def _set_job(job_id: int, **fields) -> None:
    if not fields:
        return
    cols = []
    vals = []
    for k, v in fields.items():
        cols.append(f"{k} = %s")
        vals.append(v)
    vals.append(job_id)
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(f"UPDATE jobs SET {', '.join(cols)} WHERE id = %s", vals)
    except Exception:
        logger.exception("failed to update job %s", job_id)


def _process_target(job_id: int, target: dict, settings: dict, channels: list[dict],
                    cancel_check: Optional[Callable[[], bool]] = None,
                    allow_outside_window: bool = False) -> tuple[str, str | None]:
    photo_id = target["id"]
    path = Path(str(target["path"]))
    filename = target.get("filename") or path.name

    def log(msg: str) -> None:
        job_log(job_id, "warning", f"[{filename}] {msg}")

    try:
        if not path.exists():
            raise FileNotFoundError(f"文件不存在：{path}")
        face_settings = settings.get("face") or {}
        face_enabled = bool(face_settings.get("enabled"))
        if face_enabled and face_settings.get("require_before_analysis"):
            _set_job(job_id, message=f"等待人脸识别：{filename}")
            log("等待人脸识别完成后再分析…")
            face_state = faces.manager.wait_until_ready(photo_id, cancel_check=cancel_check)
            if face_state == "cancelled":
                return "skipped", "任务取消，未分析"
            if face_state == "failed":
                log("人脸识别失败（已超过最大尝试次数），跳过分析")
                return "skipped", "人脸识别失败"
            if face_state == "missing":
                return "failed", "照片不存在"
            if face_state == "disabled":
                log("人脸识别未启用，跳过等待直接分析")
        face_context = faces.photo_face_context(photo_id) if face_enabled else ""
        score_cap = faces.photo_memory_cap(photo_id)
        rec = analyzer.analyze_photo(
            path, settings, channels, log=log, face_context=face_context,
            score_cap=score_cap, allow_outside_window=allow_outside_window,
        )
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                """
                UPDATE photos SET
                    status = 'analyzed', attempts = attempts + 1, error = NULL,
                    caption = %s, type = %s, memory_score = %s, beauty_score = %s, reason = %s,
                    side_caption = %s, width = %s, height = %s, orientation = %s,
                    exif_json = %s, raw_json = %s, exif_datetime = %s, exif_date = %s,
                    exif_make = %s, exif_model = %s, exif_iso = %s, exif_exposure_time = %s,
                    exif_f_number = %s, exif_focal_length = %s, exif_gps_lat = %s, exif_gps_lon = %s,
                    exif_gps_alt = %s, exif_city = %s, model_used = %s, side_model_used = %s,
                    cost_seconds = %s, analyzed_at = now(), edited_at = NULL,
                    frame_selection_status = 'pending', updated_at = now()
                WHERE id = %s
                """,
                (
                    rec["caption"],
                    rec["type"],
                    rec["memory_score"],
                    rec["beauty_score"],
                    rec["reason"],
                    rec["side_caption"],
                    rec["width"],
                    rec["height"],
                    rec["orientation"],
                    Json(rec["exif_json"]),
                    Json(rec["raw_json"]),
                    rec["exif_datetime"],
                    rec["exif_date"],
                    rec["exif_make"],
                    rec["exif_model"],
                    rec["exif_iso"],
                    rec["exif_exposure_time"],
                    rec["exif_f_number"],
                    rec["exif_focal_length"],
                    rec["exif_gps_lat"],
                    rec["exif_gps_lon"],
                    rec["exif_gps_alt"],
                    rec["exif_city"],
                    rec["model_used"],
                    rec["side_model_used"],
                    rec["cost_seconds"],
                    photo_id,
                ),
            )
        faces.apply_family_review(photo_id, rec.get("memory_score"))
        return "ok", None
    except Exception as exc:
        err = str(exc)[:2000]
        try:
            with db.conn() as c:
                cur = c.cursor()
                cur.execute(
                    "UPDATE photos SET status='failed', attempts = attempts + 1, error = %s, "
                    "updated_at = now() WHERE id = %s",
                    (err, photo_id),
                )
        except Exception:
            logger.exception("failed to mark photo %s failed", photo_id)
        return "failed", err


class JobManager:
    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._active_job_id: int | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        with self._cond:
            self._stop = False
        self._thread = threading.Thread(target=self._loop, name="inkpick-job-manager", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def enqueue(self, kind: str, album_ids: list[int] | None = None, options: dict | None = None) -> int:
        db.ensure_schema()
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "INSERT INTO jobs(kind, album_ids, options) VALUES (%s, %s, %s) RETURNING id",
                (kind, Json(album_ids or []), Json(options or {})),
            )
            job_id = cur.fetchone()[0]
        with self._cond:
            self._cond.notify()
        return int(job_id)

    def cancel(self, job_id: int) -> bool:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute("SELECT status FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
            if not row:
                return False
            status = row[0]
            if status == "queued":
                cur.execute(
                    "UPDATE jobs SET status='cancelled', cancel_requested=TRUE, finished_at=now(), "
                    "message='已取消（尚未开始）' WHERE id = %s",
                    (job_id,),
                )
                return True
            if status == "running":
                cur.execute("UPDATE jobs SET cancel_requested=TRUE WHERE id = %s", (job_id,))
                return True
        return False

    def _claim_next(self) -> dict | None:
        with db.conn() as c:
            cur = c.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                "SELECT * FROM jobs WHERE status = 'queued' ORDER BY id ASC LIMIT 1 FOR UPDATE SKIP LOCKED"
            )
            row = cur.fetchone()
            if not row:
                return None
            cur.execute(
                "UPDATE jobs SET status='running', started_at=now() WHERE id = %s RETURNING *",
                (row["id"],),
            )
            return dict(cur.fetchone())

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stop:
                    return
            try:
                job = self._claim_next()
            except Exception:
                logger.exception("job manager: claim failed")
                job = None
            if job is None:
                with self._cond:
                    self._cond.wait(timeout=1.5)
                continue
            self._active_job_id = int(job["id"])
            try:
                self._run_job(job)
            except Exception as exc:
                logger.exception("job %s crashed", job["id"])
                self._finish_failed(job["id"], str(exc))
            finally:
                self._active_job_id = None

    def _is_cancel_requested(self, job_id: int) -> bool:
        try:
            with db.conn() as c:
                cur = c.cursor()
                cur.execute("SELECT cancel_requested FROM jobs WHERE id = %s", (job_id,))
                row = cur.fetchone()
                return bool(row and row[0])
        except Exception:
            return False

    def _mark_incremental_run(self) -> None:
        try:
            db.update_setting_patch("schedule", {"last_incremental_at": datetime.now(timezone.utc).isoformat()})
        except Exception:
            logger.exception("failed to record incremental run time")

    def _finish_failed(self, job_id: int, error: str) -> None:
        err = str(error)[:2000]
        try:
            with db.conn() as c:
                cur = c.cursor()
                cur.execute(
                    "UPDATE jobs SET status='failed', error=%s, message=%s, finished_at=now() WHERE id=%s",
                    (err, f"失败：{err}", job_id),
                )
        except Exception:
            logger.exception("failed to finish job %s", job_id)
        job_log(job_id, "error", f"任务失败：{err}")

    def _run_job(self, job: dict) -> None:
        job_id = int(job["id"])
        kind = job["kind"]
        album_ids = job.get("album_ids") or []
        options = job.get("options") or {}
        settings = db.get_settings()
        scan_settings = settings["scan"]
        analysis_settings = settings["analysis"]

        job_log(job_id, "info", f"开始任务：{KIND_LABELS.get(kind, kind)}")
        face_settings = settings.get("face") or {}
        if face_settings.get("require_before_analysis") and not face_settings.get("enabled"):
            job_log(job_id, "warning", "已开启“仅分析已人脸识别的照片”，但人脸识别模块未启用，将直接分析。")
        targets: list[dict] = []
        scan_cancelled = False

        if kind == "single":
            photo_id = options.get("photo_id")
            if not photo_id:
                raise RuntimeError("单张分析任务缺少 photo_id")
            with db.conn() as c:
                cur = c.cursor(cursor_factory=RealDictCursor)
                cur.execute("SELECT id, album_id, path, filename FROM photos WHERE id = %s", (photo_id,))
                row = cur.fetchone()
            if not row:
                raise RuntimeError(f"照片不存在：{photo_id}")
            targets = [dict(row)]
            album_filter = None
        else:
            with db.conn() as c:
                cur = c.cursor(cursor_factory=RealDictCursor)
                if album_ids:
                    cur.execute("SELECT * FROM albums WHERE id = ANY(%s) ORDER BY id", (album_ids,))
                else:
                    cur.execute("SELECT * FROM albums WHERE enabled = TRUE ORDER BY id")
                albums = [dict(r) for r in cur.fetchall()]
            if not albums:
                job_log(job_id, "warning", "没有可用的相册（请先在控制台添加并启用相册）")
            for album in albums:
                try:
                    _set_job(job_id, message=f"正在扫描相册「{album['name']}」…")
                    album_name = album["name"]

                    def on_scan_progress(done: int, total: int, name: str = album_name) -> None:
                        _set_job(job_id, message=f"扫描相册「{name}」：{done}/{total}")

                    counts = analyzer.sync_album(
                        album,
                        scan_settings,
                        cleanup_deleted=bool(scan_settings.get("cleanup_deleted", True)),
                        progress=on_scan_progress,
                        cancel_check=lambda: self._is_cancel_requested(job_id),
                    )
                    job_log(
                        job_id,
                        "info",
                        f"扫描相册「{album['name']}」：发现 {counts['found']} 张，新增 {counts['added']}，"
                        f"变更 {counts['changed']}，清理 {counts['removed']}",
                    )
                    if counts.get("cancelled"):
                        scan_cancelled = True
                        job_log(job_id, "warning", f"扫描相册「{album['name']}」已取消")
                        break
                except Exception as exc:
                    job_log(job_id, "warning", f"扫描相册「{album['name']}」失败：{exc}")
            if scan_cancelled:
                with db.conn() as c:
                    cur = c.cursor()
                    cur.execute(
                        "UPDATE jobs SET status='cancelled', message='扫描已取消（已提交扫描到的照片）', "
                        "current_path=NULL, finished_at=now() WHERE id=%s",
                        (job_id,),
                    )
                job_log(job_id, "warning", "任务结束：扫描已取消")
                return
            album_filter = [a["id"] for a in albums]
            force = bool(options.get("force")) or kind == "full"
            if album_filter:
                targets = analyzer.select_targets(kind, album_filter, force, analysis_settings)
            else:
                targets = []

        limit = int(options.get("batch_limit") if options.get("batch_limit") is not None else analysis_settings.get("batch_limit") or 0)
        if limit and limit > 0:
            targets = targets[:limit]

        total = len(targets)
        _set_job(job_id, total=total, message="扫描完成，准备分析")
        if total == 0:
            with db.conn() as c:
                cur = c.cursor()
                cur.execute(
                    "UPDATE jobs SET status='completed', message='没有需要处理的照片', finished_at=now() WHERE id=%s",
                    (job_id,),
                )
            job_log(job_id, "info", "没有需要处理的照片")
            if kind == "incremental":
                self._mark_incremental_run()
            return

        channels = db.list_channels(only_enabled=True)
        channels = [ch for ch in channels if ch.get("base_url") and ch.get("model_name")]
        if not channels:
            raise RuntimeError("没有启用的模型渠道，请先在控制台添加并启用至少一个渠道")
        allow_outside_window = bool(options.get("allow_outside_window"))
        channels = analyzer.available_channels(channels, allow_outside_window=allow_outside_window)
        if not channels:
            raise RuntimeError("当前时间段没有处于可用时段的模型渠道；请调整可用时段，或手动确认费用后重试")
        if allow_outside_window:
            job_log(job_id, "info", "已确认在非可用时段使用 AI 渠道，本任务将使用全部启用渠道")

        try:
            concurrency = int(options.get("concurrency") if options.get("concurrency") is not None else analysis_settings.get("concurrency") or 1)
        except Exception:
            concurrency = 1
        concurrency = max(1, min(32, concurrency))
        job_log(job_id, "info", f"待处理 {total} 张，并发 {concurrency}，候选渠道 {len(channels)} 个")

        completed = succeeded = failed = skipped_count = 0
        cancelled = False
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            pending: dict = {}
            next_idx = 0
            while next_idx < total or pending:
                if not cancelled and self._is_cancel_requested(job_id):
                    cancelled = True
                    job_log(job_id, "warning", "收到取消请求，等待进行中的照片完成…")
                while (not cancelled) and next_idx < total and len(pending) < concurrency:
                    t = targets[next_idx]
                    next_idx += 1
                    fut = executor.submit(
                        _process_target, job_id, t, settings, channels,
                        lambda jid=job_id: self._is_cancel_requested(jid),
                        allow_outside_window,
                    )
                    pending[fut] = t
                if not pending:
                    break
                done, _ = wait(list(pending.keys()), timeout=1.0, return_when=FIRST_COMPLETED)
                for fut in done:
                    t = pending.pop(fut)
                    try:
                        result, err = fut.result()
                    except Exception as exc:
                        result, err = "failed", str(exc)
                    completed += 1
                    if result == "ok":
                        succeeded += 1
                        job_log(job_id, "info", f"完成：{t.get('filename', '')} （{completed}/{total}）")
                    elif result == "skipped":
                        skipped_count += 1
                        job_log(job_id, "warning", f"跳过：{t.get('filename', '')}：{err or '未完成'}")
                    else:
                        failed += 1
                        job_log(job_id, "error", f"失败：{t.get('filename', '')}：{err}")
                    _set_job(
                        job_id,
                        processed=completed,
                        succeeded=succeeded,
                        failed=failed,
                        skipped=skipped_count,
                        current_path=t.get("filename"),
                    )
        if not cancelled and self._is_cancel_requested(job_id):
            cancelled = True
        skipped = skipped_count + ((total - completed) if cancelled else 0)
        status = "cancelled" if cancelled else "completed"
        msg = f"完成 {succeeded} 张，失败 {failed} 张"
        if skipped_count:
            msg += f"，跳过 {skipped_count} 张"
        if cancelled:
            msg += f"，取消时剩余 {total - completed} 张"
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "UPDATE jobs SET status=%s, processed=%s, succeeded=%s, failed=%s, skipped=%s, "
                "message=%s, current_path=NULL, finished_at=now() WHERE id=%s",
                (status, completed, succeeded, failed, skipped, msg, job_id),
            )
        job_log(job_id, "info", f"任务结束：{msg}")
        if kind == "incremental":
            self._mark_incremental_run()


def recover_orphans() -> None:
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute(
                "UPDATE jobs SET status='failed', finished_at=now(), error='服务重启导致任务中断', "
                "message='服务重启导致任务中断' WHERE status='running'"
            )
    except Exception:
        logger.exception("recover orphans failed")
    faces.recover_orphans()


def has_active_jobs() -> bool:
    try:
        with db.conn() as c:
            cur = c.cursor()
            cur.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1")
            return cur.fetchone() is not None
    except Exception:
        return False


class Scheduler:
    def __init__(self, manager: JobManager) -> None:
        self.manager = manager
        self._thread: threading.Thread | None = None
        self._stop = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop = False
        self._thread = threading.Thread(target=self._loop, name="inkpick-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def _loop(self) -> None:
        while not self._stop:
            try:
                self.tick()
            except Exception:
                logger.exception("scheduler tick failed")
            time.sleep(max(1.0, config.SCHEDULER_TICK_SECONDS))

    def tick(self) -> None:
        settings = db.get_settings()
        sched = settings["schedule"]
        if not (sched.get("incremental_enabled") or sched.get("daily_full_enabled")):
            return
        if has_active_jobs():
            return
        now = datetime.now()
        now_utc = datetime.now(timezone.utc)
        if sched.get("incremental_enabled"):
            interval = float(sched.get("incremental_interval_minutes") or 60)
            last = None
            raw = sched.get("last_incremental_at")
            if raw:
                try:
                    last = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                except Exception:
                    last = None
            if last is None or (now_utc - last).total_seconds() >= interval * 60:
                job_id = self.manager.enqueue("incremental", [], {})
                db.update_setting_patch("schedule", {"last_incremental_at": now_utc.isoformat()})
                logger.info("scheduler queued incremental job %s", job_id)
                return
        if sched.get("daily_full_enabled"):
            t = str(sched.get("daily_full_time") or "03:00")
            try:
                hh, mm = [int(x) for x in t.split(":")[:2]]
            except Exception:
                hh, mm = 3, 0
            today = now.date().isoformat()
            if sched.get("last_daily_full_date") != today and (now.hour, now.minute) >= (hh, mm):
                job_id = self.manager.enqueue("full", [], {})
                db.update_setting_patch("schedule", {"last_daily_full_date": today})
                logger.info("scheduler queued daily full job %s", job_id)
