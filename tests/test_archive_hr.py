from datetime import timedelta
from zipfile import ZipFile

from app.analysis import build_run_rows
from app.heart_sync import millis, refresh
from app.offline_import import import_strava_zip
from app.plans import plan_state
from app.run_parts import undo
from test_heart_sync import pulse
from test_run_parts import START, part
from test_workflow import client_for, form, setup


def tracks(path, *items):
    with ZipFile(path, "w") as archive:
        for i, (offset, beats) in enumerate(items):
            points = ""
            for n, bpm in enumerate(beats):
                time = START + timedelta(seconds=offset + n * 30)
                points += f"<trkpt><time>{time.isoformat()}</time><hr>{bpm}</hr></trkpt>"
            archive.writestr(f"activities/{900000+i}.gpx",
                             f"<gpx><trk><type>running</type><trkseg>{points}</trkseg></trk></gpx>")


def test_zip_restores_restarts_without_changing_plan_or_distance(tmp_path, monkeypatch):
    client, settings, db, store = client_for(tmp_path, monkeypatch)
    archive = tmp_path / "archive.zip"
    with client:
        pulse(db, [part("a", 0, 90, 220), part("b", 120, 90, 240), part("c", 240, 90, 230)])
        identity, = db.activity_ids()
        store.link(plan_state(settings, db)["next_session"]["id"], identity)
        db.save_checkin(identity, {"perceived_effort": 5})
        initial = store.revision()
        tracks(archive, (0, [130]*3), (120, [150]*3), (240, [140]*3))
        r = client.post("/import", files={"archive":("runs.zip", archive.read_bytes())},
                        data=form(client, "/import"))
        assert "Matched phone runs" in r.text and "0 new" in r.text
        revision = store.revision()
        assert revision != initial
        result = import_strava_zip(archive, settings, db)
        assert result["phone_matches"][0]["unchanged"] == 3
        assert store.revision() == revision
        assert db.activity_ids() == {identity}
        (row,), _ = build_run_rows(db.all_activities(), settings)
        assert row["distance_m"] == 690
        assert row["average_heartrate"] == 140
        assert row["hr_coverage_percent"] == 81
        assert row["heart_rate_source"] == "strava_samples"
        assert "1:00 missing" in client.get(f"/activity/{identity}").text
        assert "1 of 1 runs have heart rate" in client.get("/import/phone").text
        with db.connect() as conn:
            undo(db, conn, identity)
        rows, _ = build_run_rows(db.all_activities(), settings)
        assert [r["average_heartrate"] for r in rows] == [130,150,140]
        assert db.get_checkin(identity)["perceived_effort"] == 5
        assert store.sessions(completed_only=True)[0]["activity_id"] == identity


def test_zip_and_healthysync_prioritize_phone_and_keep_pin(tmp_path):
    settings, db, store = setup(tmp_path)
    pulse(db, [part("a", 0, 180, 420)])
    identity, = db.activity_ids()
    with db.connect() as conn:
        conn.execute("UPDATE phone_runs SET pinned=1")
        conn.execute("INSERT INTO heart_samples VALUES (?,?,?)", (b"reading", millis(START.isoformat()), 120))
        refresh(conn)
    path = tmp_path / "runs.zip"
    tracks(path, (0, [200,130,140]))
    import_strava_zip(path, settings, db)
    assert db.phone_selection_pinned(identity)
    (row,), _ = build_run_rows(db.all_activities(), settings)
    assert row["heart_rate_source"] == "combined"
    assert row["average_heartrate"] == 130 and row["max_heartrate"] == 140
    assert row["hr_coverage_percent"] == 50
    revision = store.revision()
    tracks(path, (0, [200,130,170]))
    import_strava_zip(path, settings, db)
    assert store.revision() != revision
    assert db.all_activities()[0]["supplement"]["avg"] == 140


def test_summary_only_and_poorer_reimport(tmp_path):
    settings, db, _ = setup(tmp_path)
    pulse(db, [part("a", 0, 180, 420)])
    path = tmp_path / "runs.zip"
    for hr in ("145", ""):
        with ZipFile(path, "w") as archive:
            archive.writestr("activities.csv",
                "Activity ID,Activity Date,Activity Name,Activity Type,Distance,Elapsed Time,Average Heart Rate\n"
                f"888888,{START.isoformat()},test,Run,0.42,180,{hr}\n")
        import_strava_zip(path, settings, db)
        (row,), _ = build_run_rows(db.all_activities(), settings)
        assert row["average_heartrate"] == 145
        assert row["heart_rate_source"] == "strava_summary"
        assert row["hr_coverage_percent"] is None


def test_multiple_possible_matches_are_skipped(tmp_path):
    settings, db, _ = setup(tmp_path)
    pulse(db, [part("a", 0, 90, 220), part("b", 120, 90, 240)])
    with db.connect() as conn:
        undo(db, conn, next(iter(db.activity_ids())))
    path = tmp_path / "runs.zip"
    tracks(path, (0, [135]*8))
    result = import_strava_zip(path, settings, db)
    assert result["ambiguous"] == 1
    assert db.activity_count() == 2
    assert all(not r["supplement"] for r in db.all_activities())
