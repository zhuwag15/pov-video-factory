# -*- coding: utf-8 -*-
"""Test API + pipeline (Muse mock bang ffmpeg) + parse phan hoi Muse/AI that bang MockTransport."""
import io
import json
import time

import httpx
import pytest
from PIL import Image

from app import config, jobs, media, muse, vision


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(config, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


def _png(w=600, h=600, color=(200, 80, 40)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def _wait(c, job_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        j = c.get("/api/jobs/%s" % job_id).json()
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.5)
    raise AssertionError("job khong xong")


def test_settings_mask_va_giu_key(client):
    r = client.put("/api/settings", json={"muse": {"api_key": "sk-abcdef123456", "clips": 4}})
    assert r.json()["muse"]["api_key"] == "****3456"
    # gui lai dang mask / rong -> giu key cu
    client.put("/api/settings", json={"muse": {"api_key": "****3456"}})
    client.put("/api/settings", json={"muse": {"api_key": ""}})
    assert config.load()["muse"]["api_key"] == "sk-abcdef123456"
    assert "sk-abcdef" not in client.get("/api/settings").text


def test_end_to_end_mock_4_clip(client):
    client.put("/api/settings", json={
        "muse": {"provider": "mock", "clips": 4, "clip_seconds": 2},
        "vision": {"provider": "none"},
    })
    r = client.post("/api/jobs", files={"image": ("sp.png", _png(), "image/png")},
                    data={"hint": "Túi xách da mini"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert len(j["clips"]) == 4
    assert "Đây là đoạn 2/4" in j["clips"][1]["prompt"]
    assert jobs.REF_ORDER_NOTE in j["clips"][1]["prompt"]

    # sua san pham -> prompt tao lai
    j = client.put("/api/jobs/" + j["id"], json={
        "product": {"name": "Túi xách da mini", "category": "tui-xach"}, "regenerate": True}).json()
    assert "chiếc túi" in j["clips"][0]["prompt"]

    client.post("/api/jobs/%s/start" % j["id"])
    j = _wait(client, j["id"])
    assert j["status"] == "done", j["error"]
    assert all(c["status"] == "done" for c in j["clips"])
    assert 7.5 <= j["final_duration"] <= 8.6

    d = jobs.job_dir(j["id"])
    info = media.probe(d / "final.mp4")
    assert (info["width"], info["height"]) == (720, 1280) and info["has_audio"]

    # clip 2..4 nhan [frame cuoi clip truoc, anh san pham]
    tasks = muse.MockMuseClient._tasks
    for c in j["clips"][1:]:
        imgs = tasks[c["task_id"]]["images"]
        assert len(imgs) == 2
        assert imgs[0] != imgs[1]
    assert len(tasks[j["clips"][0]["task_id"]]["images"]) == 1

    # tai file
    r = client.get("/api/jobs/%s/files/final.mp4?download=1" % j["id"])
    assert r.status_code == 200 and len(r.content) > 1000
    assert client.get("/api/jobs/%s/files/job.json" % j["id"]).status_code == 400
    assert client.get("/api/jobs/%s/files/..%%2Fsettings.json" % j["id"]).status_code in (400, 404)


def test_sua_prompt_giua_chuoi_chi_lam_lai_tu_do(client):
    client.put("/api/settings", json={"muse": {"provider": "mock", "clips": 3, "clip_seconds": 2},
                                      "vision": {"provider": "none"}})
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")}).json()
    client.post("/api/jobs/%s/start" % j["id"])
    j = _wait(client, j["id"])
    ids = [c["task_id"] for c in j["clips"]]
    prompts = [c["prompt"] for c in j["clips"]]
    prompts[1] = prompts[1] + " Thêm chi tiết."
    j = client.put("/api/jobs/" + j["id"], json={"prompts": prompts}).json()
    assert [c["status"] for c in j["clips"]] == ["done", "pending", "pending"]
    assert j["final"] is None
    client.post("/api/jobs/%s/start" % j["id"])
    j = _wait(client, j["id"])
    assert j["status"] == "done"
    assert j["clips"][0]["task_id"] == ids[0]          # clip 1 khong bi tao lai
    assert j["clips"][1]["task_id"] != ids[1]


def test_anh_hong_bi_tu_choi(client):
    r = client.post("/api/jobs", files={"image": ("x.png", b"not an image", "image/png")},
                    data={"analyze": "false"})
    assert r.status_code == 400


def test_basic_auth(client, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "APP_PASSWORD", "secret")
    assert client.get("/api/settings").status_code == 401
    assert client.get("/api/settings", auth=("admin", "secret")).status_code == 200
    assert client.get("/healthz").status_code == 200


def test_fit_9x16(tmp_path):
    src = tmp_path / "w.png"
    src.write_bytes(_png(1600, 900))
    media.fit_9x16(src, tmp_path / "o.jpg")
    assert Image.open(tmp_path / "o.jpg").size == (720, 1280)


# ---------------------------------------------------------------- Muse that (gia lap HTTP)
def test_muse_client_parse_apimart():
    seen = {}

    def handler(req):
        if req.method == "POST":
            seen["body"] = json.loads(req.content)
            seen["auth"] = req.headers["authorization"]
            seen["idem"] = req.headers.get("idempotency-key")
            return httpx.Response(200, json={"code": 200, "data": [{"status": "submitted", "task_id": "task_01ABC"}]})
        seen.setdefault("polls", 0)
        seen["polls"] += 1
        if seen["polls"] < 2:
            return httpx.Response(200, json={"data": {"status": "processing", "progress": 40}})
        return httpx.Response(200, json={"data": {"status": "completed", "result": {
            "videos": [{"url": ["https://cdn.example/v.mp4"]}]}}})

    cfg = dict(config.DEFAULTS["muse"], api_key="k-123", poll_interval_sec=0)
    cfg["poll_interval_sec"] = 0
    c = muse.MuseClient(cfg, transport=httpx.MockTransport(handler))
    tid = c.create("prompt test", ["data:image/jpeg;base64,AAAA"], idempotency_key="job-1")
    assert tid == "task_01ABC"
    b = seen["body"]
    assert b["model"] == "muse-video-ext" and b["duration"] == 10 and b["aspect_ratio"] == "9:16"
    assert b["image_urls"] == ["data:image/jpeg;base64,AAAA"]
    assert seen["auth"] == "Bearer k-123" and seen["idem"] == "job-1"
    ticks = []
    res = c.wait(tid, on_tick=ticks.append)
    assert res["url"] == "https://cdn.example/v.mp4"
    assert ticks[0]["progress"] == 40


def test_muse_client_bao_loi():
    def handler(req):
        if req.method == "POST":
            return httpx.Response(200, json={"data": [{"task_id": "t1"}]})
        return httpx.Response(200, json={"data": {"status": "failed", "error": {"message": "nội dung bị chặn"}}})
    cfg = dict(config.DEFAULTS["muse"], api_key="k", poll_interval_sec=0)
    c = muse.MuseClient(cfg, transport=httpx.MockTransport(handler))
    with pytest.raises(muse.MuseError, match="nội dung bị chặn"):
        c.wait(c.create("p", []))

    def bad(req):
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})
    c = muse.MuseClient(cfg, transport=httpx.MockTransport(bad))
    with pytest.raises(muse.MuseError, match="invalid api key"):
        c.create("p", [])


def test_muse_can_key():
    with pytest.raises(muse.MuseError):
        muse.MuseClient(dict(config.DEFAULTS["muse"], api_key=""))


# ---------------------------------------------------------------- AI nhan dien (gia lap HTTP)
def test_vision_openai_parse():
    def handler(req):
        body = json.loads(req.content)
        assert body["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg")
        return httpx.Response(200, json={"choices": [{"message": {"content":
            '```json\n{"name":"Đồng hồ nữ dây lưới","category":"dong-ho","details":"mặt tròn vàng hồng",'
            '"outfit":"sơ mi trắng","nails":"sơn nude","confidence":0.93}\n```'}}]})
    cfg = {"provider": "openai", "base_url": "https://x/v1", "api_key": "k", "model": "m"}
    r = vision.analyze(cfg, "data:image/jpeg;base64,AA", b"AA", transport=httpx.MockTransport(handler))
    assert r["category"] == "dong-ho" and r["confidence"] == 0.93 and r["details"] == "mặt tròn vàng hồng"


def test_vision_anthropic_va_category_la():
    def handler(req):
        assert req.url.path == "/v1/messages" and req.headers["x-api-key"] == "k"
        return httpx.Response(200, json={"content": [{"type": "text",
            "text": '{"name":"Nồi chiên","category":"gia-dung","confidence":"0.8"}'}]})
    cfg = {"provider": "anthropic", "base_url": "https://api.anthropic.com", "api_key": "k", "model": "m"}
    r = vision.analyze(cfg, "", b"AA", transport=httpx.MockTransport(handler))
    assert r["category"] == "khac" and r["confidence"] == 0.8
