import asyncio
import gzip
import json
import re

import httpx
from app.ai import GeminiProvider
from app.auth import hash_password
from app.offline_import import import_strava_zip
from app.plans import plan_state
from test_offline_import import GPX, make_archive
from test_workflow import client_for, form, setup


def test_free_model_override_and_request(tmp_path):
    settings, _, _ = setup(tmp_path, ai_provider="gemini", ai_model="gemini-3.5-flash",
                           gemini_api_key="legacy-test", gemini_free_api_key="dummy-hydrogen-key")
    calls = []
    def respond(request):
        calls.append(request)
        assert request.headers["x-goog-api-key"] == "dummy-hydrogen-key"
        assert request.url.path.endswith("/gemini-4-hydrogen:generateContent")
        config = json.loads(request.content)["generationConfig"]
        assert config["thinkingConfig"]["thinkingLevel"] == "LOW"
        assert config["responseJsonSchema"] and "temperature" not in config
        return httpx.Response(429)
    assert "dummy-hydrogen-key" not in repr(settings)
    assert "legacy-test" not in str(settings.model_dump())
    provider = GeminiProvider(settings, transport=httpx.MockTransport(respond))
    response = asyncio.run(provider._request(settings.ai_model, {}))
    assert response.status_code == 429 and len(calls) == 1
    response = httpx.Response(200, json={"candidates":[{"content":{"parts":[
        {"thought": True, "text":"ignore"}, {"text":"{"}, {"text":"}"}]}}]})
    assert provider.answer_text(response) == "{}"


def test_files_and_zip_same_run_both_orders(tmp_path, monkeypatch):
    client, settings, db, store = client_for(tmp_path, monkeypatch)
    archive = tmp_path / "strava.zip"
    make_archive(archive)
    with client:
        files = [("tracks", ("one.gpx", GPX)), ("tracks", ("same.gpx.gz", gzip.compress(GPX))),
                 ("tracks", ("ride.gpx", GPX.replace(b"running", b"cycling")))]
        assert client.post("/import/runs", files=files).status_code == 403
        result = client.post("/import/runs", files=files, data=form(client, "/import"))
        assert "1 new" in result.text and "1 skipped" in result.text and "1 unreadable" in result.text
        state = plan_state(settings, db)
        identity, = db.activity_ids()
        assert not store.sessions(completed_only=True)
        store.link(state["next_session"]["id"], identity)
        import_strava_zip(archive, settings, db)
        revision = store.revision()
        import_strava_zip(archive, settings, db)
        client.post("/import/runs", files=files, data=form(client, "/import"))
        assert db.activity_ids() == {identity}
        assert revision == store.revision()
        assert store.sessions(completed_only=True)[0]["activity_id"] == identity


def test_zip_first_and_new_run_same_day(tmp_path, monkeypatch):
    client, settings, db, _ = client_for(tmp_path, monkeypatch)
    archive = tmp_path / "strava.zip"
    make_archive(archive)
    import_strava_zip(archive, settings, db)
    with client:
        files = [("tracks", ("old.gpx", GPX)),
                 ("tracks", ("new.gpx", GPX.replace(b"T08:", b"T18:")))]
        result = client.post("/import/runs", files=files, data=form(client, "/import"))
        assert "1 new" in result.text and "1 skipped" in result.text
        assert len(db.activity_ids()) == 2
        assert 987654321 in db.activity_ids()


def test_phone_auth_overlap_corrections_and_revoke(tmp_path, monkeypatch):
    client, settings, db, store = client_for(tmp_path, monkeypatch, auth_enabled=True,
                                            auth_secret_key="test-owner-secret")
    db.create_user("owner", *hash_password("owner-pass"))
    with client:
        url = "/api/apple-health/sync"
        assert client.post(url).status_code == 401
        assert client.post("/import/phone/heart/pair").status_code == 401
        client.post("/login", data={"username":"owner", "password":"owner-pass"})
        assert client.post("/import/phone/heart/pair").status_code == 403
        csrf = form(client, "/import/phone")
        paired = client.post("/import/phone/heart/pair", data=csrf)
        assert "no-store" in paired.headers["cache-control"]
        token = re.search('aria-label="HealthySync token" value="([^"]+)"', paired.text)[1]
        headers = {"Authorization":"Bearer " + token}
        assert token not in client.get("/import/phone").text
        cookies = dict(client.cookies)
        client.cookies.clear()
        assert client.post(url, headers=headers, json={"device_id":"iphone","schema_version":1,"metrics":[],"workouts":[]}).status_code == 200
        assert client.get("/dashboard", headers=headers).status_code == 401
        assert client.post(url, headers=headers, json={}).status_code == 422
        assert client.post(url, headers=headers, content=b"x" * 1048577).status_code == 413
        watch = dict(id="healthkit:watch-uuid", activity_type="running", start_at="2026-04-01T08:00:00Z",
                     end_at="2026-04-01T08:10:00Z", duration_seconds=600, distance_meters=1200,
                     metadata={"average_heart_rate_bpm":"147.0", "max_heart_rate_bpm":"168",
                               "private":"do not store"})
        backup = dict(id="healthkit:backup-uuid", activity_type="running", start_at="2026-04-01T08:00:15Z",
                      end_at="2026-04-01T08:30:15Z", duration_seconds=1800, distance_meters=4000)
        workouts = [watch, {"activity_type":"walking"}]
        event = dict(schema_version=2,device_id="iphone",timezone="Africa/Casablanca",
                     workouts=workouts,metrics=[],deletions=[])
        def send():
            assert client.post(url, headers=headers, json=event).status_code == 200
        send()
        identity, = db.activity_ids()
        assert db.all_activities()[0]["detail"]["average_heartrate"] == 147
        assert not store.sessions(completed_only=True)
        store.link(plan_state(settings, db)["next_session"]["id"], identity)
        workouts.append(backup)
        send()
        assert db.activity_ids() == {identity}
        row = db.all_activities()[0]["detail"]
        assert row["distance"] == 4000 and "average_heartrate" not in row
        assert "do not store" not in str(row)
        revision = store.revision()
        send()
        assert revision == store.revision()
        backup["distance_meters"] = 4100
        send()
        assert revision != store.revision()
        assert store.sessions(completed_only=True)[0]["activity_id"] == identity
        archive = tmp_path / "strava.zip"
        make_archive(archive)
        result = import_strava_zip(archive, settings, db)
        assert result["supplemented"] == 1 and result["activities_imported"] == 0
        assert db.all_activities()[0]["supplement"]["source"] == "strava_samples"
        assert db.activity_ids() == {identity}
        assert db.all_activities()[0]["detail"]["distance"] == 4100
        client.cookies.update(cookies)
        review = client.get("/import/phone")
        assert "147 bpm" in review.text
        path = re.search('action="(/import/phone/select/[^"]+)"', review.text)[1]
        assert client.post(path, data=csrf).status_code == 200
        assert db.all_activities()[0]["detail"]["distance"] == 1200
        backup["distance_meters"] = 4200
        send()
        assert db.all_activities()[0]["detail"]["distance"] == 1200
        assert client.post("/import/phone/heart/disconnect", data=csrf).status_code == 200
        assert client.post(url, headers=headers, json=event).status_code == 401
