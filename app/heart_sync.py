"""HealthySync custom backend. Store no names, routes, payloads or device identifiers."""
from __future__ import annotations

import hashlib
import json
import math
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfoNotFoundError

from fastapi import HTTPException

HEART_PATH = "/api/apple-health/sync"
SOURCE = '["HealthySync"]'
GRACE_MS = 72 * 3600 * 1000
MAX_ROWS = 200_000
MAX_PENDING = 200_000


def millis(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError
    return round(dt.timestamp() * 1000)


def windows(conn):
    # Use only the selected phone recording, including its exact UTC boundaries.
    for row in conn.execute("""SELECT id,detail_json FROM activities
                               WHERE id IN (SELECT activity_id FROM phone_runs)"""):
        detail = json.loads(row["detail_json"])
        if detail.get("_import_source") != "phone":
            continue
        start = millis(detail["start_date"])
        yield row["id"], start, start + int(detail["elapsed_time"] * 1000)


def coverage(conn, start, end):
    """Fraction of elapsed time in 30-second bins with at least one reading."""
    width = 30_000
    bins = conn.execute("""SELECT DISTINCT (at_ms-?)/? FROM heart_samples
                           WHERE at_ms>=? AND at_ms<?""", (start, width, start, end))
    observed = sum(min(width, end-start-index*width) for index, in bins)
    return 100 * observed // (end-start) if end > start else 0


def refresh(conn, runs=None):
    """Update derived rows only. Preserve Apple Health ZIP data and direct HR."""
    for identity, start, end in (windows(conn) if runs is None else runs):
        count, avg, low, high = conn.execute(
            """SELECT count(*),round(avg(bpm),1),min(bpm),max(bpm)
               FROM heart_samples WHERE at_ms>=? AND at_ms<?""", (start, end)
        ).fetchone()
        if not count:
            conn.execute("DELETE FROM activity_health WHERE activity_id=? AND sources_json=?",
                         (identity, SOURCE))
            continue
        conn.execute("""INSERT INTO activity_health
            (activity_id,average_heartrate,min_heartrate,max_heartrate,sample_count,sources_json)
            VALUES (?,?,?,?,?,?) ON CONFLICT(activity_id) DO UPDATE SET
            average_heartrate=excluded.average_heartrate,min_heartrate=excluded.min_heartrate,
            max_heartrate=excluded.max_heartrate,sample_count=excluded.sample_count,
            updated_at=CURRENT_TIMESTAMP WHERE activity_health.sources_json=excluded.sources_json""",
                     (identity, avg, low, high, count, SOURCE))


def prune(conn, cutoff, runs):
    # Only unmatched data expires. Keep an indexed time series for corrections.
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS hr_intervals (lo INTEGER,hi INTEGER)")
    conn.execute("DELETE FROM hr_intervals")
    conn.executemany("INSERT INTO hr_intervals VALUES(?,?)", [(s,e) for _,s,e in runs])
    conn.execute("""DELETE FROM heart_samples WHERE at_ms<? AND NOT EXISTS
                    (SELECT 1 FROM hr_intervals WHERE at_ms>=lo AND at_ms<hi)""", (cutoff,))
    conn.execute("DELETE FROM pending_heart WHERE received_ms<?", (cutoff,))


def promote(conn, runs):
    # The initial iPhone upload can send all heart-rate batches before workouts.
    for _, start, end in runs:
        conn.execute("""INSERT OR IGNORE INTO heart_samples
                        SELECT fingerprint,at_ms,bpm FROM pending_heart
                        WHERE at_ms>=? AND at_ms<?""", (start, end))
        conn.execute("DELETE FROM pending_heart WHERE at_ms>=? AND at_ms<?", (start, end))


def cleanup(db):
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM heart_samples UNION ALL SELECT 1 FROM pending_heart LIMIT 1").fetchone():
            conn.execute("BEGIN IMMEDIATE")
            prune(conn, int(datetime.now(timezone.utc).timestamp()*1000) - GRACE_MS,
                  list(windows(conn)))


def parse_batch(event):
    from app.phone import summaries
    if event["schema_version"] not in (1, 2):
        raise ValueError
    device = event["device_id"]
    if not isinstance(device, str) or not 1 <= len(device) <= 200:
        raise ValueError
    metrics, removals = event.get("metrics", []), event.get("deletions", [])
    batches = (metrics, removals, event.get("workouts", []))
    if not any(k in event for k in ("metrics","workouts","deletions")):
        raise ValueError
    if not all(isinstance(arr, list) for arr in batches) or sum(map(len,batches))>1000:
        raise ValueError

    def key(item):
        uid = item["id"]
        if not isinstance(uid, str) or not 1 <= len(uid) <= 256:
            raise ValueError
        return hashlib.sha256(json.dumps([device, uid]).encode()).digest()

    readings = {}
    for item in metrics:
        if item["type"] != "heart_rate":
            continue
        if item["id"].startswith("healthkit:aggregate:") or (item.get("metadata") or {}).get("aggregation"):
            continue
        if item["unit"] not in ("count/min", "bpm"):
            continue
        at = millis(item["start_at"])
        end = millis(item.get("end_at") or item["start_at"])
        bpm = item["value"]
        if (type(bpm) not in (int, float) or not math.isfinite(bpm) or not 0 < bpm <= 300
                or not 0 <= end-at <= 60000):
            continue
        readings[key(item)] = (at, bpm)
    deleted = {key(item) for item in removals if item["kind"] == "metric"}
    return readings, deleted, list(summaries(event))


def ingest(db, token_hash, data):
    from app.phone import reconcile, workout_records
    from app import run_parts
    try:
        readings, removals, workouts = parse_batch(json.loads(data))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError, OSError, ZoneInfoNotFoundError):
        raise HTTPException(422, "Expected a HealthySync upload.") from None
    clock = datetime.now(timezone.utc)
    now_ms = int(clock.timestamp()*1000)
    cutoff = now_ms - GRACE_MS
    added = repeated = deleted = 0
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT token_hash,last_contact FROM heart_pairing WHERE id=1").fetchone()
        if not row or not secrets.compare_digest(row[0], token_hash):
            raise HTTPException(401)
        records = workout_records(conn, workouts)
        changed = reconcile(db, conn, records) if records else set()
        if changed:
            run_parts.auto_join(db, conn)
        if records:
            conn.execute("UPDATE heart_pairing SET last_workout=? WHERE id=1", (clock.isoformat(),))
            conn.execute("INSERT INTO import_events(source,created_at) VALUES('phone',?)", (clock.isoformat(),))
        runs = list(windows(conn))
        if not row[1] or millis(row[1]) // 3600000 != now_ms // 3600000:
            prune(conn, cutoff, runs)
        if changed:
            promote(conn, runs)
        touched = set()
        for fingerprint in readings.keys() | removals:
            old = conn.execute("SELECT at_ms,bpm FROM heart_samples WHERE fingerprint=?",
                               (fingerprint,)).fetchone()
            if fingerprint in removals:
                deleted += conn.execute("DELETE FROM pending_heart WHERE fingerprint=?", (fingerprint,)).rowcount
                if old:
                    conn.execute("DELETE FROM heart_samples WHERE fingerprint=?", (fingerprint,))
                    touched.add(old[0])
                    deleted += 1
                continue
            at, bpm = readings[fingerprint]
            if old and tuple(old) == (at, bpm):
                repeated += 1
                continue
            if at > now_ms + 300000:
                continue
            if old:
                touched.add(old[0])
            if at < cutoff and not any(s <= at < e for _,s,e in runs):
                if old:
                    conn.execute("DELETE FROM heart_samples WHERE fingerprint=?", (fingerprint,))
                if at >= millis("2025-12-31T00:00:00Z"):
                    conn.execute("INSERT OR REPLACE INTO pending_heart VALUES (?,?,?,?)",
                                 (fingerprint, at, bpm, now_ms))
                continue
            conn.execute("DELETE FROM pending_heart WHERE fingerprint=?", (fingerprint,))
            conn.execute("INSERT OR REPLACE INTO heart_samples VALUES (?,?,?)",
                         (fingerprint, at, bpm))
            touched.add(at)
            added += 1
        if readings:
            excess = conn.execute("SELECT count(*) FROM pending_heart").fetchone()[0] - MAX_PENDING
            if excess > 0:
                conn.execute("DELETE FROM pending_heart WHERE rowid IN (SELECT rowid FROM pending_heart ORDER BY at_ms LIMIT ?)", (excess,))
        if (added or changed) and conn.execute("SELECT count(*) FROM heart_samples").fetchone()[0] > MAX_ROWS:
            raise HTTPException(507, "Heart-rate storage limit reached.")
        if changed:
            refresh(conn, runs)
        elif touched:
            refresh(conn, [w for w in runs if any(w[1] <= at < w[2] for at in touched)])
        conn.execute("""UPDATE heart_pairing SET last_contact=?,
                     last_sample=CASE WHEN ? THEN ? ELSE last_sample END WHERE id=1""",
                     (clock.isoformat(), bool(readings), clock.isoformat()))
    return dict(ok=True, received=added+len(changed), duplicates=repeated, deleted=deleted)
