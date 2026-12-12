from datetime import datetime, timedelta, timezone

import pytest

from app import run_parts
from app.analysis import build_run_rows
from app.phone import digest
from app.plans import plan_state
from test_heart_sync import batch, owner, pulse, reading, run, token, HEART_PATH
from test_workflow import setup


START = datetime(2026, 5, 1, 13, tzinfo=timezone.utc)


def part(label, offset, duration, distance, bpm=None):
    detail = dict(run(START + timedelta(seconds=offset), duration), distance=distance)
    if bpm:
        detail["average_heartrate"] = bpm
    return digest(label), detail


A = part("a", 0, 300, 700, 120)
B = part("b", 330, 600, 1300, 150)
C = part("c", 970, 300, 550, 180)
FULL = part("full", 0, 1270, 2800)


@pytest.mark.parametrize("batches", [[[A,B,C,FULL]], [[FULL],[C,A,B]], [[B,A],[C],[FULL]],
                                      [[B],[FULL],[A,C]], [[A,C],[FULL,B]]])
def test_continuous_run_and_restarts_in_any_order(tmp_path, batches):
    settings, db, store = setup(tmp_path)
    for records in batches:
        pulse(db, records)
    (row,), _ = build_run_rows(db.all_activities(), settings)
    assert row["distance_km"] == 2.8 and row["elapsed_time_sec"] == 1270
    assert row["hr_coverage_percent"] == 94
    assert row["average_heartrate"] == 150
    assert row["heart_rate_source"] == "segment_averages"
    assert row["recording_gap_seconds"] is None
    revision = store.revision()
    pulse(db,[B,C,FULL,A])
    assert revision == store.revision()
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM phone_runs").fetchone()[0] == 4


def test_join_preserves_originals_and_undo_survives_import_and_restart(owner):
    client, db, store, csrf = owner
    pulse(db,[B])
    identity, = db.activity_ids()
    state = plan_state(client.app.state.settings,db)
    store.link(state["next_session"]["id"],identity)
    db.save_checkin(identity,dict(perceived_effort=4))
    pulse(db,[A,C,part("duplicate",330,600,1300,150)])
    assert db.activity_ids()=={identity}
    row, = db.all_activities()
    assert row["detail"]["distance"] == 2550
    assert row["detail"]["moving_time"] == 1200
    assert row["detail"]["_gap_seconds"] == 70
    assert "1:10 unrecorded" in client.get(f"/activity/{identity}").text
    assert "Undo join" in client.get("/import/phone").text
    pulse(db,[part("c",970,300,560,180)])
    assert db.all_activities()[0]["detail"]["distance"] == 2560
    url = f"/import/phone/undo/{identity}"
    assert client.post(url).status_code == 403
    assert client.post(url,data=csrf).status_code == 200
    assert client.post(url,data=csrf).status_code == 409
    pulse(db,[A,B,C])
    with db.connect() as conn:
        assert run_parts.auto_join(db,conn)==0
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    assert db.activity_count()==3
    assert db.get_checkin(identity)["perceived_effort"] == 4
    assert store.sessions(completed_only=True)[0]["activity_id"] == identity


def test_healthy_sync_coverage_across_restarts_no_fill(owner):
    client, db, store, csrf = owner
    headers=token(client,csrf)
    pulse(db,[A,B,C,FULL])
    readings = [reading(str(i),START+timedelta(seconds=i),val)
                for i,val in [(0,120),(1,100),(330,140),(970,160),(1270,200)]]
    assert client.post(HEART_PATH,headers=headers,json=batch(*readings)).status_code==200
    (row,),_=build_run_rows(db.all_activities(),client.app.state.settings)
    assert row["hr_coverage_percent"]==7
    assert row["average_heartrate"]==130
    assert row["hr_efficiency_index"] is None
    assert "7% coverage" in client.get(f"/activity/{row['id']}").text


def test_gap_limit_and_protected_links(tmp_path):
    settings, db, store=setup(tmp_path)
    pulse(db,[A,part("b",420,350,500),part("c",891,300,650)])
    assert db.activity_count()==2
    for record in db.all_activities():
        db.save_checkin(record["detail"]["id"],dict(perceived_effort=2))
    pulse(db,[part("c",890,300,650)])
    assert db.activity_count()==2 and db.checkin_count()==2
    pulse(db,[FULL])
    assert db.activity_count()==2 and db.checkin_count()==2


def test_correction_outside_window_splits_safely(tmp_path):
    _, db, _ = setup(tmp_path)
    pulse(db,[A,B,C])
    pulse(db,[part("c",1300,300,600,145)])
    assert db.activity_count()==2
    assert [r["detail"]["distance"] for r in db.all_activities()] == [2000,600]
