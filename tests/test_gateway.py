# -*- coding: utf-8 -*-
"""Test nhanh 'gateway' (muse.exe tu host) bang httpx.MockTransport — khong goi mang that."""
import json

import httpx
import pytest

from app import config, gateway, muse, providers


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.delenv("MUSE_GATEWAY_URL", raising=False)
    monkeypatch.delenv("MUSE_API_KEY", raising=False)
    monkeypatch.delenv("MUSE_APP_KEY", raising=False)
    # mac dinh coi nhu chay ngoai container; test nao can thi bat lai bang POV_IN_DOCKER=1
    monkeypatch.setenv("POV_IN_DOCKER", "0")
    return tmp_path


def _cfg(**kw):
    c = {
        "provider": "gateway",
        "base_url": "http://127.0.0.1:8080",
        "api_key": "mk_admin_test",
        "app_key": "",
        "clip_seconds": 8,
        "aspect_ratio": "9:16",
        "poll_interval_sec": 2,
        "poll_timeout_sec": 60,
    }
    c.update(kw)
    return c


class Recorder(object):
    def __init__(self):
        self.calls = []

    def handler(self, request):
        self.calls.append((request.method, request.url.path,
                           json.loads(request.content or b"{}") if request.content else None,
                           dict(request.headers)))
        p = request.url.path
        if p == "/api/admin/keys":
            return httpx.Response(200, json={"secret": "mk_live_minted"})
        if p == "/api/admin/accounts" and request.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "a1", "name": "acc1", "status": "active"},
                {"id": "a2", "name": "acc2", "status": "expired"},
            ]})
        if p == "/api/admin/accounts" and request.method == "POST":
            return httpx.Response(200, json={"id": "a3", "name": "acc3"})
        if p.endswith("/renew"):
            return httpx.Response(200, json={"ok": True})
        if p == "/v1/videos/generations":
            return httpx.Response(200, json={"id": "job-1"})
        if p.startswith("/v1/jobs/"):
            if p.endswith("pov-video-factory-check"):
                return httpx.Response(404, json={"error": {"message": "job not found"}})
            return httpx.Response(200, json={
                "status": "succeeded",
                "progress": "45%",
                "output": {"url": "/files/job-1.mp4"},
            })
        return httpx.Response(404, json={"error": {"message": "no route"}})


# ------------------------------------------------------------------ create / job
def test_create_sends_reference_image_and_duration(data_dir):
    rec = Recorder()
    c = gateway.GatewayClient(_cfg(), transport=httpx.MockTransport(rec.handler))
    tid = c.create("prompt abc", ["data:image/jpeg;base64,AAA", "data:image/jpeg;base64,BBB"])
    assert tid == "job-1"

    # admin key -> tu tao app key 1 lan, roi /v1 dung key do
    assert ("POST", "/api/admin/keys") == (rec.calls[0][0], rec.calls[0][1])

    method, path, body, headers = rec.calls[-1]
    assert (method, path) == ("POST", "/v1/videos/generations")
    assert body["prompt"] == "prompt abc"
    assert body["duration"] == 8
    assert body["aspect_ratio"] == "9:16"
    assert body["reference_image"].startswith("data:image/jpeg;base64,AAA")
    assert "reference_images" not in body          # mac dinh tat
    assert headers["authorization"] == "Bearer mk_live_minted"


def test_app_key_is_reused_and_saved(data_dir):
    rec = Recorder()
    c = gateway.GatewayClient(_cfg(), transport=httpx.MockTransport(rec.handler))
    c.create("a", [])
    c.create("b", [])
    minted = [x for x in rec.calls if x[1] == "/api/admin/keys"]
    assert len(minted) == 1
    saved = json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved["muse"]["app_key"] == "mk_live_minted"


def test_status_maps_succeeded_and_progress():
    rec = Recorder()
    c = gateway.GatewayClient(_cfg(app_key="mk_live_x"), transport=httpx.MockTransport(rec.handler))
    s = c.status("job-1")
    assert s["status"] == "completed"
    assert s["url"] == "/files/job-1.mp4"
    assert s["progress"] == 45
    assert s["detail"] == "succeeded"


def test_wait_returns_completed():
    rec = Recorder()
    c = gateway.GatewayClient(_cfg(app_key="mk_live_x"), transport=httpx.MockTransport(rec.handler))
    ticks = []
    s = c.wait("job-1", on_tick=ticks.append)
    assert s["status"] == "completed"
    assert ticks and ticks[0]["progress"] == 45


def test_make_client_uses_gateway_and_raises_MuseError():
    client = muse.make_client(_cfg(app_key="mk_live_x"))
    assert isinstance(client, gateway.GatewayClient)
    assert issubclass(gateway.GatewayError, RuntimeError)
    assert client.error is muse.MuseError


def test_gateway_error_on_401_is_MuseError():
    def h(request):
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    c = gateway.GatewayClient(_cfg(api_key="", app_key="mk_live_bad"),
                             transport=httpx.MockTransport(h), error_cls=muse.MuseError)
    with pytest.raises(muse.MuseError) as e:
        c.create("x", [])
    assert "bad key" in str(e.value)


def test_base_url_falls_back_when_still_apimart():
    c = gateway.GatewayClient(_cfg(base_url="https://api.apimart.ai", app_key="mk_live_x"))
    assert c.base == gateway.DEFAULT_BASE


# ------------------------------------------------------------------ cookie / account
def test_cookie_needs_hatch_sess():
    rec = Recorder()
    c = gateway.GatewayClient(_cfg(), transport=httpx.MockTransport(rec.handler))
    with pytest.raises(gateway.GatewayError) as e:
        c.add_account("acc1", "datr=1; sb=2")
    assert "hatch_sess" in str(e.value)


def test_add_account_strips_prefix_and_sends_credential():
    rec = Recorder()
    c = gateway.GatewayClient(_cfg(), transport=httpx.MockTransport(rec.handler))
    c.add_account("acc1", "Cookie: datr=1; sb=2;\n hatch_sess=xyz ")
    body = rec.calls[-1][2]
    assert body["name"] == "acc1"
    assert body["credential"] == "datr=1; sb=2; hatch_sess=xyz"
    assert "\n" not in body["credential"]


def test_clean_cookie_quotes():
    assert gateway.clean_cookie('"sb=1; hatch_sess=2"') == "sb=1; hatch_sess=2"


# ------------------------------------------------------------------ doctor
def test_doctor_reports_live_accounts():
    rec = Recorder()
    r = providers.test_muse(_cfg(), transport=httpx.MockTransport(rec.handler))
    assert r["ok"] is True
    assert "1/2" in r["message"]
    assert [a["live"] for a in r["accounts"]] == [True, False]


def test_doctor_rejects_wrong_admin_key():
    def h(request):
        return httpx.Response(401, json={"error": {"message": "invalid admin key"}})

    r = providers.test_muse(_cfg(), transport=httpx.MockTransport(h))
    assert r["ok"] is False
    assert "invalid admin key" in r["message"] or "gateway" in r["message"].lower()


def test_doctor_connect_error_message():
    def h(request):
        raise httpx.ConnectError("refused", request=request)

    r = providers.test_muse(_cfg(), transport=httpx.MockTransport(h))
    assert r["ok"] is False
    assert "Không kết nối được gateway" in r["message"]
    assert "muse.exe" in r["message"]


# ------------------------------------------------------------------ config
def test_switch_to_gateway_fixes_base_url_and_drops_app_key(data_dir):
    config.save({"muse": {"provider": "apimart", "api_key": "apikey-apimart"}})
    s = config.save({"muse": {"provider": "gateway", "api_key": "mk_admin_new"}})
    assert s["muse"]["provider"] == "gateway"
    assert s["muse"]["api_key"] == "mk_admin_new"
    assert "apimart" not in s["muse"]["base_url"]
    assert s["muse"]["app_key"] == ""
    # key cu cua APIMart khong bi mang sang gateway
    assert config.load()["muse"]["api_key"] == "mk_admin_new"


def test_app_key_is_secret_in_public_settings(data_dir):
    config.save({"muse": {"provider": "gateway", "api_key": "mk_admin_1", "app_key": "mk_live_secret123"}})
    pub = config.public()
    assert pub["muse"]["app_key"] == "****t123"
    assert pub["muse"]["app_key_set"] is True


def test_gateway_preset_exposed_to_ui():
    p = providers.public_presets()["muse"]
    assert "gateway" in p
    # de trong: app chay Docker khong duoc mac dinh 127.0.0.1 (do la chinh container)
    assert p["gateway"]["base_url"] == ""
    assert "Tailscale" in p["gateway"]["base_placeholder"]


# ------------------------------------------------------------------ loopback trong container
def test_in_docker_honours_env_override(monkeypatch):
    monkeypatch.setenv("POV_IN_DOCKER", "1")
    assert gateway.in_docker() is True
    monkeypatch.setenv("POV_IN_DOCKER", "0")
    assert gateway.in_docker() is False


@pytest.mark.parametrize("url,expected", [
    ("http://127.0.0.1:8080", True),
    ("http://localhost:8080", True),
    ("http://0.0.0.0:8080", True),
    ("https://[::1]:8080", True),
    ("http://100.101.102.103:8080", False),
    ("https://may-win.tailnet.ts.net", False),
    ("http://192.168.1.20:8080", False),
])
def test_is_loopback(url, expected):
    assert gateway.is_loopback(url) is expected


def test_empty_base_in_docker_asks_for_tailscale(data_dir, monkeypatch):
    monkeypatch.setenv("POV_IN_DOCKER", "1")
    rec = Recorder()
    r = providers.test_muse(_cfg(base_url=""), transport=httpx.MockTransport(rec.handler))
    assert r["ok"] is False
    assert "Tailscale" in r["message"]
    assert r.get("fix") == "tailscale"
    assert rec.calls == []  # chan truoc khi goi mang, khong timeout 15s


def test_loopback_base_in_docker_warns_before_request(data_dir, monkeypatch):
    monkeypatch.setenv("POV_IN_DOCKER", "1")
    rec = Recorder()
    r = providers.test_muse(_cfg(), transport=httpx.MockTransport(rec.handler))
    assert r["ok"] is False
    assert "chính container" in r["message"]
    assert "Tailscale" in r["message"]
    assert rec.calls == []


def test_tailscale_base_is_used_and_reported(data_dir, monkeypatch):
    monkeypatch.setenv("POV_IN_DOCKER", "1")
    rec = Recorder()
    seen = []

    def h(request):
        seen.append(str(request.url))
        return rec.handler(request)

    cfg = _cfg(base_url="http://100.101.102.103:8080")
    r = providers.test_muse(cfg, transport=httpx.MockTransport(h))
    assert r["ok"] is True
    assert r["base"] == "http://100.101.102.103:8080"
    assert seen and all(u.startswith("http://100.101.102.103:8080") for u in seen)


def test_gateway_url_env_wins_over_ui(data_dir, monkeypatch):
    monkeypatch.setenv("POV_IN_DOCKER", "1")
    monkeypatch.setenv("MUSE_GATEWAY_URL", "https://may-win.tailnet.ts.net")
    rec = Recorder()
    cfg = _cfg(base_url="")  # UI de trong, .env quyet dinh
    r = providers.test_muse(cfg, transport=httpx.MockTransport(rec.handler))
    assert r["ok"] is True
    assert r["base"] == "https://may-win.tailnet.ts.net"


def test_connect_error_in_docker_mentions_tailscale(data_dir, monkeypatch):
    monkeypatch.setenv("POV_IN_DOCKER", "1")

    def h(request):
        raise httpx.ConnectError("refused", request=request)

    r = providers.test_muse(_cfg(base_url="http://100.101.102.103:8080"), transport=httpx.MockTransport(h))
    assert r["ok"] is False
    assert "Tailscale" in r["message"]
