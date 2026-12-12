import re
from datetime import datetime, timedelta, timezone

import pytest

from app.auth import hash_password
from app.heart_sync import HEART_PATH, ingest
from app.phone import digest, save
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
        conn.execute("INSERT OR IGNORE INTO phone_pairing(id,token_hash) VALUES(1,?)",(digest("pulse"),))
    save(db,digest("pulse"),records)


def test_pairing_is_separate_and_upload_only(owner):
    client, db, store, csrf = owner
    assert client.post("/import/phone/heart/pair").status_code == 403
    assert client.post(HEART_PATH,json=batch()).status_code == 401
    old = token(client,csrf)
    headers = token(client,csrf)
    assert client.post(HEART_PATH,json=batch(),headers=old).status_code == 401
    assert client.post("/sync/pulse",headers=headers,json={}).status_code == 401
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
