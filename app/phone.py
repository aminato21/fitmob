"""One owner-paired HealthySync upload for workouts and heart rate."""
from __future__ import annotations

import hashlib
import json
import math
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.security import require_csrf
from app import heart_sync, run_parts
from app.web import templates, _base

phone_router = APIRouter()
MAX_BODY = 1024 * 1024


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def overlap(left, right):
    # Two recordings must cover at least 80% of the shorter effort.
    a = timestamp(left.get("start_date") or left["start_date_local"])
    b = timestamp(right.get("start_date") or right["start_date_local"])
    x = left.get("elapsed_time") or left.get("moving_time") or 0
    y = right.get("elapsed_time") or right.get("moving_time") or 0
    delta = (b - a).total_seconds()
    return run_parts.spans(left,right) or run_parts.spans(right,left) or a == b or (min(x, y) > 0 and abs(delta) <= 300
                      and min(x, delta + y) - max(0, delta) >= 0.8 * min(x, y))


def numeric(value, limit):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= limit:
        raise ValueError
    return value


def summaries(event):
    """Read only running fields from a HealthySync workout, including HealthKit HR statistics."""
    zone = ZoneInfo(event.get("timezone") or "UTC")
    for workout in event.get("workouts", []):
        if workout["activity_type"] != "running":
            continue
        uid = workout["id"]
        if not isinstance(uid, str) or not 1 <= len(uid) <= 256:
            raise ValueError
        start = datetime.fromisoformat(workout["start_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(workout["end_at"].replace("Z", "+00:00"))
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError
        local = start.astimezone(zone)
        start = start.astimezone(timezone.utc)
        distance = workout.get("distance_meters")
        if local.year < 2026 or not distance or end > datetime.now(timezone.utc):
            continue
        elapsed = round(numeric((end - start).total_seconds(), 86400))
        if not elapsed:
            continue
        duration = workout.get("duration_seconds")
        moving = min(elapsed, max(1, round(numeric(duration, elapsed + 60)))) if duration else None
        distance = numeric(distance, 500000)
        detail = dict(name="Apple Health run", type="Run", sport_type="Run",
                      start_date=start.isoformat(), start_date_local=local.isoformat(),
                      elapsed_time=elapsed, moving_time=moving, distance=distance,
                      average_speed=distance / moving if moving else None,
                      _import_source="phone")
        metadata = workout.get("metadata") or {}
        for key, field in (("average_heart_rate_bpm", "average_heartrate"),
                           ("max_heart_rate_bpm", "max_heartrate")):
            value = metadata.get(key)
            if type(value) in (int, float, str):
                try:
                    detail[field] = numeric(float(value), 300)
                except (ValueError, OverflowError):
                    pass
        # Match old Apple Health UUIDs even when a sender uses a prefix or different case.
        yield uid, detail


def workout_records(conn, workouts):
    records = {}
    for uid, detail in workouts:
        raw = uid.removeprefix("healthkit:")
        choices = [digest(item) for item in dict.fromkeys([uid, raw, raw.lower(), raw.upper()])]
        fingerprint = next((fp for fp in choices if conn.execute(
            "SELECT 1 FROM phone_runs WHERE fingerprint=?", (fp,)).fetchone()), choices[0])
        records[fingerprint] = detail
    return list(records.items())


def reconcile(db, conn, records):
    existing = {r["id"]: json.loads(r["detail_json"]) for r in
                conn.execute("SELECT id, detail_json FROM activities")}
    changed = set()
    # Process continuous recordings first, even when a daily export is unordered.
    for fingerprint, detail in sorted(records, key=lambda item: -item[1]["elapsed_time"]):
        row = conn.execute("SELECT activity_id,detail FROM phone_runs WHERE fingerprint=?",
                           (fingerprint,)).fetchone()
        if row and json.loads(row["detail"]) == detail:
            continue
        matches = [old for old in existing.values() if overlap(old,detail)]
        if row and existing[row["activity_id"]] not in matches:
            matches.append(existing[row["activity_id"]])
        if any(d.get("_import_source") != "phone" for d in matches):
            continue
        parts = None
        if len(matches) > 1:
            matches.sort(key=run_parts.bounds)
            if any(conn.execute("SELECT 1 FROM phone_runs JOIN phone_separate USING(fingerprint) WHERE activity_id=?",
                                (d["id"],)).fetchone() for d in matches):
                continue
            if not all(run_parts.spans(detail,d) or
                       (row and d["id"] == row["activity_id"]) for d in matches):
                continue
            identity = run_parts.can_join(conn,matches)
            if identity is None:
                continue
            run_parts.collapse(conn,matches,identity)
            for d in matches:
                if d["id"] != identity:
                    del existing[d["id"]]
                    changed.discard(d["id"])
            parts = []
        elif matches:
            old = matches[0]
            identity = old["id"]
            if old.get("_parts"):
                parts = old["_parts"]
                originals = run_parts.recordings(conn,identity)
                if not row and run_parts.replaces_join(detail,old,originals):
                    parts = []
                elif not row:
                    targets = [p for p in parts if any(r["key"] in p["keys"] and overlap(r,detail)
                                                        for r in originals)]
                    if len(targets)!=1:
                        continue
                    targets[0]["keys"].append(fingerprint)
        else:
            identity = -int(fingerprint[:13], 16) - 1
            if identity in existing:
                raise HTTPException(409)
            db.upsert_activity(dict(detail, id=identity), None, None, connection=conn)
        conn.execute("""INSERT INTO phone_runs(fingerprint,activity_id,detail) VALUES(?,?,?)
                        ON CONFLICT(fingerprint) DO UPDATE SET detail=excluded.detail""",
                     (fingerprint, identity, json.dumps(detail)))
        existing[identity] = run_parts.choose(db,conn,identity,parts)
        if parts and not existing[identity].get("_parts"):
            existing.update({r["id"]: json.loads(r["detail_json"]) for r in
                             conn.execute("SELECT id,detail_json FROM activities")})
        changed.add(identity)
    return changed


async def authenticated_body(request: Request):
    db = request.app.state.database
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or len(token) != 43:
        raise HTTPException(401)
    if not request.app.state.settings.auth_enabled:
        raise HTTPException(401)
    token_hash = digest(token)
    with db.connect() as conn:
        row = conn.execute("SELECT token_hash FROM heart_pairing WHERE id=1").fetchone()
        if not row or not secrets.compare_digest(row[0], token_hash):
            raise HTTPException(401)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise HTTPException(413)
        body.extend(chunk)
    return db, token_hash, body


@phone_router.post(heart_sync.HEART_PATH, include_in_schema=False)
async def heart_upload(request: Request):
    db, token_hash, body = await authenticated_body(request)
    return await run_in_threadpool(heart_sync.ingest, db, token_hash, body)


def page(request, heart_token=None):
    db = request.app.state.database
    groups = {}
    joined = {}
    with db.connect() as conn:
        heart = conn.execute("SELECT last_contact,last_sample,last_workout FROM heart_pairing").fetchone()
        coverage = conn.execute("""SELECT count(*) AS total,
                    count(coalesce(a.average_heartrate,h.average_heartrate,json_extract(a.detail_json,'$._segment_hr.avg'))) AS with_hr
                    FROM activities a LEFT JOIN activity_health h ON h.activity_id=a.id
                    WHERE a.id IN (SELECT activity_id FROM phone_runs)""").fetchone()
        recent = conn.execute("""SELECT a.id,a.start_date_local,a.distance_m,
            coalesce(a.average_heartrate,h.average_heartrate,json_extract(a.detail_json,'$._segment_hr.avg')) AS avg_hr,
            coalesce(a.max_heartrate,h.max_heartrate,json_extract(a.detail_json,'$._segment_hr.max')) AS peak,
            h.sample_count AS samples FROM activities a LEFT JOIN activity_health h ON h.activity_id=a.id
            WHERE a.id IN (SELECT activity_id FROM phone_runs) ORDER BY a.start_date_local DESC LIMIT 10""").fetchall()
        for row in conn.execute("""SELECT p.*, a.detail_json,h.average_heartrate AS health_avg
                   FROM phone_runs p JOIN activities a ON a.id=p.activity_id
                   LEFT JOIN activity_health h ON h.activity_id=a.id WHERE p.activity_id IN
                   (SELECT activity_id FROM phone_runs GROUP BY activity_id HAVING count(*)>1)
                   ORDER BY a.start_date_local DESC"""):
            current = json.loads(row["detail_json"])
            if current.get("_parts"):
                joined[row["activity_id"]] = current
            elif current.get("_import_source") == "phone":
                groups.setdefault(row["activity_id"], []).append(dict(
                    json.loads(row["detail"]), fingerprint=row["fingerprint"],
                    linked_hr=row["health_avg"] if current["_selected"] == row["fingerprint"] else None,
                    selected=current["_selected"] == row["fingerprint"]))
    return templates.TemplateResponse(request=request, name="phone.html",
        context=_base(request, "import", groups=groups, joined=joined, recent=recent,
                      heart=heart, heart_token=heart_token, coverage=coverage,
                      backend=str(request.base_url.replace(scheme="https")).rstrip("/"),
                      can_pair=request.app.state.settings.auth_enabled and db.user_count() > 0))


@phone_router.get("/import/phone")
def phone(request: Request):
    heart_sync.cleanup(request.app.state.database)
    return page(request)


@phone_router.post("/import/phone/undo/{identity}", dependencies=[Depends(require_csrf)])
def undo_join(request: Request, identity: int):
    db = request.app.state.database
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        run_parts.undo(db,conn,identity)
        heart_sync.promote(conn, list(heart_sync.windows(conn)))
        heart_sync.refresh(conn)
    return RedirectResponse("/import/phone#parts", status_code=303)


@phone_router.post("/import/phone/heart/pair", dependencies=[Depends(require_csrf)])
def pair_heart(request: Request):
    db = request.app.state.database
    if not request.app.state.settings.auth_enabled or not db.user_count():
        raise HTTPException(403)
    token = secrets.token_urlsafe(32)
    with db.connect() as conn:
        conn.execute("""INSERT INTO heart_pairing(id,token_hash) VALUES(1,?)
                        ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash,
                        last_contact=NULL,last_sample=NULL,last_workout=NULL""", (digest(token),))
    return page(request, heart_token=token)


@phone_router.post("/import/phone/heart/disconnect", dependencies=[Depends(require_csrf)])
def disconnect_heart(request: Request):
    db = request.app.state.database
    with db.connect() as conn:
        conn.execute("DELETE FROM heart_pairing")
        heart_sync.prune(conn, 2**62, list(heart_sync.windows(conn)))
    return RedirectResponse("/import/phone#heart", status_code=303)


@phone_router.post("/import/phone/select/{fingerprint}", dependencies=[Depends(require_csrf)])
def select(request: Request, fingerprint: str):
    db = request.app.state.database
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT p.activity_id, a.detail_json FROM phone_runs p
                            JOIN activities a ON a.id=p.activity_id WHERE fingerprint=?""",
                           (fingerprint,)).fetchone()
        if not row or json.loads(row["detail_json"]).get("_parts") or json.loads(row["detail_json"]).get("_import_source") != "phone":
            raise HTTPException(409)
        conn.execute("UPDATE phone_runs SET pinned=(fingerprint=?) WHERE activity_id=?",
                     (fingerprint, row[0]))
        run_parts.choose(db, conn, row[0])
        heart_sync.promote(conn, list(heart_sync.windows(conn)))
        heart_sync.refresh(conn)
    return RedirectResponse("/import/phone", status_code=303)
