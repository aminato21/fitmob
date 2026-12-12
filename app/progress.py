"""Read-only data for the weekly chart and the exercise pulse trace."""
from datetime import datetime, timedelta
from math import ceil, isfinite
from zoneinfo import ZoneInfo

from app.analysis import stream_data
from app.heart_sync import millis


def local_today():
    return datetime.now(ZoneInfo("Africa/Casablanca")).date()


def weekly_progress(rows, today, linked_ids):
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for offset in reversed(range(6)):
        start = monday - timedelta(weeks=offset)
        end = min(start + timedelta(days=6), today)
        current = [r for r in rows if start <= r["_date"] <= end]
        prior_start = start - timedelta(weeks=1)
        prior_end = end - timedelta(weeks=1)
        previous = [r for r in rows if prior_start <= r["_date"] <= prior_end]
        distance = round(sum(r["distance_km"] or 0 for r in current), 1)
        comparable = current and previous and all(r["distance_km"] is not None for r in current + previous)
        delta = previous_km = None
        if comparable:
            previous_km = round(sum(r["distance_km"] for r in previous), 1)
            delta = round(distance - previous_km, 1)
        label = f"{start:%b} {start.day}"
        if end != start:
            label += f" – {end:%b} {end.day}" if start.month != end.month else f" – {end.day}"
        weeks.append(dict(
            label=label, distance_km=distance, delta=delta, partial=end.weekday() != 6,
            previous_km=previous_km,
            confirmed=sum(r["id"] in linked_ids for r in current),
            latest=current[-1] if current else None,
            missing_distance=any(r["distance_km"] is None for r in current),
        ))
    maximum = max(w["distance_km"] for w in weeks) or 1
    for i, week in enumerate(weeks):
        week["x"] = 22 + i * 60
        week["y"] = round(108 - 78 * week["distance_km"] / maximum, 1)
    return weeks


def pulse_chart(database, record):
    """Average readings per 30 s, leaving bins with no samples visibly empty."""
    detail = record["detail"]
    seconds = detail.get("elapsed_time")
    if not isinstance(seconds, (int, float)) or not 0 < seconds <= 86400:
        return None
    seconds = int(seconds)
    if not seconds:
        return None
    bins = [[] for _ in range(ceil(seconds / 30))]
    supplement = record.get("supplement") or {}
    if supplement.get("bins"):
        for index, avg in supplement["bins"].items():
            bins[index].append(avg)
    elif record.get("hr_coverage") is not None and detail.get("_import_source") == "phone":
        start = millis(detail["start_date"])
        with database.connect() as conn:
            for index, avg in conn.execute(
                """SELECT (at_ms - ?) / 30000 AS slot, avg(bpm) FROM heart_samples
                   WHERE at_ms >= ? AND at_ms < ? GROUP BY slot""",
                (start, start, start + seconds * 1000),
            ):
                bins[index].append(avg)
    else:
        times = stream_data(record.get("streams"), "time") or []
        pulse = stream_data(record.get("streams"), "heartrate") or []
        if len(times) != len(pulse):
            return None
        for t, bpm in zip(times, pulse):
            if (type(t) in (int, float) and 0 <= t <= seconds and
                    type(bpm) in (int, float) and isfinite(bpm) and 0 < bpm <= 300):
                bins[min(int(t // 30), len(bins)-1)].append(bpm)
    values = [sum(b) / len(b) if b else None for b in bins]
    observed = [v for v in values if v is not None]
    if not observed:
        return None

    step = max(5, ceil((max(observed) - min(observed) + 10) / 20) * 5)
    low = max(0, int((min(observed) - 3) // 5) * 5)
    segments, gaps = [], []
    for i, value in enumerate(values):
        start, end = i * 30, min(seconds, (i + 1) * 30)
        if value is None:
            if i == 0 or values[i-1] is not None:
                gaps.append(dict(start=start))
            gaps[-1]["end"] = end
        else:
            if i == 0 or values[i-1] is None:
                segments.append([])
            x = 35 + 145 * (start + end) / seconds
            y = 144 - 32 * (value - low) / step
            segments[-1].append((round(x, 2), round(y, 2)))
    missing = sum(g["end"] - g["start"] for g in gaps)
    return dict(segments=segments, gaps=gaps, missing=missing, seconds=seconds,
                source=supplement.get("source"),
                coverage=100 * (seconds - missing) // seconds,
                labels=[low + i * step for i in range(5)])
