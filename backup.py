from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from webdav import WebDAVClient, WebDAVError

import config
import db

logger = logging.getLogger("inkpick.backup")

DUMP_NAME = "inkpick-database.dump"
META_NAME = "inkpick-database.json"
BACKUP_FORMAT = "inkpick-database-backup"
BACKUP_FORMAT_VERSION = 1
RETRY_AFTER_FAILURE_SECONDS = 3600


class BackupError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_time(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except Exception:
        return None


def _frame_settings(settings: dict) -> dict:
    return settings.get("photo_frame") or {}


def _backup_directory(settings: dict) -> str:
    backup = settings.get("backup") or {}
    configured = str(backup.get("webdav_directory") or "").strip()
    if configured:
        return WebDAVClient._normalize_directory(configured)
    frame_dir = WebDAVClient._normalize_directory(str(_frame_settings(settings).get("webdav_directory") or ""))
    return (frame_dir + "/backup").strip("/")


def _webdav_configured(settings: dict) -> bool:
    frame = _frame_settings(settings)
    return bool(
        str(frame.get("webdav_url") or "").strip()
        and str(frame.get("webdav_username") or "").strip()
        and str(frame.get("webdav_password") or "")
    )


def _webdav_client(settings: dict) -> WebDAVClient:
    if not _webdav_configured(settings):
        raise BackupError("请先在“电子相框”配置坚果云 WebDAV 账号和应用密码")
    frame = _frame_settings(settings)
    return WebDAVClient(
        frame.get("webdav_url") or "",
        frame.get("webdav_username") or "",
        frame.get("webdav_password") or "",
        _backup_directory(settings),
    )


def _pg_env() -> dict:
    url = urllib.parse.urlparse(config.DATABASE_URL)
    if url.scheme not in ("postgres", "postgresql") or not url.hostname:
        raise BackupError("DATABASE_URL 格式不正确，无法备份/恢复")
    username = urllib.parse.unquote(url.username or "")
    password = urllib.parse.unquote(url.password or "")
    database = urllib.parse.unquote(url.path.lstrip("/") or "")
    if not username or not database:
        raise BackupError("DATABASE_URL 缺少用户名或数据库名")
    env = os.environ.copy()
    env.update({
        "PGHOST": url.hostname,
        "PGPORT": str(url.port or 5432),
        "PGUSER": username,
        "PGPASSWORD": password,
        "PGDATABASE": database,
    })
    query = urllib.parse.parse_qs(url.query)
    if query.get("sslmode"):
        env["PGSSLMODE"] = str(query["sslmode"][0])
    return env


def _binary(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise BackupError(f"缺少 PostgreSQL 客户端工具 {name}，无法执行数据库备份/恢复")
    return path


def _run_command(args: list[str], env: Optional[dict] = None, timeout: float = 1800) -> str:
    try:
        proc = subprocess.run(
            args,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise BackupError(f"命令执行超时：{args[0]}") from exc
    except OSError as exc:
        raise BackupError(f"无法执行命令：{args[0]}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().replace("\n", " ")[:1200]
        raise BackupError(f"{args[0]} 失败（退出码 {proc.returncode}）：{detail}")
    return (proc.stdout or "").strip()


def _local_info() -> dict:
    status = db.db_status()
    if not status.get("ok"):
        raise BackupError(f"当前数据库不可用：{status.get('error') or '未知错误'}")
    return status


def _metadata(settings: dict, dump_path: Path, pg_dump_version: str) -> dict:
    status = _local_info()
    dump_bytes = dump_path.read_bytes()
    tables = status.get("tables") or []
    return {
        "format": BACKUP_FORMAT,
        "version": BACKUP_FORMAT_VERSION,
        "created_at": _now(),
        "app_version": config.APP_VERSION,
        "pg_version": status.get("server_version"),
        "database": status.get("database"),
        "database_size": status.get("size_bytes"),
        "counts": status.get("counts") or {},
        "tables": tables,
        "pg_dump_version": pg_dump_version,
        "dump_name": DUMP_NAME,
        "dump_size": len(dump_bytes),
        "dump_sha256": hashlib.sha256(dump_bytes).hexdigest(),
    }


def _current_cloud_backup(settings: dict) -> Optional[dict]:
    client = _webdav_client(settings)
    try:
        files = client.list_files()
    except WebDAVError as exc:
        raise BackupError(f"读取云端备份目录失败：{exc}") from exc
    if META_NAME not in files:
        return None
    try:
        raw = client.get_file(META_NAME)
        meta = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise BackupError(f"云端备份元数据无法解析：{exc}") from exc
    if not isinstance(meta, dict):
        raise BackupError("云端备份元数据格式不正确")
    meta = dict(meta)
    dump_info = files.get(DUMP_NAME) or {}
    meta["meta_name"] = META_NAME
    meta["dump_name"] = DUMP_NAME
    meta["dump_present"] = bool(dump_info) and not dump_info.get("is_dir")
    meta["remote_dump_size"] = int(dump_info.get("size") or 0)
    return meta


def cloud_backups() -> list[dict]:
    settings = db.get_settings()
    if not _webdav_configured(settings):
        raise BackupError("请先在“电子相框”配置坚果云 WebDAV 账号和应用密码")
    item = _current_cloud_backup(settings)
    return [item] if item else []


def describe(settings: Optional[dict] = None) -> dict:
    settings = settings or db.get_settings()
    backup = settings.get("backup") or {}
    local = db.db_status()
    configured = _webdav_configured(settings)
    cloud_error = ""
    items: list[dict] = []
    if configured:
        try:
            items = cloud_backups()
        except Exception as exc:
            cloud_error = str(exc)
    return {
        "configured": configured,
        "directory": _backup_directory(settings),
        "webdav_url": str((settings.get("photo_frame") or {}).get("webdav_url") or ""),
        "backup": backup,
        "local": {
            "pg_version": local.get("server_version") if local.get("ok") else None,
            "database": local.get("database") if local.get("ok") else None,
            "size_bytes": local.get("size_bytes") if local.get("ok") else None,
            "app_version": config.APP_VERSION,
            "ok": bool(local.get("ok")),
            "error": local.get("error") if not local.get("ok") else "",
            "counts": local.get("counts") or {},
            "tables": local.get("tables") or [],
        },
        "cloud": {"items": items, "error": cloud_error},
        "in_progress": manager.status().get("in_progress"),
        "restoring": manager.status().get("restoring"),
    }


class BackupManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._busy = False
        self._restoring = False
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="inkpick-backup", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        with self._lock:
            return {"in_progress": self._busy, "restoring": self._restoring}

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._run_if_due()
            except Exception:
                logger.exception("backup scheduler tick failed")
            self._stop.wait(60.0)

    def _run_if_due(self) -> None:
        settings = db.get_settings()
        backup = settings.get("backup") or {}
        if not bool(backup.get("enabled")):
            return
        if not _webdav_configured(settings):
            return
        now = datetime.now(timezone.utc)
        interval_days = max(1, int(backup.get("interval_days") or 10))
        last_success = _parse_time(backup.get("last_backup_at"))
        last_attempt = _parse_time(backup.get("last_backup_attempt_at"))
        if last_success and now - last_success < timedelta(days=interval_days):
            return
        if (
            backup.get("last_backup_status") == "failed"
            and last_attempt
            and (now - last_attempt).total_seconds() < RETRY_AFTER_FAILURE_SECONDS
        ):
            return
        self.trigger_backup()

    def trigger_backup(self) -> bool:
        with self._lock:
            if self._busy or self._restoring:
                return False
            self._busy = True
        thread = threading.Thread(target=self._do_backup, name="inkpick-backup-run", daemon=True)
        thread.start()
        return True

    def _do_backup(self) -> None:
        try:
            self._run_backup()
        except Exception:
            logger.exception("database backup failed")
        finally:
            with self._lock:
                self._busy = False

    def _run_backup(self) -> dict:
        settings = db.get_settings()
        client = _webdav_client(settings)
        tmpdir = Path(tempfile.mkdtemp(prefix="inkpick-backup-"))
        dump_path = tmpdir / DUMP_NAME
        try:
            pg_dump = _binary("pg_dump")
            version = _run_command([pg_dump, "--version"], timeout=30)
            _run_command(
                [
                    pg_dump,
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    "--no-password",
                    "--file",
                    str(dump_path),
                ],
                env=_pg_env(),
                timeout=1800,
            )
            # Validate the custom-format archive before overwriting the cloud copy.
            _run_command([_binary("pg_restore"), "--list", str(dump_path)], timeout=180)
            meta = _metadata(settings, dump_path, version)
            dump_bytes = dump_path.read_bytes()
            meta_bytes = json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8")
            client.put_file(DUMP_NAME, dump_bytes)
            client.put_file(META_NAME, meta_bytes)
            self._record(
                status="success",
                last_at=_now(),
                attempt_at=_now(),
                size=len(dump_bytes),
                error="",
            )
            logger.info("database backup uploaded: %s (%s bytes)", DUMP_NAME, len(dump_bytes))
            return meta
        except Exception as exc:
            self._record(status="failed", attempt_at=_now(), error=str(exc)[:1200])
            raise
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def _record(self, *, status: str, attempt_at: Optional[str] = None,
                last_at: Optional[str] = None, size: Optional[int] = None,
                error: str = "") -> None:
        patch: dict[str, Any] = {
            "last_backup_status": status,
            "last_backup_error": error,
        }
        if attempt_at is not None:
            patch["last_backup_attempt_at"] = attempt_at
        if last_at is not None:
            patch["last_backup_at"] = last_at
        if size is not None:
            patch["last_backup_size"] = int(size)
        db.update_setting_patch("backup", patch)

    def restore(self, meta_name: str, dump_name: str) -> dict:
        with self._lock:
            if self._busy or self._restoring:
                raise BackupError("备份或恢复正在运行，请稍候")
            self._restoring = True
        try:
            try:
                import jobs
                if jobs.has_active_jobs():
                    raise BackupError("当前有分析任务运行，请等待完成或取消后再恢复")
            except BackupError:
                raise
            except Exception:
                pass
            settings = db.get_settings()
            client = _webdav_client(settings)
            if meta_name != META_NAME or dump_name != DUMP_NAME:
                raise BackupError("只能恢复当前云端固定的 InkPick 数据库备份")
            try:
                meta_raw = client.get_file(META_NAME)
                meta = json.loads(meta_raw.decode("utf-8"))
            except Exception as exc:
                raise BackupError(f"无法读取云端备份元数据：{exc}") from exc
            if not isinstance(meta, dict) or meta.get("format") != BACKUP_FORMAT:
                raise BackupError("云端备份元数据格式不匹配")
            tmpdir = Path(tempfile.mkdtemp(prefix="inkpick-restore-"))
            dump_path = tmpdir / DUMP_NAME
            try:
                try:
                    dump_bytes = client.get_file(DUMP_NAME)
                except WebDAVError as exc:
                    raise BackupError(f"下载云端数据库备份失败：{exc}") from exc
                expected = str(meta.get("dump_sha256") or "")
                actual = hashlib.sha256(dump_bytes).hexdigest()
                if not expected or actual != expected:
                    raise BackupError("云端数据库备份校验失败（SHA-256 不一致）")
                dump_path.write_bytes(dump_bytes)
                _run_command([_binary("pg_restore"), "--list", str(dump_path)], timeout=180)
                _run_command(
                    [
                        _binary("pg_restore"),
                        "--clean",
                        "--if-exists",
                        "--no-owner",
                        "--no-privileges",
                        "--single-transaction",
                        "--exit-on-error",
                        "--dbname",
                        str((db.db_status().get("database") or "")),
                        str(dump_path),
                    ],
                    env=_pg_env(),
                    timeout=1800,
                )
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
            # Restore may come from an older 1.x schema.
            db.reset_schema_cache()
            try:
                db.ensure_schema()
            except Exception:
                logger.exception("schema update after restore failed")
            try:
                import faces
                faces.face_index.invalidate()
                faces.reconcile_family_review()
            except Exception:
                pass
            try:
                # The dump predates the successful upload metadata update, so
                # make the restored screen reflect the backup that was restored.
                db.update_setting_patch("backup", {
                    "last_backup_at": meta.get("created_at") or _now(),
                    "last_backup_attempt_at": meta.get("created_at") or _now(),
                    "last_backup_status": "success",
                    "last_backup_error": "",
                    "last_backup_size": int(meta.get("dump_size") or len(dump_bytes)),
                })
            except Exception:
                logger.exception("failed to refresh backup status after restore")
            return {"ok": True, "meta": meta, "local": db.db_status()}
        finally:
            with self._lock:
                self._restoring = False


manager = BackupManager()
