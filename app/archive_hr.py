"""Keep Strava supplements independent of phone selection, joins and undo."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from statistics import fmean

from app.analysis import stream_data
from app.heart_sync import millis
from app.run_parts import bounds


def timestamp_ms(detail):
    from app.phone import timestamp
    return round(timestamp(detail["start_date"]).timestamp() * 1000)


def match_phone(conn, parsed):
    """Return None for a new file, False for ambiguity, or the one matched run."""
    from app.phone import overlap
    d = parsed.detail
    a = timestamp_ms(d)
    if parsed.first_sample_ms is not None and abs(a - parsed.first_sample_ms) > 300000:
        # Prefer the absolute track time when a local CSV clock disagrees.
        from datetime import datetime, timezone
        a = parsed.first_sample_ms
        d = dict(d, start_date=datetime.fromtimestamp(a/1000, timezone.utc).isoformat())
    b = a + round((d.get("elapsed_time") or d.get("moving_time") or 0) * 1000)
    matches = {}
    for row in conn.execute("""SELECT p.activity_id,p.fingerprint,p.detail,a.detail_json
            FROM phone_runs p JOIN activities a ON a.id=p.activity_id"""):
        selected = json.loads(row["detail_json"])
        if selected.get("_import_source") != "phone":
            continue
        original = json.loads(row["detail"])
        start, end = bounds(selected)
        covered = min(end, b) - max(start, a)
        inside = b > a and covered >= .9 * (b-a) and a >= start-30000 and b <= end+30000
        if not (inside or overlap(selected, d) or overlap(original, d)):
            continue
        # Attach to a component so splitting a join restores the proper sample window.
        x, y = bounds(original)
        score = (abs(a-x) + abs(b-y), row["fingerprint"])
        key = row["activity_id"]
        if key not in matches or score < matches[key][0]:
            matches[key] = score, selected
    known = conn.execute("""SELECT activity_id FROM strava_supplements
        JOIN phone_runs USING(fingerprint) WHERE archive_id=?""", (d["id"],)).fetchone()
    if not matches:
        return False if known else None
    if len(matches) != 1 or (known and known[0] not in matches):
        return False
    identity, ((_, fingerprint), selected) = next(iter(matches.items()))
    return identity, fingerprint, selected


def save_supplement(conn, parsed, match):
    identity, fingerprint, selected = match
    detail = parsed.detail
    start = timestamp_ms(detail)
    duration = round(1000 * (detail.get("elapsed_time") or detail.get("moving_time") or 0))
    times = stream_data(parsed.streams, "time") or []
    pulse = stream_data(parsed.streams, "heartrate") or []
    samples = []
    # File points can begin after the start time in the workout summary.
    origin = parsed.first_sample_ms if parsed.first_sample_ms is not None else start
    for t, hr in zip(times, pulse):
        if type(hr) in (float, int) and 0 < hr <= 300 and math.isfinite(t):
            samples.append([origin + round(t * 1000), hr])
    average = detail.get("average_heartrate")
    peak = detail.get("max_heartrate")
    average = average if average and 0 < average <= 300 else None
    peak = peak if peak and 0 < peak <= 300 else None
    old = conn.execute("SELECT * FROM strava_supplements WHERE archive_id=?", (detail["id"],)).fetchone()
    if old and not samples and old["samples_json"] != "[]":
        return "kept"
    if not samples and not average:
        return "kept"
    data = (fingerprint, start, duration, average, peak, json.dumps(samples, separators=(",", ":")))
    if old and tuple(old[k] for k in ("fingerprint","start_ms","duration_ms","average","peak","samples_json")) == data:
        return "unchanged"
    conn.execute("""INSERT OR REPLACE INTO strava_supplements
        (archive_id,fingerprint,start_ms,duration_ms,average,peak,samples_json)
        VALUES (?,?,?,?,?,?,?)""", (detail["id"], *data))
    return "timed" if samples else "summary"


def supplements(conn):
    """Produce a single HR series per phone run. Phone samples win each occupied bin."""
    grouped = defaultdict(list)
    for item in conn.execute("""SELECT p.activity_id,s.* FROM strava_supplements s
            JOIN phone_runs p USING(fingerprint) ORDER BY duration_ms DESC, archive_id"""):
        grouped[item["activity_id"]].append(item)
    results = {}
    for identity, files in grouped.items():
        detail = json.loads(conn.execute("SELECT detail_json FROM activities WHERE id=?", (identity,)).fetchone()[0])
        if detail.get("_import_source") != "phone":
            continue
        start, end = bounds(detail)
        bins = defaultdict(list)
        for at, bpm in conn.execute("SELECT at_ms,bpm FROM heart_samples WHERE at_ms>=? AND at_ms<? ORDER BY at_ms",
                                    (start, end)):
            bins[(at-start)//30000].append(bpm)
        phone_count = len(bins)
        summaries = []
        for item in files:
            a = item["start_ms"]
            b = a + item["duration_ms"]
            source = defaultdict(list)
            for at, bpm in json.loads(item["samples_json"]):
                if start <= at < end:
                    source[(at-start)//30000].append(bpm)
            for slot, readings in source.items():
                bins.setdefault(slot, readings)
            if (item["average"] and a >= start-30000 and b <= end+30000 and
                    min(b,end) > max(a,start) and all(b <= x or a >= y for x,y,_ in summaries)):
                summaries.append((max(a,start),min(b,end),item))
            elif not item["duration_ms"] and abs(a-start) <= 30000 and item["average"] and not summaries:
                summaries.append((start,start,item))
        if len(bins) > phone_count:
            means = {slot: fmean(samples) for slot, samples in bins.items()}
            observed = sum(min(30000,end-start-k*30000) for k in bins)
            results[identity] = dict(
                source="combined" if phone_count else "strava_samples", bins=means,
                avg=round(fmean(means.values()),1), peak=max(max(v) for v in bins.values()),
                coverage=100*observed//(end-start), count=sum(map(len,bins.values())))
        elif not bins and summaries:
            duration = sum(y-x for x,y,_ in summaries)
            average = (sum((y-x)*s["average"] for x,y,s in summaries)/duration
                       if duration else summaries[0][2]["average"])
            results[identity] = dict(
                source="strava_summary", avg=round(average,1), count=None,
                peak=max((s["peak"] for _,_,s in summaries if s["peak"]),default=None),
                coverage=100*duration//(end-start) if duration and duration < end-start else None)
    return results
