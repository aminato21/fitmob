import re
from datetime import datetime, timedelta, timezone

import pytest

from app.auth import hash_password
from app.heart_sync import HEART_PATH, ingest
from app.phone import digest, reconcile
from app import run_parts, heart_sync
from test_workflow import client_for, form


@pytest.fixture
def owner(tmp_path, monkeypatch):
    client, settings, db, store = client_for(
        tmp_path, monkeypatch, auth_enabled=True, auth_secret_key="test-secret")
    db.create_user("owner", *hash_password("test-pass"))
    with client:
        client.post("/login", data={"username":"owner","password":"test-pass"})
        csrf = form(client,"/import/phone")
        yield client, db, store, csrf


def token(client, csrf):
    response = client.post("/import/phone/heart/pair", data=csrf)
    assert "no-store" in response.headers["cache-control"]
    value = re.search('aria-label="HealthySync token" value="([^"]+)"',response.text)[1]
    assert value not in client.get("/import/phone").text
    return {"Authorization":"Bearer " + value}


def batch(*metrics, deletions=None):
    return dict(schema_version=2,device_id="iphone",export_id="id",metrics=list(metrics),
                deletions=deletions or [],workouts=[],source="ios-healthkit")


def reading(key, when, bpm):
    return dict(id="healthkit:"+key,type="heart_rate",start_at=when.isoformat(),
                end_at=when.isoformat(),value=bpm,unit="count/min",
                source_name="private device",metadata={})


def run(start, seconds=600):
    return dict(type="Run",sport_type="Run",name="Apple Health run",distance=1000,
                start_date=start.isoformat(),start_date_local=start.isoformat(),
                elapsed_time=seconds,moving_time=seconds,_import_source="phone")


def pulse(db, records):
    with db.connect() as conn:
        if reconcile(db,conn,records):
            run_parts.auto_join(db,conn)
            heart_sync.refresh(conn)


def test_pairing_is_separate_and_upload_only(owner):
    client, db, store, csrf = owner
    assert client.post("/import/phone/heart/pair").status_code == 403
    assert client.post(HEART_PATH,json=batch()).status_code == 401
    old = token(client,csrf)
    headers = token(client,csrf)
    assert client.post(HEART_PATH,json=batch(),headers=old).status_code == 401
    assert client.post("/sync/pulse",headers=headers,json={}).status_code == 404
    assert client.post("/import/phone/pair",data=csrf).status_code == 404
    saved = dict(client.cookies)
    client.cookies.clear()
    assert client.get("/coach",headers=headers).status_code == 401
    test = dict(batch(),schema_version=1)
    assert client.post(HEART_PATH,headers=headers,json=test).json()==dict(ok=True,received=0,duplicates=0,deleted=0)
    assert client.post(HEART_PATH,headers=headers,json={}).status_code == 422
    assert client.post(HEART_PATH,headers=headers,content=b"x"*1048577).status_code == 413
    client.cookies.update(saved)
    assert client.post("/import/phone/heart/disconnect",data=csrf).status_code==200
    assert client.post(HEART_PATH,headers=headers,json=batch()).status_code==401


def test_backfill_boundaries_deletes_and_retries(owner):
    client, db, store, csrf = owner
    h=token(client,csrf)
    start=datetime(2026,4,1,10,tzinfo=timezone(timedelta(hours=2)))
    later=start+timedelta(minutes=10)
    pulse(db, [(digest("1"),run(start)),(digest("2"),run(later))])
    initial=store.revision()
    data=batch(reading("a",start.astimezone(timezone.utc),140),
               reading("b",later-timedelta(seconds=1),160),
               reading("c",later,180),reading("aggregate:day",start,90),
               reading("outside",start-timedelta(seconds=1),100),
               dict(type="resting_heart_rate"))
    send=lambda payload: client.post(HEART_PATH,headers=h,json=payload).json()
    assert send(data)["received"]==3
    first,second=db.all_activities()
    assert first["health"]["average_heartrate"]==150
    assert second["health"]["average_heartrate"]==180
    assert first["health"]["sample_count"]==2
    assert "private device" not in str(first)
    revision=store.revision()
    assert revision != initial
    assert send(data)["duplicates"]==3 and revision==store.revision()
    assert send(batch(reading("a",start,130)))["received"]==1
    assert db.all_activities()[0]["health"]["average_heartrate"]==145
    deletion=batch(deletions=[dict(kind="metric",id="healthkit:a")])
    assert send(dict(deletion,device_id="other"))["deleted"]==0
    assert send(deletion)["deleted"]==1 and send(deletion)["deleted"]==0
    assert db.all_activities()[0]["health"]["average_heartrate"]==160
    assert "2 of 2 runs have heart rate" in client.get("/import/phone").text
    assert not store.sessions(completed_only=True)


def test_readings_arrive_first_selection_changes_and_zip_priority(owner):
    client, db, store, csrf = owner
    h=token(client,csrf)
    start=datetime.now(timezone.utc)-timedelta(hours=2)
    data=batch(reading("a",start,120),reading("b",start+timedelta(minutes=8),150))
    assert client.post(HEART_PATH,headers=h,json=data).json()["received"]==2
    pulse(db, [(digest("short"),run(start,300)),(digest("long"),run(start))])
    record,=db.all_activities()
    assert record["health"]["average_heartrate"]==135
    path="/import/phone/select/"+digest("short")
    assert "120 bpm" in client.post(path,data=csrf).text
    assert db.all_activities()[0]["health"]["average_heartrate"]==120
    db.upsert_activity_health([dict(activity_id=record["detail"]["id"],
                                    average_heartrate=133,sources=["Apple Health ZIP"])])
    client.post(HEART_PATH,headers=h,json=batch(reading("c",start,100)))
    assert db.all_activities()[0]["health"]["average_heartrate"]==133


def workout(uid, start, seconds=600, distance=1200, **metadata):
    return dict(id="healthkit:"+uid, activity_type="running", start_at=start.isoformat(),
                end_at=(start+timedelta(seconds=seconds)).isoformat(), duration_seconds=seconds,
                distance_meters=distance, metadata=metadata, source_name="private device")


@pytest.mark.parametrize("order", ["heart-first", "workout-first", "combined"])
def test_initial_healthy_history_and_in_run_coverage(owner, order):
    client, db, store, csrf = owner
    headers = token(client,csrf)
    start = datetime(2026,4,1,10,0,0,125000,tzinfo=timezone.utc)
    readings = batch(reading("a",start,135), reading("b",start+timedelta(seconds=599),155),
                     reading("day",start,60) | {"metadata":{"aggregation":"daily"}})
    workouts = dict(batch(), workouts=[workout("1",start),dict(activity_type="hiking")],
                    timezone="Africa/Casablanca")

    def send(payload):
        r = client.post(HEART_PATH,json=payload,headers=headers)
        assert r.status_code == 200
        return r.json()

    combined = dict(workouts,metrics=readings["metrics"])
    if order=="combined":
        send(combined)
    else:
        first, second = (readings,workouts) if order=="heart-first" else (workouts,readings)
        send(first)
        if order=="heart-first":
            with db.connect() as conn:
                assert conn.execute("SELECT count(*) FROM pending_heart").fetchone()[0]==2
        send(second)
    item, = db.all_activities()
    assert item["health"]["average_heartrate"] == 145 and item["hr_coverage"] == 10
    assert item["detail"]["start_date_local"].endswith("+01:00")
    assert "private device" not in str(item)
    revision = store.revision()
    send(combined)
    assert store.revision()==revision
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM pending_heart").fetchone()[0]==0
        assert all(conn.execute("SELECT last_workout,last_sample FROM heart_pairing").fetchone())
    html = client.get("/import/phone").text
    assert "145 bpm average" in html and "155 peak" in html and "Pulse Commit" not in html
    assert "145 bpm" in client.get("/activities").text
    assert "Peak · 155 bpm" in client.get(f"/activity/{item['detail']['id']}").text


def test_legacy_run_enriched_by_healthy_and_legacy_webhook_disabled(owner):
    client, db, store, csrf = owner
    start=datetime(2026,6,1,12,tzinfo=timezone.utc)
    pulse(db,[(digest("abc"),run(start))])
    identity, = db.activity_ids()
    h=token(client,csrf)
    event=dict(batch(reading("first",start,149)),workouts=[workout(
        "ABC",start,average_heart_rate_bpm="146.5",max_heart_rate_bpm="183",gps="private route")])
    assert client.post(HEART_PATH,headers=h,json=event).status_code==200
    assert db.activity_ids()=={identity}
    item, = db.all_activities()
    assert item["detail"]["average_heartrate"] == 146.5
    assert "private route" not in str(item)
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM phone_runs").fetchone()[0]==1
    assert "Peak · 183 bpm" in client.get(f"/activity/{identity}").text
    assert "5% coverage" in client.get(f"/activity/{identity}").text
    client.cookies.clear()
    assert client.post("/sync/pulse",headers=h,json=event).status_code==401


def test_joined_parts_with_healthy_workout_metadata_then_full_run(owner):
    client, db, store, csrf = owner
    h=token(client,csrf)
    start=datetime(2026,6,1,12,tzinfo=timezone.utc)
    pieces=[workout(str(i),start+timedelta(seconds=i*320),300,600,
                    average_heart_rate_bpm=str(130+10*i),max_heart_rate_bpm=str(140+10*i))
            for i in range(3)]
    for workouts in [pieces,[workout("full",start,940,1950)]]:
        assert client.post(HEART_PATH,headers=h,json=dict(batch(),workouts=workouts)).status_code==200
        item, = db.all_activities()
        assert item["detail"]["_segment_hr"] == dict(avg=140,max=160,percent=95)
    assert item["detail"]["distance"] == 1950
    assert not store.sessions(completed_only=True)


def test_bad_workout_rolls_back_mixed_request_and_disconnect_clears_buffer(owner):
    client, db, store, csrf = owner
    h=token(client,csrf)
    start=datetime(2026,5,1,12,tzinfo=timezone.utc)
    event=batch(reading("sample",start,138))
    broken=dict(event, workouts=[workout("ok",start),workout("bad",start,distance=-1)])
    assert client.post(HEART_PATH,headers=h,json=broken).status_code==422
    assert not db.activity_ids()
    with db.connect() as conn:
        assert not conn.execute("SELECT 1 FROM pending_heart").fetchone()
    client.post(HEART_PATH,headers=h,json=event)
    client.post("/import/phone/heart/disconnect",data=csrf)
    with db.connect() as conn:
        assert not conn.execute("SELECT 1 FROM pending_heart").fetchone()
