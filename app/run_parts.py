"""Group interrupted phone runs without losing original recordings."""
from __future__ import annotations

import json

from fastapi import HTTPException

from app.heart_sync import SOURCE, millis


def bounds(d):
    start = millis(d["start_date"])
    return start, start + d["elapsed_time"] * 1000


def spans(long, short):
    """Allow a small difference in device clocks at either edge."""
    if long.get("_import_source") != "phone" or short.get("_import_source") != "phone":
        return False
    a,b = bounds(long)
    c,d = bounds(short)
    return (b-a > d-c and c >= a-30000 and d <= b+30000
            and min(b,d)-max(a,c) >= .9*(d-c))


def replaces_join(detail, old, originals):
    a,b = bounds(detail)
    c,d = bounds(old)
    return (a <= c+30000 and b >= d-30000 and b-a >= .95*(d-c)
            and all(spans(detail,r) for r in originals))


def best_of(rows):
    return max(rows, key=lambda r: (r["pinned"], r["elapsed_time"],
                                    bool(r.get("average_heartrate")), r["distance"], r["key"]))


def recordings(conn, identity):
    return [dict(json.loads(row["detail"]), key=row["fingerprint"], pinned=row["pinned"])
            for row in conn.execute("SELECT * FROM phone_runs WHERE activity_id=? ORDER BY fingerprint",
                                    (identity,))]


def consecutive(rows, limit=120):
    return all(0 <= bounds(b)[0]-bounds(a)[1] <= limit*1000 for a,b in zip(rows, rows[1:]))


def composite(parts):
    first, last = bounds(parts[0])[0], bounds(parts[-1])[1]
    duration = (last-first)//1000
    distance = sum(d["distance"] for d in parts)
    moving = sum(d["moving_time"] for d in parts) if all(d.get("moving_time") for d in parts) else None
    return dict(name="Joined run", type="Run", sport_type="Run", _import_source="phone",
                start_date=parts[0]["start_date"], start_date_local=parts[0]["start_date_local"],
                elapsed_time=duration, moving_time=moving, distance=distance,
                average_speed=distance/moving if moving else None,
                _gap_seconds=duration-sum(d["elapsed_time"] for d in parts))


def segment_hr(selected, rows):
    # Summaries only, prefer measured HealthySync samples in the analysis layer.
    a,b = bounds(selected)
    segments = []
    for r in sorted(rows, key=lambda d: (-d["elapsed_time"],d["key"])):
        if not r.get("average_heartrate"):
            continue
        c,d = bounds(r)
        if a <= c and d <= b and all(d <= x or y <= c for x,y,_ in segments):
            segments.append((c,d,r))
    if not segments:
        return None
    duration = sum(y-x for x,y,_ in segments)
    return dict(avg=round(sum((y-x)*r["average_heartrate"] for x,y,r in segments)/duration,1),
                max=max((r["max_heartrate"] for _,_,r in segments if r.get("max_heartrate")),default=None),
                percent=100*duration//(b-a))


def choose(db, conn, identity, parts=None):
    rows = recordings(conn,identity)
    if parts is None:
        current = conn.execute("SELECT detail_json FROM activities WHERE id=?", (identity,)).fetchone()
        parts = json.loads(current[0]).get("_parts")
    winner = best_of(rows)
    if parts:
        items = [best_of([r for r in rows if r["key"] in p["keys"]]) for p in parts]
        if not consecutive(items):
            # A correction can move a restart outside the window. Restore its originals.
            undo(db, conn, identity, mark_separate=False)
            return json.loads(conn.execute("SELECT detail_json FROM activities WHERE id=?", (identity,)).fetchone()[0])
        joined = composite(items)
        winner = dict(joined, key="joined")
    detail = {k:v for k,v in winner.items() if k not in ("pinned","key")}
    detail.update(id=identity, _selected=winner["key"])
    if parts:
        detail["_parts"] = parts
    if not detail.get("average_heartrate"):
        fallback = segment_hr(detail, rows)
        if fallback:
            detail["_segment_hr"] = fallback
    db.upsert_activity(detail, None, None, connection=conn)
    return detail


def can_join(conn, rows):
    # Preserve one linked identity and never discard a second check-in, pin or ZIP.
    protected = []
    for row in rows:
        i = row["id"]
        if conn.execute("""SELECT 1 FROM activity_health WHERE activity_id=? AND sources_json IS NOT ?
                        UNION ALL SELECT 1 FROM phone_runs WHERE activity_id=? AND pinned=1
                        UNION ALL SELECT 1 FROM activities WHERE id=? AND
                        (streams_json IS NOT NULL OR laps_json IS NOT NULL)""", (i,SOURCE,i,i)).fetchone():
            return None
        if conn.execute("""SELECT 1 FROM activity_checkins WHERE activity_id=?
                        UNION ALL SELECT 1 FROM completion_links WHERE activity_id=?""", (i,i)).fetchone():
            protected.append(i)
    return None if len(protected)>1 else (protected or [rows[0]["id"]])[0]


def collapse(conn, rows, keep):
    for item in rows:
        if item["id"] != keep:
            conn.execute("UPDATE phone_runs SET activity_id=? WHERE activity_id=?", (keep,item["id"]))
            conn.execute("DELETE FROM activities WHERE id=?", (item["id"],))


def suggestions(conn):
    rows = [json.loads(r[0]) for r in conn.execute(
        "SELECT detail_json FROM activities WHERE id IN (SELECT activity_id FROM phone_runs)")]
    separate = {r[0] for r in conn.execute(
        "SELECT activity_id FROM phone_runs JOIN phone_separate USING(fingerprint)")}
    chain = []
    for row in sorted((r for r in rows if r.get("_import_source")=="phone"),key=bounds)+[None]:
        blocked = row is None or row["id"] in separate
        if chain and (blocked or not consecutive([chain[-1],row])
                      or bounds(chain[-1])[1] == bounds(row)[0]):
            if len(chain)>1:
                keep = can_join(conn,chain)
                if keep is not None:
                    yield dict(rows=chain, keep=keep)
            chain = []
        if not blocked:
            chain.append(row)


def auto_join(db, conn):
    joins = list(suggestions(conn))
    for suggestion in joins:
        parts = []
        for r in suggestion["rows"]:
            parts.extend(r.get("_parts") or [
                dict(id=r["id"],keys=[p["key"] for p in recordings(conn,r["id"])])])
        collapse(conn,suggestion["rows"],suggestion["keep"])
        choose(db,conn,suggestion["keep"],parts)
    return len(joins)


def undo(db, conn, identity, mark_separate=True):
    current = conn.execute("SELECT detail_json FROM activities WHERE id=?", (identity,)).fetchone()
    parts = json.loads(current[0]).get("_parts") if current else None
    if not parts or conn.execute("SELECT 1 FROM activity_health WHERE activity_id=? AND sources_json IS NOT ?",
                                 (identity,SOURCE)).fetchone():
        raise HTTPException(409, "The joined run has changed. Review it before splitting.")
    rows = recordings(conn,identity)
    if mark_separate:
        conn.executemany("INSERT OR IGNORE INTO phone_separate VALUES (?)", [(r["key"],) for r in rows])
    for part in parts:
        i = part["id"]
        if i != identity:
            if conn.execute("SELECT 1 FROM activities WHERE id=?", (i,)).fetchone():
                raise HTTPException(409)
            original = next(r for r in rows if r["key"] in part["keys"])
            db.upsert_activity(dict(original,id=i),None,None,connection=conn)
            conn.executemany("UPDATE phone_runs SET activity_id=? WHERE fingerprint=?",
                             [(i,k) for k in part["keys"]])
    for part in parts:
        choose(db,conn,part["id"],[])
