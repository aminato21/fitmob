from datetime import date, timedelta

from app.progress import weekly_progress, pulse_chart
from test_workflow import client_for


def test_weeks_compare_equal_days_and_separate_confirmation():
    today = date(2026, 12, 2)  # Wednesday
    rows = [
        {"_date": today - timedelta(days=d), "id": d, "distance_km": km}
        for d, km in [(8, 3), (5, 6), (0, 3.4)]
    ]
    weeks = weekly_progress(rows, today, {8})
    assert len(weeks) == 6
    assert weeks[-1]["label"] == "Nov 30 – Dec 2"
    assert weeks[-1]["distance_km"] == 3.4
    assert weeks[-1]["delta"] == 0.4
    assert weeks[-1]["confirmed"] == 0
    assert weeks[-2]["distance_km"] == 9
    assert weeks[-2]["confirmed"] == 1
    assert weeks[-2]["delta"] is None
    assert weeks[0]["latest"] is None
    assert weekly_progress(rows[:2], today, set())[-1]["delta"] is None


def test_missing_distance_and_empty_history():
    today = date(2026, 12, 6)
    rows = [{"_date": today - timedelta(days=7), "id": 1, "distance_km": 3},
            {"_date": today, "id": 2, "distance_km": None}]
    assert weekly_progress(rows, today, set())[-1]["delta"] is None
    assert all(w["delta"] is None for w in weekly_progress([], today, set()))


def test_timed_readings_do_not_bridge_gaps_or_fabricate_a_trace():
    record = {"detail": {"elapsed_time": 185},
              "streams": {"time": [0, 29, 35, 125, 151], "heartrate": [120, 124, 130, 145, 160]}}
    chart = pulse_chart(None, record)
    assert chart["gaps"] == [{"start": 60, "end": 120}, {"start": 180, "end": 185}]
    assert chart["missing"] == 65
    assert len(chart["segments"]) == 2
    record["streams"] = {}
    record["detail"]["average_heartrate"] = 145
    assert pulse_chart(None, record) is None


def test_healthy_sync_chart_bins_are_scoped_to_workout(tmp_path, monkeypatch):
    from app.heart_sync import millis, refresh
    from app.phone import digest, reconcile

    client, _, db, _ = client_for(tmp_path, monkeypatch)
    start = "2026-04-01T10:00:00+00:00"
    workout = dict(type="Run", sport_type="Run", name="Run", distance=3400, start_date=start,
                   start_date_local=start, elapsed_time=1800, moving_time=1800, _import_source="phone")
    with client:
        with db.connect() as conn:
            identity, = reconcile(db, conn, [(digest("test"), workout)])
            for t in range(-30, 1830, 30):
                if not (510 <= t < 600 or 1200 <= t < 1290):
                    conn.execute("INSERT INTO heart_samples VALUES (?,?,?)",
                                 (digest(str(t)), millis(start) + t * 1000, 142))
            refresh(conn)
        response = client.get(f"/activity/{identity}")
        assert "no-store" in response.headers["cache-control"]
        assert "90% coverage" in response.text and "3:00 missing" in response.text
        assert response.text.count("<polyline") == 3
        assert "8:30 – 10:00" in response.text and "20:00 – 21:30" in response.text
        assert "Mi Fitness" not in response.text and "Runna" not in response.text
