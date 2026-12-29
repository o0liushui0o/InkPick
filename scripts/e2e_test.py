#!/usr/bin/env python3
"""End-to-end verification for InkPick.

ONLY run this against a freshly deployed test stack: it creates test albums and
a mock channel, disables other enabled channels, edits/restores prompts, and
stops/starts the database container to test connectivity detection.

  docker run -d --name inkpick-mock-vlm --network inkpick-net \
      -v "$(pwd)/scripts:/scripts:ro" python:3.12-slim python /scripts/mock_vlm.py
  docker run -d --name inkpick-mock-webdav --network inkpick-net -p 127.0.0.1:18081:8080 \
      -v "$(pwd)/scripts:/scripts:ro" python:3.12-slim python /scripts/mock_webdav.py
  # /albums inside the app is read-only: generate fixtures through a one-off
  # container into the host ./albums directory
  docker run --rm --entrypoint python -v "$(pwd)/albums:/out" inkpick:latest \
      /app/scripts/make_test_images.py /out
  python scripts/e2e_test.py --base http://localhost:8765 \
      --mock http://inkpick-mock-vlm:18080/v1/chat/completions --albums-host ./albums \
      --webdav-host http://127.0.0.1:18081/dav/InkPick

The face-recognition checks require the deterministic mock engine:
  echo INKPICK_FACE_MOCK=1 >> .env    # 测试栈临时开启；正式部署请保持 0
  docker compose -f docker-compose.yml -f docker-compose.build.yml up -d
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = "http://localhost:8765"
MOCK = "http://inkpick-mock-vlm:18080/v1/chat/completions"
ALBUMS_HOST = "./albums"
DB_CONTAINER = "inkpick-db"
APP_CONTAINER = "inkpick"
DOCKER = "docker"
WEBDAV_HOST = "http://127.0.0.1:18081/dav/InkPick"

PASSED = 0


def ok(cond: bool, msg: str) -> None:
    global PASSED
    if not cond:
        raise AssertionError("FAIL: " + msg)
    PASSED += 1
    print("[PASS]", msg, flush=True)


def api(path: str, method: str = "GET", body=None, timeout: float = 120):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type", "")
            if "application/json" in ct:
                return resp.status, json.loads(raw)
            return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw)
        except Exception:
            payload = raw.decode("utf-8", "replace")
        return exc.code, payload


def wait_job(job_id: int, timeout: float = 300) -> tuple[dict, list]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        code, d = api(f"/api/jobs/{job_id}")
        if code == 200 and d["job"]["status"] in ("completed", "failed", "cancelled"):
            return d["job"], d.get("logs", [])
        time.sleep(1)
    raise TimeoutError(f"job {job_id} did not finish in {timeout}s")


def run_job(kind: str, album_ids=None, options=None, timeout: float = 300) -> tuple[dict, list]:
    code, d = api("/api/jobs", "POST", {"kind": kind, "album_ids": album_ids or [], "options": options or {}})
    ok(code == 201 and "job_id" in d, f"create job {kind}")
    job, logs = wait_job(int(d["job_id"]), timeout)
    return job, logs


def webdav_get(name: str, timeout: float = 30) -> tuple[int, bytes]:
    url = WEBDAV_HOST.rstrip("/") + "/" + urllib.parse.quote(name, safe="")
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def get_photos(params: str = "") -> dict:
    code, d = api("/api/photos?" + params)
    ok(code == 200, f"GET /api/photos?{params}")
    return d


def main() -> None:
    global BASE, MOCK, ALBUMS_HOST, DB_CONTAINER, APP_CONTAINER, DOCKER, WEBDAV_HOST
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--mock", default=MOCK)
    ap.add_argument("--albums-host", default=ALBUMS_HOST)
    ap.add_argument("--db-container", default=DB_CONTAINER)
    ap.add_argument("--app-container", default=APP_CONTAINER)
    ap.add_argument("--docker", default=DOCKER, help="docker 命令或 docker.cmd 路径")
    ap.add_argument("--webdav-host", default=WEBDAV_HOST, help="mock WebDAV 的宿主机 URL")
    args = ap.parse_args()
    BASE, MOCK, ALBUMS_HOST, DB_CONTAINER, APP_CONTAINER, DOCKER, WEBDAV_HOST = (
        args.base, args.mock, args.albums_host, args.db_container, args.app_container, args.docker, args.webdav_host
    )

    # 1. health / db
    code, d = api("/healthz")
    ok(code == 200 and d.get("status") == "ok" and d.get("db") == "connected", "healthz ok & db connected")
    code, d = api("/api/db/status")
    ok(code == 200 and d["db"]["ok"], "db status ok")
    ok(bool(d["db"].get("server_version")) and d["db"].get("counts") is not None, "db status has version/counts")

    # 2. prompts preserved from InkTime
    code, settings = api("/api/settings")
    code2, defaults = api("/api/defaults")
    ok(code == 200 and code2 == 200, "get settings/defaults")
    sp = settings["settings"]["prompts"]
    dp = defaults["settings"]["prompts"]
    ok(settings["settings"]["face"]["enabled"] is False, "face recognition default disabled")
    ok(
        settings["settings"]["face"].get("download_accelerator_url") == "https://hf-mirror.com",
        "default model download accelerator configured",
    )
    ok(sp == dp, "default prompts equal InkTime extracted prompts")
    ok("值得回忆度" in sp["scoring_system"] and "beauty_score" in sp["scoring_system"], "scoring prompt has original standards")
    ok("旁白" in sp["side_system"] or "电子相框" in sp["side_system"], "side caption prompt has original standards")

    # prompt edit round trip
    code, _ = api("/api/settings/prompts", "PUT", {**sp, "scoring_system": sp["scoring_system"] + "\n\nTEST_MARKER"})
    ok(code == 200, "update scoring prompt")
    _, s2 = api("/api/settings")
    ok("TEST_MARKER" in s2["settings"]["prompts"]["scoring_system"], "updated prompt persisted")
    code, _ = api("/api/settings/prompts", "PUT", sp)
    ok(code == 200, "restore prompts")
    _, s3 = api("/api/settings")
    ok(s3["settings"]["prompts"] == dp, "prompts restored to defaults")

    # 3. channels: ensure mock channel
    code, chs = api("/api/channels")
    ok(code == 200, "list channels")
    mock_ch = next((c for c in chs["channels"] if c["name"] == "Mock VLM"), None)
    if mock_ch:
        code, _ = api(f"/api/channels/{mock_ch['id']}", "PUT", {
            "name": "Mock VLM", "provider": "test", "base_url": MOCK, "model_name": "mock-vl",
            "enabled": True, "priority": 10,
        })
        ok(code == 200, "update mock channel")
        mock_id = mock_ch["id"]
    else:
        code, d = api("/api/channels", "POST", {
            "name": "Mock VLM", "provider": "test", "base_url": MOCK, "model_name": "mock-vl",
            "enabled": True, "priority": 10, "timeout_sec": 60,
        })
        ok(code == 201, "create mock channel")
        mock_id = d["channel"]["id"]
    # 确保没有其他启用的渠道干扰预期
    _, chs = api("/api/channels")
    for c in chs["channels"]:
        if c["id"] != mock_id and c["enabled"]:
            api(f"/api/channels/{c['id']}", "PUT", {"enabled": False})
    code, t = api(f"/api/channels/{mock_id}/test", "POST")
    ok(code == 200 and t.get("ok") is True, f"channel test ok: {t}")
    ok("正常" in (t.get("reply") or ""), "channel test reply contains 正常")

    # 4. albums (created by make_test_images.py on host)
    code, ad = api("/api/albums")
    ok(code == 200, "list albums")
    existing = {a["path"]: a for a in ad["albums"]}
    album_ids = {}
    for name in ("test_family", "test_trip"):
        path = f"/albums/{name}"
        if path in existing:
            album_ids[name] = existing[path]["id"]
        else:
            code, d = api("/api/albums", "POST", {"name": name, "path": path, "enabled": True})
            ok(code == 201, f"add album {name}")
            album_ids[name] = d["album"]["id"]
    ok(len(album_ids) == 2, "two test albums ready")

    # 5. first incremental analysis
    job, logs = run_job("incremental")
    ok(job["status"] == "completed", "first incremental completed")
    ok(job["failed"] == 0, "first incremental no failures")
    ok(job["succeeded"] == 5, f"first incremental succeeded 5 (got {job['succeeded']}, total {job['total']})")

    allp = get_photos("page_size=100")
    photos = [p for p in allp["items"] if p["album_id"] in album_ids.values()]
    by_name = {p["filename"]: p for p in photos}
    ok(len(photos) == 5, f"5 photos in db (got {len(photos)})")
    ok("screenshot_ignore.png" not in by_name, "screenshot skipped")
    for fn, city, mem, mdate in (
        ("family1.jpg", "深圳市", 80.0, "2024-05-20"),
        ("family2.jpg", "", 80.0, "2023-12-01"),
        ("family3.png", "", 80.0, None),
        ("trip1.jpg", "北京", 85.0, "2024-06-01"),
        ("trip2.jpg", "上海", 85.0, "2024-07-15"),
    ):
        p = by_name[fn]
        ok(abs(float(p["memory_score"]) - mem) < 0.01, f"{fn} memory_score {mem}")
        ok(p["side_caption"] == "测试一句话文案", f"{fn} side_caption ok")
        ok("测试照片" in (p["caption"] or ""), f"{fn} caption ok")
        ok(p["model_used"] == "Mock VLM", f"{fn} model_used Mock VLM")
        ok((p["exif_city"] or "") == city, f"{fn} city {city} (got {p.get('exif_city')})")
        if mdate:
            ok(p.get("exif_date") == mdate, f"{fn} exif_date {mdate}")

    # detail has exif/raw JSON
    fam1 = by_name["family1.jpg"]
    code, d = api(f"/api/photos/{fam1['id']}")
    ok(code == 200 and d["photo"]["exif_json"].get("gps_lat") is not None, "photo detail includes exif_json/gps")
    ok(d["photo"]["raw_json"].get("memory_score") == 80.0, "photo detail includes raw_json")

    # 6. gallery filters/sort/export
    fam_album = album_ids["test_family"]
    ok(get_photos(f"album_id={fam_album}")["total"] == 3, "filter by album = 3")
    ok(get_photos("has_gps=yes")["total"] == 3, "filter has_gps = 3")
    ok(get_photos("has_side=yes")["total"] >= 5, "filter has_side yes")
    ok(get_photos("min_memory=84&sort=memory_desc")["total"] == 2, "filter min_memory=84 = 2")
    first = get_photos("sort=memory_desc")["items"][0]
    ok(float(first["memory_score"]) >= 85.0, "sort memory_desc first is 85")
    ok(get_photos("search=" + urllib.parse.quote("北京"))["total"] >= 1, "search city 北京")
    code, raw = api("/api/photos/export?has_side=yes")
    ok(code == 200, "export csv status")
    text = raw.decode("utf-8-sig")
    ok("side_caption" in text.splitlines()[0] and "trip1.jpg" in text, "csv contains header and trip1")

    # 7. image + thumbnail
    req = urllib.request.Request(BASE + f"/api/photos/{fam1['id']}/image")
    with urllib.request.urlopen(req, timeout=30) as r:
        ok(r.status == 200 and r.headers.get("Content-Type", "").startswith("image/"), "photo image endpoint")
    req = urllib.request.Request(BASE + f"/api/photos/{fam1['id']}/thumbnail?w=320")
    with urllib.request.urlopen(req, timeout=30) as r:
        ok(r.status == 200 and r.headers.get("Content-Type", "").startswith("image/jpeg"), "thumbnail endpoint")

    # 8. manual edit persists & incremental no-op
    fam2 = by_name["family2.jpg"]
    code, d = api(f"/api/photos/{fam2['id']}", "PATCH", {"caption": "手工修改标题"})
    ok(code == 200 and d["photo"]["caption"] == "手工修改标题" and d["photo"]["edited_at"], "manual edit saved")
    job, _ = run_job("incremental")
    ok(job["status"] == "completed" and job["succeeded"] == 0, "incremental no-op when nothing changed")
    code, d = api(f"/api/photos/{fam2['id']}")
    ok(d["photo"]["caption"] == "手工修改标题", "manual edit preserved")

    # 9. new file → incremental analyzes it; delete → record cleaned
    family_dir = Path(ALBUMS_HOST) / "test_family"
    src = family_dir / "family2.jpg"
    dst = family_dir / "family4.jpg"
    # Same visual content but different bytes: it must not be treated as an
    # exact duplicate, so the incremental test still exercises a new analysis.
    shutil.copyfile(src, dst)
    dst.write_bytes(dst.read_bytes() + b"\n")
    job, logs = run_job("incremental")
    ok(job["status"] == "completed" and job["succeeded"] == 1, f"incremental new file succeeded 1 (got {job['succeeded']})")
    ok(get_photos(f"album_id={fam_album}&search=family4")["total"] == 1, "new file in gallery")
    dst.unlink()
    job, logs = run_job("incremental")
    ok(job["status"] == "completed", "incremental after delete completed")
    log_text = "\n".join(l["message"] for l in logs)
    ok("清理 1" in log_text or "清理 1 " in log_text, "scan cleaned deleted file record in job log")
    ok(get_photos(f"album_id={fam_album}&search=family4")["total"] == 0, "deleted file record removed")

    # 10. full analysis re-analyzes all 5
    job, _ = run_job("full")
    ok(job["status"] == "completed" and job["succeeded"] == 5 and job["processed"] == 5, f"full analysis all 5 (got {job['succeeded']}/{job['processed']})")
    code, d = api(f"/api/photos/{fam2['id']}")
    ok(d["photo"]["caption"].startswith("这是一张测试照片"), "full analysis overwrote manual caption")

    # 11. single re-analysis
    code, d = api(f"/api/photos/{fam1['id']}/analyze", "POST")
    ok(code == 200 and "job_id" in d, "single analyze enqueued")
    job, _ = wait_job(int(d["job_id"]))
    ok(job["status"] == "completed" and job["succeeded"] == 1, "single analyze succeeded")

    # 12. channel failover: delete mock first so the next call starts from priority 1 (bad channel)
    code, _ = api(f"/api/channels/{mock_id}", "DELETE")
    ok(code == 200, "delete mock channel before failover test")
    code, d = api("/api/channels", "POST", {
        "name": "Bad Channel", "provider": "test", "base_url": "http://inkpick-mock-vlm:18080/bad/v1/chat/completions",
        "model_name": "bad-model", "enabled": True, "priority": 1, "timeout_sec": 10,
    })
    ok(code == 201, "create bad channel")
    bad_id = d["channel"]["id"]
    code, d = api("/api/channels", "POST", {
        "name": "Mock VLM", "provider": "test", "base_url": MOCK, "model_name": "mock-vl",
        "enabled": True, "priority": 10, "timeout_sec": 60,
    })
    ok(code == 201, "recreate mock channel")
    mock_id = d["channel"]["id"]
    code, d = api(f"/api/photos/{fam1['id']}/analyze", "POST")
    job, logs = wait_job(int(d["job_id"]))
    ok(job["status"] == "completed" and job["succeeded"] == 1, "failover: single analyze succeeded via fallback")
    log_text = "\n".join(l["message"] for l in logs)
    ok("Bad Channel" in log_text and "冷却" in log_text, "failover log shows bad channel cooldown")
    _, d = api(f"/api/photos/{fam1['id']}")
    ok(d["photo"]["model_used"] == "Mock VLM", "failover used Mock VLM")
    api(f"/api/channels/{bad_id}", "DELETE")

    # 13. scheduler: incremental due on next tick
    code, _ = api("/api/settings/schedule", "PUT", {
        "incremental_enabled": True, "incremental_interval_minutes": 1,
        "daily_full_enabled": False, "daily_full_time": "03:00",
    })
    ok(code == 200, "enable incremental schedule")
    _, jobs_before = api("/api/jobs")
    max_id = max([j["id"] for j in jobs_before["jobs"]] or [0])
    sched_job = None
    deadline = time.time() + 140
    while time.time() < deadline:
        _, jd = api("/api/jobs")
        cand = [j for j in jd["jobs"] if j["id"] > max_id and j["kind"] == "incremental" and "scheduler" not in (j.get("message") or "")]
        if cand:
            sched_job = cand[0]
            break
        time.sleep(2)
    ok(sched_job is not None, "scheduler enqueued incremental job automatically")
    api("/api/settings/schedule", "PUT", {
        "incremental_enabled": False, "incremental_interval_minutes": 60,
        "daily_full_enabled": False, "daily_full_time": "03:00",
    })
    if sched_job:
        wait_job(int(sched_job["id"]), timeout=120)

    # 14. scheduler: daily full due
    code, _ = api("/api/settings/schedule", "PUT", {
        "incremental_enabled": False, "incremental_interval_minutes": 60,
        "daily_full_enabled": True, "daily_full_time": "00:00",
    })
    ok(code == 200, "enable daily full schedule")
    _, jobs_before = api("/api/jobs")
    max_id = max([j["id"] for j in jobs_before["jobs"]] or [0])
    daily_job = None
    deadline = time.time() + 60
    while time.time() < deadline:
        _, jd = api("/api/jobs")
        cand = [j for j in jd["jobs"] if j["id"] > max_id and j["kind"] == "full"]
        if cand:
            daily_job = cand[0]
            break
        time.sleep(2)
    ok(daily_job is not None, "scheduler enqueued daily full job")
    api("/api/settings/schedule", "PUT", {
        "incremental_enabled": False, "incremental_interval_minutes": 60,
        "daily_full_enabled": False, "daily_full_time": "03:00",
    })
    if daily_job:
        wait_job(int(daily_job["id"]), timeout=120)

    # 15. face recognition (requires INKPICK_FACE_MOCK=1)
    code, sysd = api("/api/system")
    ok(code == 200 and sysd.get("face_mock") is True, "face mock engine enabled for tests")
    _, sd0 = api("/api/settings")
    face_defaults = (sd0.get("settings") or {}).get("face") or {}
    ok(
        face_defaults.get("threads") == 2 and face_defaults.get("idle_unload_seconds") == 300,
        "face defaults: 2 threads, 300s idle unload",
    )
    _, ov0 = api("/api/overview")
    photo_count = int(ov0["counts"].get("photos") or 0)
    ok(photo_count == 5, f"5 photos before face tests (got {photo_count})")
    code, d = api("/api/settings/face", "PUT", {
        "enabled": True, "require_before_analysis": False, "resource_guard_enabled": False,
        # Keep the manual aggregation assertions deterministic; auto aggregation
        # is covered separately.
        "auto_cluster": False,
    })
    ok(code == 200 and d["settings"]["enabled"] is True, "enable face recognition")
    code, d = api("/api/settings/face", "PUT", {"threads": 4})
    ok(code == 200 and d["settings"]["threads"] == 4, "face inference threads are configurable")
    code, d = api("/api/settings/face", "PUT", {"threads": 17})
    ok(code == 400, "face inference thread limit rejected")
    code, d = api("/api/settings/face", "PUT", {"threads": 2})
    ok(code == 200 and d["settings"]["threads"] == 2, "face inference threads restored")
    code, d = api("/api/settings/face", "PUT", {"download_proxy": "127.0.0.1:7890"})
    ok(
        code == 200 and d["settings"].get("download_proxy") == "http://127.0.0.1:7890",
        "face model download proxy normalizes host:port",
    )
    code, d = api("/api/settings/face", "PUT", {"download_proxy": "ftp://127.0.0.1:7890"})
    ok(code == 400, "invalid face model download proxy rejected")
    code, d = api("/api/settings/face", "PUT", {"download_proxy": ""})
    ok(code == 200 and d["settings"].get("download_proxy") == "", "face model download proxy cleared")
    code, d = api("/api/settings/face", "PUT", {"download_accelerator_url": "hf-mirror.com/"})
    ok(
        code == 200 and d["settings"].get("download_accelerator_url") == "https://hf-mirror.com",
        "face model download accelerator normalizes host",
    )
    code, d = api("/api/settings/face", "PUT", {"download_accelerator_url": "ftp://127.0.0.1"})
    ok(code == 400, "invalid face model download accelerator rejected")
    code, d = api("/api/faces/model/status")
    ok(
        code == 200 and isinstance(d.get("download"), dict) and d.get("installed") is False,
        "face model download status endpoint works",
    )

    def wait_face_done(expected_done: int, timeout: float = 90) -> dict:
        deadline2 = time.time() + timeout
        last_state = None
        while time.time() < deadline2:
            code2, st = api("/api/faces/status")
            if code2 != 200:
                time.sleep(1)
                continue
            face2 = st["face"]
            c2 = face2.get("counts", {})
            last_state = (face2.get("state"), c2)
            if face2.get("state") == "error":
                raise AssertionError(f"face manager error: {face2.get('last_error')}")
            if (
                c2.get("face_done", 0) >= expected_done
                and c2.get("face_pending", 0) == 0
                and c2.get("face_processing", 0) == 0
            ):
                return face2
            time.sleep(1)
        raise AssertionError(f"face recognition did not finish: {last_state}")

    face = wait_face_done(photo_count)
    fp = face.get("progress") or {}
    ok(
        fp.get("total") == photo_count and fp.get("completed") == fp.get("succeeded", 0) + fp.get("failed", 0)
        and 0 <= float(fp.get("percent") or 0) <= 100,
        "face task exposes total/completed/progress",
    )
    ok(face["counts"].get("face_failed", 0) == 0, "face recognition has no failures")
    ok(face["counts"].get("faces") == 8, "5 test photos produce 8 faces")
    ok(face["counts"].get("unassigned_faces") == 8, "faces initially unassigned")
    _, d = api("/api/faces/cluster", "POST", {})
    ok(d.get("result", {}).get("created_persons") == 3, "auto cluster creates 3 persons")
    _, pd = api("/api/persons")
    persons = pd.get("persons") or []
    ok(len(persons) == 3, "3 persons listed")
    ok(all(not p.get("name") for p in persons), "clustered persons initially unnamed")
    if len(persons) < 3:
        raise AssertionError("need 3 persons for face tests")
    p1, p2, p3 = persons[0], persons[1], persons[2]
    code, d = api(f"/api/persons/{p1['id']}", "PATCH", {"name": "测试宝宝", "tags": ["宝宝", "女儿", "家人"]})
    ok(
        code == 200 and d["person"]["name"] == "测试宝宝" and d["person"]["tags"] == ["宝宝", "女儿", "家人"],
        "person name & tags saved",
    )
    code, d = api("/api/person-relations", "POST", {
        "person_id": p1["id"], "related_person_id": p2["id"], "relation": "家人",
    })
    ok(code == 201, "person relation added")
    _, det = api(f"/api/persons/{p1['id']}")
    ok(any(r.get("relation") == "家人" for r in det["person"].get("relations", [])), "person relation stored")
    p2_count = int(p2.get("face_count") or 0)
    p3_count = int(p3.get("face_count") or 0)
    code, d = api("/api/persons/merge", "POST", {"source_id": p3["id"], "target_id": p2["id"]})
    ok(code == 200, "merge persons")
    _, pd2 = api("/api/persons")
    persons2 = pd2.get("persons") or []
    ok(len(persons2) == 2, "merge reduces persons to 2")
    merged = next((p for p in persons2 if p["id"] == p2["id"]), {})
    ok(int(merged.get("face_count") or 0) == p2_count + p3_count, "merged person face count")
    _, det = api(f"/api/persons/{p1['id']}")
    faces_p1 = det["person"].get("faces") or []
    ok(bool(faces_p1), "named person has faces")
    if not faces_p1:
        raise AssertionError("no faces for person 1")
    test_photo_id = int(faces_p1[0]["photo_id"])
    fid = int(faces_p1[0]["id"])
    _, d = api("/api/faces/unassign", "POST", {"face_ids": [fid]})
    ok(d.get("affected") == 1, "unassign one face")
    _, d = api("/api/faces/rematch", "POST", {})
    ok(d.get("matched", 0) >= 1, "rematch re-assigns unassigned face")
    code, d = api(f"/api/albums/{album_ids['test_family']}/face", "POST", {})
    ok(code == 200 and d.get("queued") == 0, "album face action finds no unfinished faces")
    _, tp = api(f"/api/photos?album_id={album_ids['test_trip']}&page_size=10")
    trip_photo = next((p for p in tp["items"] if p.get("face_status") == "done"), None)
    ok(trip_photo is not None, "find a face-recognized trip photo for memory cap test")
    code, d = api(f"/api/photos/{trip_photo['id']}/analyze", "POST", {})
    ok(code == 200 and "job_id" in d, "enqueue reanalysis for memory cap test")
    cap_job, _ = wait_job(int(d["job_id"]), timeout=120)
    ok(cap_job.get("status") == "completed", "memory cap reanalysis completed")
    _, capped_photo = api(f"/api/photos/{trip_photo['id']}")
    ok(
        float(capped_photo["photo"].get("memory_score") or 0) <= 55.0,
        "faces without 家人/亲属 tags are capped at 55",
    )
    code, rv = api("/api/photo-reviews?limit=10")
    ok(
        code == 200 and rv.get("total") == 1
        and any(int(it["id"]) == int(trip_photo["id"]) for it in rv.get("items") or []),
        "penalized high-score photo enters review queue",
    )
    code, d = api(f"/api/photo-reviews/{trip_photo['id']}/action", "POST", {"action": "approve"})
    ok(code == 200 and d.get("review_total") == 0, "review approve removes photo from queue")
    _, approved = api(f"/api/photos/{trip_photo['id']}")
    ok(abs(float(approved["photo"].get("memory_score") or 0) - 75.0) < 0.01, "review approve restores 20 points")
    _, hist = api("/api/photo-reviews/history")
    ok(hist.get("items") and hist["items"][0]["action"] == "approve", "review history records approve")
    code, d = api(f"/api/photo-reviews/history/{hist['items'][0]['id']}/undo", "POST", {})
    ok(code == 200 and d.get("review_total") == 1, "review history undo restores pending")
    _, restored = api(f"/api/photos/{trip_photo['id']}")
    ok(abs(float(restored["photo"].get("memory_score") or 0) - 55.0) < 0.01, "undo restores deducted score")
    code, d = api(f"/api/photo-reviews/{trip_photo['id']}/action", "POST", {"action": "discard_above"})
    ok(code == 200 and d.get("review_total") == 0, "discard-above removes pending photos")
    _, hist = api("/api/photo-reviews/history")
    code, d = api(f"/api/photo-reviews/history/{hist['items'][0]['id']}/undo", "POST", {})
    ok(code == 200 and d.get("review_total") == 1, "discard-above history undo restores queue")
    code, d = api(f"/api/photo-reviews/{trip_photo['id']}/action", "POST", {"action": "discard"})
    ok(code == 200 and d.get("review_total") == 0, "review discard removes photo from queue")
    _, hist = api("/api/photo-reviews/history")
    code, d = api(f"/api/photo-reviews/history/{hist['items'][0]['id']}/undo", "POST", {})
    ok(code == 200 and d.get("review_total") == 1, "discard history undo restores queue")
    _, ov = api("/api/overview")
    ok(ov["counts"].get("persons") == 2 and ov["counts"].get("faces") == 8, "overview face counts")
    _, pg = api("/api/photos?face_status=done&page_size=50")
    ok(pg.get("total") == photo_count, "gallery face_status filter")

    # require-face waiting + resource guard + face context in scoring
    api("/api/settings/face", "PUT", {
        "enabled": True, "require_before_analysis": True,
        "resource_guard_enabled": True, "memory_threshold_percent": 1.0,
        "cpu_threshold_percent": 100.0, "min_free_memory_mb": 0, "guard_resume_seconds": 1,
    })
    code, d = api(f"/api/photos/{test_photo_id}/face", "POST", {})
    ok(code == 200 and d.get("reset") == 1, "reset photo for face re-recognition")
    paused = False
    deadline2 = time.time() + 20
    while time.time() < deadline2:
        _, st = api("/api/faces/status")
        if st["face"].get("state") == "paused":
            paused = True
            break
        time.sleep(1)
    ok(paused, "resource guard pauses face recognition")
    code, d = api(f"/api/photos/{test_photo_id}/analyze", "POST", {})
    ok(code == 200, "enqueue analysis while face paused")
    job_id = int(d["job_id"])
    waiting = False
    deadline2 = time.time() + 20
    while time.time() < deadline2:
        _, jd = api(f"/api/jobs/{job_id}")
        if jd["job"].get("status") == "running" and "等待人脸识别" in (jd["job"].get("message") or ""):
            waiting = True
            break
        if jd["job"].get("status") in ("completed", "failed", "cancelled"):
            break
        time.sleep(1)
    ok(waiting, "analysis waits for face recognition")
    api("/api/settings/face", "PUT", {"memory_threshold_percent": 99.0})
    job, _ = wait_job(job_id, timeout=120)
    ok(
        job.get("status") == "completed" and int(job.get("succeeded") or 0) >= 1,
        "analysis completes after face recognition",
    )
    _, ph = api(f"/api/photos/{test_photo_id}")
    ok(ph["photo"].get("face_status") == "done", "face status done before scoring")
    ok("已收到人脸上下文" in (ph["photo"].get("reason") or ""), "scoring received recognized face names/tags")
    ok("已收到人物关系" in (ph["photo"].get("reason") or ""), "scoring received person relationships")
    api("/api/settings/face", "PUT", {"idle_unload_seconds": 2})
    idle_released = False
    deadline2 = time.time() + 20
    while time.time() < deadline2:
        _, st = api("/api/faces/status")
        if st["face"].get("state") == "idle" and st["face"].get("engine_loaded") is False:
            idle_released = True
            break
        time.sleep(1)
    ok(idle_released, "idle face model released after timeout")
    time.sleep(3)
    _, st = api("/api/faces/status")
    ok(
        st["face"].get("state") == "idle" and st["face"].get("engine_loaded") is False,
        "idle face model stays released until new work",
    )
    api("/api/settings/face", "PUT", {"idle_unload_seconds": 300})
    # 恢复人脸设置，避免影响后续数据库断连测试
    api("/api/settings/face", "PUT", {
        "enabled": False, "require_before_analysis": False,
        "resource_guard_enabled": True, "memory_threshold_percent": 85.0,
        "cpu_threshold_percent": 80.0, "min_free_memory_mb": 256, "guard_resume_seconds": 30,
    })

    # 15b. manual model download: deterministic failure via unroutable local proxy-like URL
    code, d = api("/api/settings/face", "PUT", {
        "model_pack": "buffalo_sc", "download_accelerator_url": "http://127.0.0.1:1",
    })
    ok(code == 200, "select small pack + localhost accelerator for download test")
    code, d = api("/api/faces/model/download", "POST", {})
    ok(
        code == 200 and d.get("model_pack") == "buffalo_sc"
        and d["download"].get("state") in ("preparing", "downloading"),
        "manual face model download starts",
    )
    failed = False
    last_download = {}
    deadline = time.time() + 30
    while time.time() < deadline:
        code, d = api("/api/faces/model/status")
        last_download = d.get("download") or {}
        if last_download.get("state") in ("failed", "done"):
            failed = last_download.get("state") == "failed"
            break
        time.sleep(0.5)
    ok(failed, f"manual face model download reports failure: {last_download.get('state')}")
    ok(d.get("installed") is False, "failed manual download does not mark model installed")
    code, d = api("/api/settings/face", "PUT", {
        "model_pack": "buffalo_l", "download_accelerator_url": "https://hf-mirror.com",
    })
    ok(
        code == 200 and d["settings"].get("model_pack") == "buffalo_l",
        "restore model pack after manual download test",
    )

    # 15b2. model channel availability windows: validation, availability API,
    # automatic refusal, and explicit manual override.
    _, chs = api("/api/channels")
    avail_ch = next((c for c in chs.get("channels", []) if c.get("name") == "Mock VLM" and c.get("enabled")), None)
    ok(avail_ch is not None, "find enabled mock channel for availability test")
    avail_id = avail_ch["id"]
    code, d = api(f"/api/channels/{avail_id}", "PUT", {"availability": "1-5 25:00-09:00"})
    ok(code == 400, "invalid model availability window rejected")
    code, d = api(f"/api/channels/{avail_id}", "PUT", {
        "availability": "1-5 18:00-09:00\n6-7 00:00-24:00",
    })
    ok(
        code == 200 and len(d["channel"].get("availability") or []) == 2,
        "multiple model availability rules stored",
    )
    current_day = date.today().isoweekday()
    other_day = (current_day % 7) + 1
    code, d = api(f"/api/channels/{avail_id}", "PUT", {
        "availability": f"{other_day} 00:00-24:00",
    })
    ok(code == 200, "set a currently unavailable window for the mock channel")
    code, av = api("/api/ai/availability")
    ok(
        code == 200 and av.get("enabled_count") == 1 and av.get("available_count") == 0
        and av.get("available") is False,
        "availability API reports no currently usable channel",
    )
    code, d = api(f"/api/photos/{fam1['id']}/analyze", "POST", {})
    job, logs = wait_job(int(d["job_id"]))
    ok(job.get("status") == "failed" and "可用时段" in (job.get("error") or ""), "automatic analysis refuses outside window")
    code, d = api(f"/api/photos/{fam1['id']}/analyze", "POST", {"allow_outside_window": True})
    job, logs = wait_job(int(d["job_id"]))
    log_text = "\n".join(l["message"] for l in logs)
    ok(job.get("status") == "completed" and job.get("succeeded") == 1, "manual override runs outside window")
    ok("已确认在非可用时段" in log_text, "manual override is recorded in the job log")
    ok(all(logs[i]["id"] >= logs[i + 1]["id"] for i in range(len(logs) - 1)), "job logs are newest first")
    code, d = api(f"/api/channels/{avail_id}", "PUT", {"availability": ""})
    ok(code == 200 and not (d["channel"].get("availability") or []), "clear model availability rules")
    code, av = api("/api/ai/availability")
    ok(code == 200 and av.get("available") is True, "availability restored after clearing rules")

    # 15c. picture frame: WebDAV, daily fill, reselect and scheduler
    docker_cmd = f'"{DOCKER}"' if (os.name == "nt" or " " in DOCKER) else DOCKER
    today = date.today()
    today_s = today.isoformat()
    target_md = today.strftime("%m-%d")
    # Make family1 the only photo matching today's month-day, so the first run
    # must pick it for today's display date (ordinary month-day rule).
    psql_sql = (
        f"UPDATE photos SET exif_date='2024-{target_md}', memory_score=99 "
        "WHERE filename='family1.jpg';"
    )
    cp = subprocess.run(
        f'{docker_cmd} exec {DB_CONTAINER} psql -U inkpick -d inkpick -v ON_ERROR_STOP=1 -c "{psql_sql}"',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0, f"prepare frame selection fixture: {cp.stderr[:200]}")
    code, sel = api("/api/frame-selection?limit=50")
    ok(
        code == 200 and sel.get("total") == 3
        and all(it.get("frame_selection_status") == "pending" for it in (sel.get("items") or [])),
        "high-score photos initially wait in selection library",
    )
    cp = subprocess.run(
        f'{docker_cmd} exec {APP_CONTAINER} python -c "import db; print(len(db.list_frame_candidates()))"',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0 and cp.stdout.strip() == "0", "unconfirmed photos are not frame candidates")
    first_sel = (sel.get("items") or [])[0]
    last_sel = (sel.get("items") or [])[-1]
    code, d = api(f"/api/frame-selection/{first_sel['id']}/action", "POST", {"action": "confirm"})
    ok(code == 200 and d.get("selection_total") == 2, "selection library confirm action works")
    _, sel_hist = api("/api/frame-selection/history")
    ok(sel_hist.get("items") and sel_hist["items"][0]["action"] == "confirm", "selection history records confirm")
    code, d = api(f"/api/frame-selection/history/{sel_hist['items'][0]['id']}/undo", "POST", {})
    ok(code == 200 and d.get("selection_total") == 3, "selection history undo restores pending")
    code, d = api(f"/api/frame-selection/{first_sel['id']}/action", "POST", {"action": "remove"})
    ok(code == 200 and d.get("selection_total") == 2, "selection library remove action works")
    _, sel_hist = api("/api/frame-selection/history")
    ok(sel_hist.get("items") and sel_hist["items"][0]["action"] == "remove", "selection history records remove")
    code, d = api(f"/api/frame-selection/history/{sel_hist['items'][0]['id']}/undo", "POST", {})
    ok(code == 200 and d.get("selection_total") == 3, "selection remove undo restores pending")
    code, d = api(f"/api/frame-selection/{last_sel['id']}/action", "POST", {"action": "confirm_above"})
    ok(code == 200 and d.get("selection_total") == 0 and d.get("affected_count") == 3,
       "selection confirm-above approves all pending")
    cp = subprocess.run(
        f'{docker_cmd} exec {APP_CONTAINER} python -c "import db; print(len(db.list_frame_candidates()))"',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0 and cp.stdout.strip() == "3", "confirmed photos become frame candidates")
    code, d = api("/api/settings")
    pf0 = (d.get("settings") or {}).get("photo_frame") or {}
    ok(
        code == 200 and pf0.get("enabled") is False and pf0.get("memory_threshold") == 70.0
        and pf0.get("webdav_url") == "https://dav.jianguoyun.com/dav/",
        "photo frame defaults: disabled, threshold 70, Nutstore URL",
    )
    code, d = api("/api/settings/photo_frame", "PUT", {"webdav_url": "ftp://invalid"})
    ok(code == 400, "invalid photo frame WebDAV URL rejected")
    code, d = api("/api/settings/photo_frame", "PUT", {
        "enabled": False,
        "memory_threshold": 70,
        "candidate_count": 5,
        "days_ahead": 30,
        "webdav_url": "http://inkpick-mock-webdav:8080/dav/",
        "webdav_username": "e2e@example.com",
        "webdav_password": "nutstore-app-secret",
        "webdav_directory": "/InkPick",
        "viewing_distance_cm": 100,
        "dither_dbs": True,
    })
    pf = (d.get("settings") or {}) if code == 200 else {}
    ok(
        code == 200 and pf.get("webdav_password") == "" and pf.get("webdav_password_set") is True,
        "photo frame WebDAV configured and password masked",
    )
    code, ov = api("/api/overview")
    ov_pf = (ov.get("settings") or {}).get("photo_frame") or {} if code == 200 else {}
    ok(
        code == 200 and ov_pf.get("webdav_password") == "" and ov_pf.get("webdav_password_set") is True,
        "overview does not leak the WebDAV password",
    )
    code, d = api("/api/settings/photo_frame", "PUT", {"webdav_password": ""})
    ok(code == 200 and (d.get("settings") or {}).get("webdav_password_set") is True, "blank password keeps saved WebDAV secret")
    code, d = api("/api/settings/photo_frame", "PUT", {"webdav_password": "nutstore-app-secret"})
    ok(code == 200, "restore WebDAV secret after blank-password test")

    code, d = api("/api/inkframe/run", "POST", {})
    ok(code == 202, "frame future-30-days fill queued")
    frame_status = None
    deadline = time.time() + 300
    while time.time() < deadline:
        code, d = api("/api/inkframe/status", timeout=60)
        if code == 200:
            frame_status = d
            state = d.get("state") or {}
            if not state.get("running") and state.get("last_success_date") == today_s:
                break
            if not state.get("running") and state.get("last_error"):
                raise AssertionError(f"frame fill failed: {state.get('last_error')}")
        time.sleep(1)
    else:
        raise AssertionError("frame future-30-days fill did not finish in 300s")
    ok(frame_status is not None and len(frame_status.get("dates") or []) == 30, "frame status exposes 30 future dates")
    frame_progress = (frame_status.get("state") or {})
    ok(
        frame_progress.get("total") == 30 and frame_progress.get("completed") == 30,
        "frame task exposes total/completed progress",
    )
    dates = frame_status.get("dates") or []
    ok(
        all(row.get("local") for row in dates)
        and all(row.get("remote") and row["remote"].get("size_ok") for row in dates),
        "all 30 date files generated and uploaded with 192000 bytes",
    )
    today_row = dates[0]
    ok(
        today_row.get("local", {}).get("photo_filename") == "family1.jpg",
        "InkTime month-day selection uses the matching high-memory photo",
    )
    code, ph = api(f"/api/photos/{today_row.get('local', {}).get('photo_id')}")
    ok(
        code == 200 and ph.get("photo", {}).get("frame_displayed") is True,
        "automatically selected frame photo is marked displayed",
    )
    # Existing frame dates from older versions may have no flags.  A restart
    # must rebuild used-photo flags from frame_outputs.
    cp = subprocess.run(
        f'{docker_cmd} exec {DB_CONTAINER} psql -U inkpick -d inkpick -v ON_ERROR_STOP=1 '
        f'-c "UPDATE photos SET frame_displayed=FALSE, frame_displayed_at=NULL;"',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0, "clear frame displayed flags for backfill test")
    cp = subprocess.run(f"{docker_cmd} restart {APP_CONTAINER}", shell=True, capture_output=True, text=True)
    ok(cp.returncode == 0, "restart app for displayed-flag backfill")
    backfilled = False
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            code, d = api("/healthz", timeout=15)
            if code == 200 and d.get("db") == "connected":
                backfilled = True
                break
        except Exception:
            pass
        time.sleep(2)
    ok(backfilled, "app recovers after displayed-flag backfill restart")
    code, ph = api(f"/api/photos/{today_row.get('local', {}).get('photo_id')}")
    ok(
        code == 200 and ph.get("photo", {}).get("frame_displayed") is True,
        "startup backfills displayed flags from existing frame outputs",
    )
    code, png = api(f"/api/inkframe/preview/{today_s}.png")
    ok(code == 200 and isinstance(png, bytes) and png.startswith(b"\x89PNG\r\n\x1a\n"), "frame preview PNG is available")
    code, bin_data = api(f"/api/inkframe/bin/{today_s}.bin")
    ok(code == 200 and isinstance(bin_data, bytes) and len(bin_data) == 192000, "frame .bin is 192000 bytes")
    code, _ = webdav_get("今日留白.bin")
    ok(code == 404, "daily run does not create or require a blank screen file")
    code, _ = webdav_get("2000-01-01.bin")
    ok(code == 404, "daily cleanup deleted expired date file")
    code, remote_bin = webdav_get(f"{today_s}.bin")
    ok(code == 200 and len(remote_bin) == 192000, "remote today .bin exists with full size")
    nibbles = set()
    for b in remote_bin[:20000]:
        nibbles.add(b >> 4)
        nibbles.add(b & 0x0F)
    ok(nibbles <= {0, 1, 2, 3, 5, 6}, "4bpp .bin uses only E6 palette nibbles")
    before_pick = dict(today_row.get("local") or {})
    # Reset exactly one non-current photo to un-displayed.  Manual reselect
    # consumes it and books the replacement (it becomes displayed).
    all_photos = get_photos("page_size=100").get("items") or []
    reset_photo = next(
        (p for p in all_photos
         if p.get("id") != before_pick.get("photo_id") and p.get("frame_displayed") is True),
        None,
    )
    ok(reset_photo is not None, "find a displayed photo other than today's pick")
    reset_id = int(reset_photo["id"])
    psql_sql = (
        f"UPDATE photos SET frame_displayed=FALSE, frame_displayed_at=NULL WHERE id={reset_id};"
    )
    cp = subprocess.run(
        f'{docker_cmd} exec {DB_CONTAINER} psql -U inkpick -d inkpick -v ON_ERROR_STOP=1 -c "{psql_sql}"',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0, "reset one photo to un-displayed for reselect test")
    code, d = api("/api/inkframe/reselect", "POST", {"date": today_s})
    ok(code == 202, "frame reselect for one date queued")
    changed = False
    last_st = None
    deadline = time.time() + 120
    while time.time() < deadline:
        code, last_st = api("/api/inkframe/status", timeout=60)
        row = (last_st.get("dates") or [None])[0] if code == 200 else None
        if row and row.get("local") and row["local"].get("updated_at") != before_pick.get("updated_at"):
            changed = True
            break
        if code == 200 and not (last_st.get("state") or {}).get("running") and (last_st.get("state") or {}).get("last_error"):
            raise AssertionError(f"frame reselect failed: {last_st['state'].get('last_error')}")
        time.sleep(1)
    ok(changed, "reselect generates a fresh local result for that date")
    new_pick = (last_st.get("dates") or [{}])[0].get("local") or {}
    ok(new_pick.get("photo_id") != before_pick.get("photo_id"), "reselect replaces the old photo with a different one")
    ok(new_pick.get("photo_id") == reset_id, "manual reselect prefers the un-displayed photo")
    code, ph2 = api(f"/api/photos/{reset_id}")
    ok(
        code == 200 and ph2.get("photo", {}).get("frame_displayed") is True,
        "manual reselect marks the replacement photo displayed",
    )
    old_still_used = sum(
        1 for row in (last_st.get("dates") or [])
        if (row.get("local") or {}).get("photo_id") == before_pick.get("photo_id")
        and row.get("date") != today_s
    )
    code, old_ph = api(f"/api/photos/{before_pick.get('photo_id')}")
    ok(
        code == 200 and old_ph.get("photo", {}).get("frame_displayed") is (old_still_used > 0),
        "replaced photo is released unless another frame date still uses it",
    )
    code, remote_bin2 = webdav_get(f"{today_s}.bin")
    ok(code == 200 and len(remote_bin2) == 192000 and remote_bin2 != remote_bin, "reselect overwrites the Nutstore date file")

    # Scheduler: enabling the feature after clearing the day marker should
    # enqueue a daily fill automatically (the real deployment fires at 00:00).
    code, d = api("/api/settings/photo_frame", "PUT", {"enabled": True})
    ok(code == 200 and (d.get("settings") or {}).get("enabled") is True, "enable photo frame auto schedule")
    cp = subprocess.run(
        f'{docker_cmd} exec {DB_CONTAINER} psql -U inkpick -d inkpick -v ON_ERROR_STOP=1 '
        f'-c "DELETE FROM frame_state WHERE key IN (\'last_success_date\',\'last_attempt_at\');"',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0, "reset frame scheduler marker for auto-run test")
    auto_ok = False
    deadline = time.time() + 40
    while time.time() < deadline:
        code, st = api("/api/inkframe/status", timeout=60)
        state = (st.get("state") or {}) if code == 200 else {}
        if state.get("last_success_date") == today_s:
            auto_ok = True
            break
        time.sleep(1)
    ok(auto_ok, "photo frame scheduler auto-runs the daily check after enabling")
    api("/api/settings/photo_frame", "PUT", {"enabled": False})

    # 15d. duplicate + burst dedupe fixtures
    host_albums = Path(ALBUMS_HOST).resolve().as_posix()
    cp = subprocess.run(
        f'{docker_cmd} run --rm --entrypoint python -v "{host_albums}:/out" '
        f'ghcr.io/o0liushui0o/inkpick:latest /app/scripts/make_dedupe_images.py /out',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0, f"generate dedupe fixtures: {cp.stderr[:200]}")
    code, ad2 = api("/api/albums")
    dedupe_album = next((a for a in ad2.get("albums", []) if a["path"] == "/albums/test_dedupe"), None)
    if dedupe_album is None:
        code, d = api("/api/albums", "POST", {"name": "test_dedupe", "path": "/albums/test_dedupe", "enabled": True})
        ok(code == 201, "add dedupe test album")
        dedupe_album = d["album"]
    dedupe_album_id = int(dedupe_album["id"])
    job, _ = run_job("incremental")
    ok(
        job.get("status") == "completed" and job.get("total") == 3 and job.get("succeeded") == 3,
        "incremental analyzes burst frames but skips exact duplicate",
    )
    code, dp = api(f"/api/photos?album_id={dedupe_album_id}&page_size=100")
    dedupe_items = dp.get("items") or []
    dedupe_by_name = {p["filename"]: p for p in dedupe_items}
    ok(len(dedupe_items) == 4, "dedupe album has 4 records")
    dup = dedupe_by_name.get("dup_family1.jpg") or {}
    ok(
        dup.get("status") == "duplicate" and dup.get("duplicate_of") == fam1["id"]
        and dup.get("memory_score") is None and dup.get("model_used") is None,
        "exact duplicate is linked and not analysed",
    )
    burst_rows = [dedupe_by_name.get(n) for n in ("burst_1.jpg", "burst_2.jpg", "burst_3.jpg")]
    burst_groups = {r.get("burst_group") for r in burst_rows if r}
    ok(
        len(burst_rows) == 3 and all(r and r.get("status") == "analyzed" for r in burst_rows)
        and len(burst_groups) == 1 and None not in burst_groups,
        "similar burst frames share one burst group",
    )
    code, d = api("/api/photos?status=duplicate&page_size=100")
    ok(
        code == 200 and any(p.get("id") == dup.get("id") for p in d.get("items", [])),
        "gallery status filter finds duplicate copies",
    )
    code, d = api("/api/photos?dedupe=burst&page_size=100")
    ok(code == 200 and d.get("total", 0) >= 3, "gallery dedupe filter finds burst group")
    code, fs = api("/api/faces/status")
    ok(
        code == 200 and (fs.get("face", {}).get("counts", {}) or {}).get("photos") == 8,
        "face task total excludes duplicate records",
    )

    # 16. DB down/up detection
    docker_cmd = f'"{DOCKER}"' if (os.name == "nt" or " " in DOCKER) else DOCKER
    subprocess.run(f"{docker_cmd} stop {DB_CONTAINER}", shell=True, check=True, capture_output=True)
    db_down = None
    for _ in range(10):
        code, d = api("/api/db/status", timeout=30)
        if code == 200 and d.get("db", {}).get("ok") is False:
            db_down = d["db"]
            break
        time.sleep(1)
    ok(db_down is not None, "db status reports down when postgres stopped")
    subprocess.run(f"{docker_cmd} start {DB_CONTAINER}", shell=True, check=True, capture_output=True)
    deadline = time.time() + 90
    db_up = False
    while time.time() < deadline:
        time.sleep(2)
        code, d = api("/api/db/status", timeout=30)
        if code == 200 and d.get("db", {}).get("ok"):
            db_up = True
            break
    ok(db_up, "db status recovers after postgres start")
    code, d = api("/healthz", timeout=30)
    ok(code == 200 and d.get("db") == "connected", "healthz ok after db restart")

    # 17. pages/API smoke
    code, raw = api("/")
    ok(code == 200 and b"InkPick" in raw, "index page served")
    code, raw = api("/static/app.js")
    ok(code == 200 and b"InkPick" in raw, "app.js served")
    code, d = api("/api/overview")
    ok(code == 200 and d["counts"]["albums"] >= 2, "overview counts ok")
    code, d = api("/api/system")
    ok(code == 200 and d["background_enabled"] is True, "system info ok")
    code, d = api("/api/logs?lines=50")
    ok(code == 200 and isinstance(d.get("lines"), list), "logs endpoint ok")
    code, d = api("/api/logs?lines=100")
    simple_lines = d.get("lines") or []
    ok(code == 200 and d.get("mode") == "simple", "logs default to simple mode")
    ok(
        bool(simple_lines)
        and not any(("Traceback" in line or " INFO [" in line) for line in simple_lines),
        "simple logs hide raw tracebacks and logger metadata",
    )
    ok(
        len(simple_lines) < 2 or simple_lines[0][:19] >= simple_lines[-1][:19],
        "application logs return newest entries first",
    )
    code, d = api("/api/logs?lines=100&mode=debug")
    debug_lines = d.get("lines") or []
    ok(
        code == 200 and d.get("mode") == "debug"
        and any("INFO [" in line or "ERROR [" in line or "WARNING [" in line for line in debug_lines),
        "debug logs return raw lines",
    )
    ok(
        len(debug_lines) < 2 or debug_lines[0][:19] >= debug_lines[-1][:19],
        "debug logs return newest entries first",
    )

    # 17b. Nutstore database backup / version metadata / restore
    _, sd = api("/api/settings")
    backup_defaults = (sd.get("settings") or {}).get("backup") or {}
    ok(
        backup_defaults.get("enabled") is False and backup_defaults.get("interval_days") == 10,
        "database backup defaults: off, 10-day interval",
    )
    _, general = api("/api/settings")
    original_title = ((general.get("settings") or {}).get("general") or {}).get("app_title") or "InkPick · 墨选"
    marker_title = "InkPick backup marker"
    code, d = api("/api/settings/general", "PUT", {"app_title": marker_title})
    ok(code == 200, "set backup marker setting")
    code, d = api("/api/settings/backup", "PUT", {"webdav_directory": "/InkPick/backup"})
    ok(code == 200 and (d.get("settings") or {}).get("webdav_directory") == "/InkPick/backup", "backup directory saved")
    code, d = api("/api/database/backups/run", "POST", {})
    ok(code == 202 and d.get("started") is True, "database backup starts")
    backup_done = False
    last_backup = {}
    deadline = time.time() + 120
    while time.time() < deadline:
        code, bd = api("/api/database/backups")
        last_backup = bd.get("backup") or {}
        if last_backup.get("last_backup_status") == "success" and not bd.get("in_progress"):
            backup_done = True
            break
        if last_backup.get("last_backup_status") == "failed":
            raise AssertionError(f"database backup failed: {last_backup.get('last_backup_error')}")
        time.sleep(1)
    ok(backup_done, "database backup completes")
    _, bd = api("/api/database/backups")
    cloud_items = (bd.get("cloud") or {}).get("items") or []
    ok(
        len(cloud_items) == 1 and cloud_items[0].get("dump_present") is True
        and cloud_items[0].get("pg_version") and cloud_items[0].get("app_version"),
        "cloud backup metadata exposes PostgreSQL and InkPick versions",
    )
    ok(
        bool((bd.get("local") or {}).get("pg_version"))
        and (bd.get("local") or {}).get("app_version") == "1.10.1",
        "local database/app version exposed",
    )
    code, d = api("/api/database/backups/restore", "POST", {
        "meta_name": cloud_items[0]["meta_name"], "dump_name": cloud_items[0]["dump_name"],
    })
    ok(code == 400, "database restore requires explicit confirmation")
    code, d = api("/api/settings/general", "PUT", {"app_title": "InkPick changed after backup"})
    ok(code == 200, "change setting after backup")
    code, d = api("/api/database/backups/restore", "POST", {
        "confirm": True, "meta_name": cloud_items[0]["meta_name"],
        "dump_name": cloud_items[0]["dump_name"],
    })
    ok(code == 200 and d.get("ok") is True, "database restore completes")
    _, after = api("/api/settings")
    recovered_title = ((after.get("settings") or {}).get("general") or {}).get("app_title")
    ok(recovered_title == marker_title, "database restore recovers backed-up contents")
    api("/api/settings/general", "PUT", {"app_title": original_title})

    # 18. legacy schema migration: remove what 1.2 added while keeping old photos table
    legacy_sql = (
        "ALTER TABLE photos DROP COLUMN IF EXISTS face_status; "
        "ALTER TABLE photos DROP COLUMN IF EXISTS face_attempts; "
        "ALTER TABLE photos DROP COLUMN IF EXISTS face_error; "
        "ALTER TABLE photos DROP COLUMN IF EXISTS face_count; "
        "ALTER TABLE photos DROP COLUMN IF EXISTS face_recognized_at; "
        "DROP TABLE IF EXISTS person_relations, faces, persons CASCADE; "
        "DELETE FROM settings WHERE key='face';"
    )
    cp = subprocess.run(
        f'{docker_cmd} exec {DB_CONTAINER} psql -U inkpick -d inkpick -v ON_ERROR_STOP=1 -c "{legacy_sql}"',
        shell=True, capture_output=True, text=True,
    )
    ok(cp.returncode == 0, f"simulate legacy schema: {cp.stderr[:200]}")
    cp = subprocess.run(f"{docker_cmd} restart {APP_CONTAINER}", shell=True, capture_output=True, text=True)
    ok(cp.returncode == 0, "restart app for schema migration")
    migrated = False
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            code, d = api("/healthz", timeout=15)
            if code == 200 and d.get("db") == "connected":
                migrated = True
                break
        except Exception:
            pass
        time.sleep(2)
    ok(migrated, "app recovers after legacy schema migration")
    code, d = api("/api/settings")
    face_migrated = (d.get("settings") or {}).get("face") if code == 200 else None
    ok(code == 200 and isinstance(face_migrated, dict), "migration restores face settings defaults")
    ok(face_migrated.get("enabled") is False, "migrated face defaults disabled")
    code, d = api("/api/faces/status")
    ok(code == 200 and d["face"]["state"] == "disabled", "face status works after migration")
    code, d = api("/api/persons")
    ok(code == 200 and isinstance(d.get("persons"), list), "persons table available after migration")
    code, d = api("/api/photos?face_status=done&page_size=1")
    ok(code == 200, "photos face_status column available after migration")
    code, d = api("/api/inkframe/status")
    ok(code == 200 and len(d.get("dates") or []) == 30, "frame state/tables available after legacy migration")

    print(f"\nALL PASSED ({PASSED} checks)", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\n[ERROR] {exc}", flush=True)
        raise
