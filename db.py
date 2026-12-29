from __future__ import annotations

import contextlib
import re
import threading
import time
from typing import Any, Optional

import psycopg2
from psycopg2.extras import Json, RealDictCursor

import config
from defaults import DEFAULT_SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS channels (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT,
    base_url TEXT NOT NULL,
    api_key TEXT,
    model_name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    timeout_sec INTEGER NOT NULL DEFAULT 600,
    temperature_main DOUBLE PRECISION NOT NULL DEFAULT 0.2,
    temperature_side DOUBLE PRECISION NOT NULL DEFAULT 0.7,
    extra_headers JSONB,
    extra_body JSONB,
    availability JSONB NOT NULL DEFAULT '[]'::jsonb,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE channels ADD COLUMN IF NOT EXISTS extra_body JSONB;
ALTER TABLE channels ADD COLUMN IF NOT EXISTS availability JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS albums (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    recursive BOOLEAN NOT NULL DEFAULT TRUE,
    skip_screenshots BOOLEAN NOT NULL DEFAULT TRUE,
    extensions JSONB,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_scan_at TIMESTAMPTZ,
    last_scan_found INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS photos (
    id BIGSERIAL PRIMARY KEY,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    filename TEXT NOT NULL,
    file_size BIGINT NOT NULL DEFAULT 0,
    file_mtime DOUBLE PRECISION NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    caption TEXT,
    type TEXT,
    memory_score DOUBLE PRECISION,
    beauty_score DOUBLE PRECISION,
    reason TEXT,
    side_caption TEXT,
    width INTEGER,
    height INTEGER,
    orientation TEXT,
    exif_json JSONB,
    raw_json JSONB,
    exif_datetime TEXT,
    exif_date TEXT,
    exif_make TEXT,
    exif_model TEXT,
    exif_iso INTEGER,
    exif_exposure_time DOUBLE PRECISION,
    exif_f_number DOUBLE PRECISION,
    exif_focal_length DOUBLE PRECISION,
    exif_gps_lat DOUBLE PRECISION,
    exif_gps_lon DOUBLE PRECISION,
    exif_gps_alt DOUBLE PRECISION,
    exif_city TEXT,
    model_used TEXT,
    side_model_used TEXT,
    cost_seconds DOUBLE PRECISION,
    analyzed_at TIMESTAMPTZ,
    edited_at TIMESTAMPTZ,
    face_status TEXT NOT NULL DEFAULT 'pending',
    face_attempts INTEGER NOT NULL DEFAULT 0,
    face_error TEXT,
    face_count INTEGER NOT NULL DEFAULT 0,
    face_recognized_at TIMESTAMPTZ,
    content_hash TEXT,
    perceptual_hash TEXT,
    sharpness DOUBLE PRECISION,
    capture_ts DOUBLE PRECISION,
    duplicate_of BIGINT,
    burst_group TEXT,
    family_penalty INTEGER NOT NULL DEFAULT 0,
    review_status TEXT NOT NULL DEFAULT 'none',
    reviewed_at TIMESTAMPTZ,
    frame_selection_status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (album_id, path)
);
CREATE INDEX IF NOT EXISTS idx_photos_album ON photos(album_id);
CREATE INDEX IF NOT EXISTS idx_photos_status ON photos(status);
CREATE INDEX IF NOT EXISTS idx_photos_memory ON photos(memory_score DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_photos_beauty ON photos(beauty_score DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_photos_analyzed ON photos(analyzed_at DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_photos_exif_date ON photos(exif_date);

-- 旧库迁移：必须先补列，再为新列建索引；否则已有 photos 表时 CREATE INDEX 会失败。
ALTER TABLE photos ADD COLUMN IF NOT EXISTS face_status TEXT NOT NULL DEFAULT 'pending';
ALTER TABLE photos ADD COLUMN IF NOT EXISTS face_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS face_error TEXT;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS face_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS face_recognized_at TIMESTAMPTZ;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS frame_displayed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS frame_displayed_at TIMESTAMPTZ;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS content_hash TEXT;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS perceptual_hash TEXT;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS sharpness DOUBLE PRECISION;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS capture_ts DOUBLE PRECISION;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS duplicate_of BIGINT;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS burst_group TEXT;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS family_penalty INTEGER NOT NULL DEFAULT 0;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS review_status TEXT NOT NULL DEFAULT 'none';
ALTER TABLE photos ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ;
ALTER TABLE photos ADD COLUMN IF NOT EXISTS frame_selection_status TEXT NOT NULL DEFAULT 'pending';
CREATE INDEX IF NOT EXISTS idx_photos_face_status ON photos(face_status);
CREATE INDEX IF NOT EXISTS idx_photos_review_status ON photos(review_status, id);
CREATE INDEX IF NOT EXISTS idx_photos_frame_selection ON photos(frame_selection_status, id);
CREATE INDEX IF NOT EXISTS idx_photos_frame_displayed ON photos(frame_displayed);
CREATE INDEX IF NOT EXISTS idx_photos_content_hash ON photos(content_hash);
CREATE INDEX IF NOT EXISTS idx_photos_duplicate_of ON photos(duplicate_of);
CREATE INDEX IF NOT EXISTS idx_photos_burst_group ON photos(burst_group);

CREATE TABLE IF NOT EXISTS persons (
    id BIGSERIAL PRIMARY KEY,
    name TEXT,
    tags JSONB NOT NULL DEFAULT '[]'::jsonb,
    note TEXT,
    cover_face_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS faces (
    id BIGSERIAL PRIMARY KEY,
    photo_id BIGINT NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    person_id BIGINT REFERENCES persons(id) ON DELETE SET NULL,
    bbox JSONB,
    det_score DOUBLE PRECISION,
    quality DOUBLE PRECISION,
    embedding JSONB NOT NULL,
    thumb_name TEXT,
    source_width INTEGER,
    source_height INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS idx_faces_person ON faces(person_id);

CREATE TABLE IF NOT EXISTS person_relations (
    id BIGSERIAL PRIMARY KEY,
    person_id BIGINT NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    related_person_id BIGINT NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    relation TEXT NOT NULL,
    note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (person_id, related_person_id, relation),
    CHECK (person_id <> related_person_id)
);

CREATE TABLE IF NOT EXISTS jobs (
    id BIGSERIAL PRIMARY KEY,
    kind TEXT NOT NULL,
    album_ids JSONB,
    options JSONB,
    status TEXT NOT NULL DEFAULT 'queued',
    total INTEGER NOT NULL DEFAULT 0,
    processed INTEGER NOT NULL DEFAULT 0,
    succeeded INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    current_path TEXT,
    message TEXT,
    error TEXT,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

CREATE TABLE IF NOT EXISTS job_logs (
    id BIGSERIAL PRIMARY KEY,
    job_id BIGINT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
    level TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_job_logs_job ON job_logs(job_id, id);

CREATE TABLE IF NOT EXISTS frame_outputs (
    display_date DATE PRIMARY KEY,
    photo_id BIGINT REFERENCES photos(id) ON DELETE SET NULL,
    photo_path TEXT NOT NULL,
    selection_json JSONB,
    crop_json JSONB,
    ai_json JSONB,
    bin_path TEXT NOT NULL,
    preview_path TEXT,
    bin_size INTEGER NOT NULL DEFAULT 0,
    webdav_path TEXT,
    status TEXT NOT NULL DEFAULT 'done',
    error TEXT,
    uploaded_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_frame_outputs_status ON frame_outputs(status);

CREATE TABLE IF NOT EXISTS frame_state (
    key TEXT PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS photo_review_history (
    id BIGSERIAL PRIMARY KEY,
    action TEXT NOT NULL,
    trigger_photo_id BIGINT,
    trigger_filename TEXT,
    affected_count INTEGER NOT NULL DEFAULT 0,
    details JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    undone_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_photo_review_history_created ON photo_review_history(id DESC);

CREATE TABLE IF NOT EXISTS frame_selection_history (
    id BIGSERIAL PRIMARY KEY,
    action TEXT NOT NULL,
    trigger_photo_id BIGINT,
    trigger_filename TEXT,
    affected_count INTEGER NOT NULL DEFAULT 0,
    details JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    undone_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_frame_selection_history_created ON frame_selection_history(id DESC);
"""

_settings_lock = threading.RLock()
_SCHEMA_LOCK = threading.Lock()
_schema_ready = False


def reset_schema_cache() -> None:
    global _schema_ready
    with _SCHEMA_LOCK:
        _schema_ready = False


def connect():
    return psycopg2.connect(config.DATABASE_URL, connect_timeout=5)


@contextlib.contextmanager
def conn():
    c = connect()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def _cur(c, real_dict: bool = True):
    return c.cursor(cursor_factory=RealDictCursor) if real_dict else c.cursor()


def ensure_schema() -> None:
    global _schema_ready
    with _SCHEMA_LOCK:
        if _schema_ready:
            return
        with conn() as c:
            cur = c.cursor()
            cur.execute(SCHEMA)
            for key, value in DEFAULT_SETTINGS.items():
                cur.execute(
                    "INSERT INTO settings(key, value) VALUES (%s, %s) "
                    "ON CONFLICT (key) DO NOTHING",
                    (key, Json(value)),
                )
        _schema_ready = True


def ping() -> bool:
    with conn() as c:
        cur = c.cursor()
        cur.execute("SELECT 1")
    return True


def _merge_section(section: str, value: Any) -> Any:
    default = DEFAULT_SETTINGS.get(section)
    if isinstance(default, dict) and isinstance(value, dict):
        return {**default, **value}
    return value if value is not None else default


def get_settings() -> dict:
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute("SELECT key, value FROM settings")
        rows = {r["key"]: r["value"] for r in cur.fetchall()}
    result: dict = {}
    for key, default in DEFAULT_SETTINGS.items():
        result[key] = _merge_section(key, rows.get(key))
    for key, val in rows.items():
        if key not in result:
            result[key] = val
    return result


def save_setting_section(section: str, values: dict) -> dict:
    """Replace a full section (merged with defaults for safety)."""
    ensure_schema()
    merged = _merge_section(section, values)
    with _settings_lock:
        with conn() as c:
            cur = c.cursor()
            cur.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (section, Json(merged)),
            )
    return merged


def update_setting_patch(section: str, patch: dict) -> dict:
    ensure_schema()
    with _settings_lock:
        with conn() as c:
            cur = _cur(c)
            cur.execute("SELECT value FROM settings WHERE key = %s", (section,))
            row = cur.fetchone()
            current = _merge_section(section, row["value"] if row else None)
            if not isinstance(current, dict):
                current = {}
            current.update(patch)
            cur.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (section, Json(current)),
            )
    return current


def reset_setting_section(section: str) -> dict:
    ensure_schema()
    default = DEFAULT_SETTINGS.get(section)
    if default is None:
        raise KeyError(section)
    with _settings_lock:
        with conn() as c:
            cur = c.cursor()
            cur.execute(
                "INSERT INTO settings(key, value, updated_at) VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (section, Json(default)),
            )
    return default


def _hamming_hex(a: str, b: str) -> int:
    try:
        return (int(str(a), 16) ^ int(str(b), 16)).bit_count()
    except Exception:
        return 999


def recompute_photo_groups() -> None:
    """Recompute exact-duplicate links and burst groups across the library.

    Exact duplicates are grouped by SHA-256; one primary remains analysable and
    others get status='duplicate'.  Near-duplicates are grouped by capture time
    (within 3 seconds) plus dHash Hamming distance (<= 10 bits); exact duplicates
    are excluded from burst grouping.
    """
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute(
            "SELECT id, content_hash, status, duplicate_of, perceptual_hash, capture_ts "
            "FROM photos ORDER BY id"
        )
        rows = [dict(r) for r in cur.fetchall()]
        by_hash: dict[str, list[dict]] = {}
        for row in rows:
            h = row.get("content_hash")
            if h:
                by_hash.setdefault(str(h), []).append(row)
        updates: list[tuple] = []
        for group in by_hash.values():
            primaries = [r for r in group if r.get("status") != "duplicate"]
            primary = min(primaries or group, key=lambda r: int(r["id"]))
            for row in group:
                rid = int(row["id"])
                if rid == int(primary["id"]):
                    if row.get("status") == "duplicate" or row.get("duplicate_of") is not None:
                        updates.append((
                            "UPDATE photos SET status='pending', duplicate_of=NULL, attempts=0, error=NULL, "
                            "face_status='pending', face_attempts=0, face_error=NULL, face_count=0, "
                            "face_recognized_at=NULL, updated_at=now() WHERE id=%s",
                            (rid,),
                        ))
                else:
                    if row.get("status") != "duplicate" or int(row.get("duplicate_of") or 0) != int(primary["id"]):
                        updates.append((
                            "UPDATE photos SET status='duplicate', duplicate_of=%s, updated_at=now() WHERE id=%s",
                            (int(primary["id"]), rid),
                        ))
        for sql, params in updates:
            cur.execute(sql, params)
        # Refresh the in-memory statuses before burst grouping.
        cur.execute("SELECT id, status, duplicate_of, perceptual_hash, capture_ts FROM photos ORDER BY id")
        rows = [dict(r) for r in cur.fetchall()]

    rows.sort(key=lambda r: (r.get("capture_ts") is None, float(r.get("capture_ts") or 0), int(r["id"])))
    burst_updates: list[tuple] = []
    groups: list[dict] = []
    for row in rows:
        rid = int(row["id"])
        if row.get("status") == "duplicate" or row.get("duplicate_of") is not None:
            burst_updates.append((None, rid))
            continue
        phash = row.get("perceptual_hash")
        ts = row.get("capture_ts")
        if not phash or ts is None:
            burst_updates.append((None, rid))
            continue
        ts = float(ts)
        target = None
        for group in groups:
            if abs(ts - group["ts"]) <= 3.0 and _hamming_hex(str(phash), group["hash"]) <= 10:
                target = group
                break
        if target is None:
            target = {"ts": ts, "hash": str(phash), "anchor_id": rid, "ids": []}
            groups.append(target)
        target["ids"].append(rid)
    for group in groups:
        if len(group["ids"]) < 2:
            for rid in group["ids"]:
                burst_updates.append((None, rid))
            continue
        key = f"b:{group['anchor_id']}"
        for rid in group["ids"]:
            burst_updates.append((key, rid))
    # De-duplicate update targets and compare with current values.
    current = {int(r["id"]): r.get("burst_group") for r in rows}
    desired: dict[int, Optional[str]] = {}
    for key, rid in burst_updates:
        desired[rid] = key
    with conn() as c:
        cur = _cur(c)
        for rid, key in desired.items():
            if (current.get(rid) or None) != key:
                cur.execute("UPDATE photos SET burst_group=%s, updated_at=now() WHERE id=%s", (key, rid))


def list_frame_candidates() -> list[dict]:
    """Photos eligible for the picture-frame selector (analyzed, dated, not screenshots)."""
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute(
            """
            SELECT id, album_id, path, filename, memory_score, beauty_score,
                   caption, side_caption, type, exif_date, exif_city,
                   exif_gps_lat, exif_gps_lon, exif_datetime, width, height,
                   sharpness, burst_group, face_count,
                   frame_displayed, frame_displayed_at, frame_selection_status
            FROM photos
            WHERE status = 'analyzed' AND memory_score IS NOT NULL
              AND duplicate_of IS NULL
              AND exif_date IS NOT NULL AND exif_date <> ''
              AND frame_selection_status = 'approved'
              AND lower(path) NOT LIKE '%screenshot%'
              AND lower(filename) NOT LIKE '%screenshot%'
            ORDER BY memory_score DESC, id
            """
        )
        return [dict(r) for r in cur.fetchall()]


def list_frame_selection_candidates(threshold: float, after_id: int = 0, limit: int = 10) -> tuple[list[dict], int]:
    """High-scoring photos waiting for manual frame approval."""
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute(
            "SELECT COUNT(*) AS n FROM photos "
            "WHERE status='analyzed' AND memory_score IS NOT NULL AND memory_score > %s "
            "AND duplicate_of IS NULL AND exif_date IS NOT NULL AND exif_date <> '' "
            "AND frame_selection_status='pending' "
            "AND lower(path) NOT LIKE '%%screenshot%%' AND lower(filename) NOT LIKE '%%screenshot%%'",
            (float(threshold),),
        )
        total = int(cur.fetchone()["n"] or 0)
        cur.execute(
            "SELECT id, filename, album_id, width, height, memory_score, frame_selection_status, "
            "exif_date, beauty_score, frame_displayed, side_caption "
            "FROM photos WHERE status='analyzed' AND memory_score IS NOT NULL AND memory_score > %s "
            "AND duplicate_of IS NULL AND exif_date IS NOT NULL AND exif_date <> '' "
            "AND frame_selection_status='pending' "
            "AND lower(path) NOT LIKE '%%screenshot%%' AND lower(filename) NOT LIKE '%%screenshot%%' "
            "AND id > %s ORDER BY id ASC LIMIT %s",
            (float(threshold), int(after_id), int(limit)),
        )
        rows = [dict(r) for r in cur.fetchall()]
    return rows, total


def mark_frame_displayed(photo_id: int) -> None:
    ensure_schema()
    with conn() as c:
        cur = c.cursor()
        cur.execute(
            "UPDATE photos SET frame_displayed = TRUE, frame_displayed_at = now(), updated_at = now() WHERE id = %s",
            (int(photo_id),),
        )


def reconcile_frame_displayed() -> None:
    """Make frame_displayed exactly reflect photos used by any frame_output.

    Future date outputs reserve their photo immediately.  A photo replaced by a
    manual reselect becomes un-displayed only when no other date still uses it.
    """
    ensure_schema()
    with conn() as c:
        cur = c.cursor()
        cur.execute(
            "UPDATE photos p SET frame_displayed = TRUE, "
            "frame_displayed_at = COALESCE(p.frame_displayed_at, now()), updated_at = now() "
            "WHERE p.frame_displayed = FALSE "
            "AND EXISTS (SELECT 1 FROM frame_outputs fo WHERE fo.photo_id = p.id)"
        )
        cur.execute(
            "UPDATE photos p SET frame_displayed = FALSE, frame_displayed_at = NULL, updated_at = now() "
            "WHERE p.frame_displayed = TRUE "
            "AND NOT EXISTS (SELECT 1 FROM frame_outputs fo WHERE fo.photo_id = p.id)"
        )


def list_frame_outputs(start_date, end_date) -> list[dict]:
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute(
            "SELECT * FROM frame_outputs WHERE display_date >= %s AND display_date <= %s "
            "ORDER BY display_date",
            (start_date, end_date),
        )
        return [dict(r) for r in cur.fetchall()]


def get_frame_output(display_date) -> Optional[dict]:
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute("SELECT * FROM frame_outputs WHERE display_date = %s", (display_date,))
        row = cur.fetchone()
        return dict(row) if row else None


def upsert_frame_output(display_date, record: dict) -> dict:
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute(
            """
            INSERT INTO frame_outputs(
                display_date, photo_id, photo_path, selection_json, crop_json, ai_json,
                bin_path, preview_path, bin_size, webdav_path, status, error,
                uploaded_at, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now())
            ON CONFLICT (display_date) DO UPDATE SET
                photo_id = EXCLUDED.photo_id,
                photo_path = EXCLUDED.photo_path,
                selection_json = EXCLUDED.selection_json,
                crop_json = EXCLUDED.crop_json,
                ai_json = EXCLUDED.ai_json,
                bin_path = EXCLUDED.bin_path,
                preview_path = EXCLUDED.preview_path,
                bin_size = EXCLUDED.bin_size,
                webdav_path = EXCLUDED.webdav_path,
                status = EXCLUDED.status,
                error = EXCLUDED.error,
                uploaded_at = EXCLUDED.uploaded_at,
                updated_at = now()
            RETURNING *
            """,
            (
                display_date,
                record.get("photo_id"),
                record.get("photo_path") or "",
                Json(record.get("selection_json")) if record.get("selection_json") is not None else None,
                Json(record.get("crop_json")) if record.get("crop_json") is not None else None,
                Json(record.get("ai_json")) if record.get("ai_json") is not None else None,
                record.get("bin_path") or "",
                record.get("preview_path"),
                int(record.get("bin_size") or 0),
                record.get("webdav_path"),
                record.get("status") or "done",
                record.get("error"),
                record.get("uploaded_at"),
            ),
        )
        return dict(cur.fetchone())


def get_frame_state(key: str, default: Any = None) -> Any:
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        cur.execute("SELECT value FROM frame_state WHERE key = %s", (key,))
        row = cur.fetchone()
    return row["value"] if row else default


def set_frame_state(key: str, value: Any) -> None:
    ensure_schema()
    with conn() as c:
        cur = c.cursor()
        cur.execute(
            "INSERT INTO frame_state(key, value, updated_at) VALUES (%s, %s, now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            (key, Json(value)),
        )


def mask_key(key: Optional[str]) -> str:
    if not key:
        return ""
    s = str(key)
    if len(s) <= 6:
        return "•" * len(s)
    return s[:3] + "…" + s[-4:]


def channel_public(row: dict) -> dict:
    out = dict(row)
    key = out.pop("api_key", None)
    out["api_key_set"] = bool(key)
    out["api_key_hint"] = mask_key(key)
    return out


def list_channels(only_enabled: bool = False) -> list[dict]:
    ensure_schema()
    with conn() as c:
        cur = _cur(c)
        sql = "SELECT * FROM channels"
        if only_enabled:
            sql += " WHERE enabled = TRUE"
        sql += " ORDER BY priority ASC, id ASC"
        cur.execute(sql)
        return [dict(r) for r in cur.fetchall()]


def _mask_url(url: str) -> str:
    try:
        return re.sub(r"://([^:/@]+):([^@]+)@", r"://\1:***@", url)
    except Exception:
        return "***"


def db_status() -> dict:
    started = time.perf_counter()
    info: dict = {"ok": False, "url": _mask_url(config.DATABASE_URL)}
    try:
        with conn() as c:
            cur = _cur(c)
            cur.execute("SELECT current_database() AS db, current_setting('server_version') AS ver")
            row = cur.fetchone()
            cur.execute("SELECT pg_database_size(current_database()) AS size")
            size = cur.fetchone()["size"]
            counts: dict = {}
            for table in ("albums", "channels", "photos", "persons", "faces", "jobs", "settings", "job_logs", "photo_review_history", "frame_selection_history"):
                cur.execute(f"SELECT COUNT(*) AS n FROM {table}")
                counts[table] = cur.fetchone()["n"]
            for st in ("analyzed", "pending", "failed"):
                cur.execute("SELECT COUNT(*) AS n FROM photos WHERE status = %s", (st,))
                counts[f"photos_{st}"] = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) AS n FROM channels WHERE enabled = TRUE")
            counts["channels_enabled"] = cur.fetchone()["n"]
            cur.execute(
                "SELECT relname, pg_total_relation_size(relid) AS size_bytes "
                "FROM pg_stat_user_tables ORDER BY relname"
            )
            tables = [dict(r) for r in cur.fetchall()]
        info.update(
            ok=True,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            database=row["db"],
            server_version=row["ver"],
            size_bytes=size,
            counts=counts,
            tables=tables,
        )
    except Exception as exc:
        info.update(ok=False, latency_ms=round((time.perf_counter() - started) * 1000, 2), error=str(exc))
    return info
