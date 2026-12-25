#!/bin/sh
set -e

mkdir -p /data/logs /data/thumbnails

# Wait a bit for PostgreSQL so the very first start is smooth even without compose healthcheck.
python - <<'PY'
import os
import sys
import time

url = os.environ.get("DATABASE_URL", "")
if not url:
    print("[inkpick] DATABASE_URL is not set", flush=True)
    sys.exit(0)

try:
    import psycopg2
except Exception as exc:  # pragma: no cover
    print(f"[inkpick] psycopg2 not available: {exc}", flush=True)
    sys.exit(0)

for i in range(45):
    try:
        conn = psycopg2.connect(url, connect_timeout=3)
        conn.close()
        print("[inkpick] database is ready", flush=True)
        break
    except Exception as exc:
        print(f"[inkpick] waiting for database ({i + 1}/45): {exc}", flush=True)
        time.sleep(2)
else:
    print("[inkpick] WARNING: database not reachable at startup, continuing anyway", flush=True)
PY

exec "$@"
