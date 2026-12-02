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
    # mac dinh che do Muot: 4x2s - 3 lan cat 3 frame (0.1s) - 3 crossfade 0.3s = 6.8s
    assert abs(j["final_duration"] - 6.8) < 0.15, j["final_duration"]
    assert j["merge"]["mode"] == "smooth"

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


def test_seam_plan_tinh_offset_tu_thoi_luong_that():
    lens, offs, total, x = media.seam_plan([9.8, 10.0, 10.04], 0.3, 0.1)
    assert lens == [9.8, 9.9, 9.94]
    assert offs == [9.5, 19.1]
    assert abs(total - (9.8 + 9.9 + 9.94 - 0.6)) < 1e-6 and x == 0.3
    # clip qua ngan -> xfade tu thu nho, khong vuot nua clip
    _, _, _, x2 = media.seam_plan([0.4, 0.4], 0.3, 0)
    assert x2 < 0.2


def test_ghep_lai_doi_che_do_khong_goi_muse(client):
    client.put("/api/settings", json={"muse": {"provider": "mock", "clips": 3, "clip_seconds": 2},
                                      "vision": {"provider": "none"}})
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")}).json()
    client.post("/api/jobs/%s/start" % j["id"])
    j = _wait(client, j["id"])
    ids = [c["task_id"] for c in j["clips"]]
    smooth_len = j["final_duration"]

    client.put("/api/settings", json={"merge": {"mode": "fast"}})
    r = client.post("/api/jobs/%s/remerge" % j["id"])
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["merge"]["mode"] == "fast" and j["status"] == "done"
    assert abs(j["final_duration"] - 6.0) < 0.15 and j["final_duration"] > smooth_len
    assert [c["task_id"] for c in j["clips"]] == ids

    info = media.probe(jobs.job_dir(j["id"]) / "final.mp4")
    assert (info["width"], info["height"]) == (720, 1280) and info["has_audio"]


def test_ghep_muot_input_lech(tmp_path):
    """Doan khac do phan giai/fps/audio (mono 48k, khong tieng) van ghep duoc, dung profile."""
    import subprocess
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=25:duration=2",
                    "-f", "lavfi", "-i", "sine=sample_rate=48000:duration=2", "-ac", "1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(a)], check=True)
    subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x480:rate=24:duration=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(b)], check=True)
    out = tmp_path / "o.mp4"
    r = media.concat_smooth([a, b], out, xfade=0.3, trim_frames=3)
    info = media.probe(out)
    assert (info["width"], info["height"]) == (720, 1280) and info["has_audio"]
    assert abs(info["duration"] - r["duration"]) < 0.1 and abs(r["duration"] - 3.6) < 0.05


# ---------------------------------------------------------------- chon AI + kiem tra key
from app import providers


def test_tai_model_openai_loc_model_khong_nhin_anh():
    def h(req):
        assert req.url.path == "/v1/models" and req.headers["authorization"] == "Bearer k"
        return httpx.Response(200, json={"data": [{"id": x} for x in
            ["gpt-4o-mini", "gpt-4o", "text-embedding-3-small", "whisper-1", "tts-1", "dall-e-3"]]})
    r = providers.list_vision_models({"provider": "openai", "api_key": "k"}, transport=httpx.MockTransport(h))
    assert r["ok"] and r["models"] == ["gpt-4o", "gpt-4o-mini"]


def test_tai_model_gemini_bo_tien_to_va_openrouter_loc_anh():
    def g(req):
        assert req.url.host == "generativelanguage.googleapis.com"
        return httpx.Response(200, json={"data": [{"id": "models/gemini-2.5-flash"}, {"id": "models/text-embedding-004"}]})
    r = providers.list_vision_models({"provider": "gemini", "api_key": "k"}, transport=httpx.MockTransport(g))
    assert r["models"] == ["gemini-2.5-flash"]

    def o(req):
        return httpx.Response(200, json={"data": [
            {"id": "google/gemini-2.5-flash", "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "deepseek/deepseek-chat", "architecture": {"input_modalities": ["text"]}}]})
    r = providers.list_vision_models({"provider": "openrouter", "api_key": "k"}, transport=httpx.MockTransport(o))
    assert r["models"] == ["google/gemini-2.5-flash"]


def test_tai_model_anthropic_va_key_sai():
    def a(req):
        assert req.url.path == "/v1/models" and req.headers["x-api-key"] == "k"
        return httpx.Response(200, json={"data": [{"id": "claude-haiku-5-5"}]})
    r = providers.list_vision_models({"provider": "anthropic", "api_key": "k"}, transport=httpx.MockTransport(a))
    assert r["models"] == ["claude-haiku-5-5"]
    bad = providers.list_vision_models({"provider": "openai", "api_key": "x"},
                                       transport=httpx.MockTransport(lambda q: httpx.Response(401, json={})))
    assert not bad["ok"] and "không hợp lệ" in bad["message"]


def test_kiem_tra_key_muse():
    ok = providers.test_muse({"provider": "apimart", "api_key": "k"},
                             transport=httpx.MockTransport(lambda q: httpx.Response(404, json={})))
    bad = providers.test_muse({"provider": "apimart", "api_key": "k"},
                              transport=httpx.MockTransport(lambda q: httpx.Response(401, json={})))
    assert ok["ok"] and not bad["ok"]
    assert providers.test_muse({"provider": "mock"})["ok"]


def test_vision_dung_base_url_mac_dinh_theo_nha_cung_cap():
    def h(req):
        assert str(req.url).startswith("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"name":"A","category":"giay"}'}}]})
    r = vision.analyze({"provider": "gemini", "base_url": "", "api_key": "k", "model": "gemini-2.5-flash"},
                       "data:image/jpeg;base64,AA", b"AA", transport=httpx.MockTransport(h))
    assert r["category"] == "giay"


def test_doi_nha_cung_cap_bo_key_cu(client):
    client.put("/api/settings", json={"vision": {"provider": "openai", "api_key": "sk-openai-123456"}})
    assert config.load()["vision"]["api_key"] == "sk-openai-123456"
    # nut Kiem tra voi provider khac, khong dan key -> khong dung key OpenAI
    assert config.resolve_secret("vision", {"provider": "gemini"})["api_key"] == ""
    assert config.resolve_secret("vision", {"provider": "openai", "api_key": "****3456"})["api_key"] == "sk-openai-123456"
    client.put("/api/settings", json={"vision": {"provider": "gemini", "api_key": ""}})
    assert config.load()["vision"]["api_key"] == ""
    client.put("/api/settings", json={"vision": {"provider": "gemini", "api_key": "AIza-gem-999999"}})
    assert config.load()["vision"]["api_key"] == "AIza-gem-999999"
    # Muse: doi apimart <-> mock giu key
    client.put("/api/settings", json={"muse": {"provider": "apimart", "api_key": "muse-key-000111"}})
    client.put("/api/settings", json={"muse": {"provider": "mock"}})
    client.put("/api/settings", json={"muse": {"provider": "apimart"}})
    assert config.load()["muse"]["api_key"] == "muse-key-000111"
    assert client.get("/api/providers").json()["vision"]["gemini"]["key_url"].startswith("https://")


# ---------------------------------------------------------------- do dai video
from app import plan

SMOOTH = {"mode": "smooth", "xfade_sec": 0.3, "trim_frames": 3}
FAST = {"mode": "fast"}


def test_plan_so_clip_theo_do_dai():
    assert plan.clips_for(60, 10, FAST) == 6 and plan.total_for(6, 10, FAST) == 60
    p = plan.plan(60, 10, SMOOTH, 0.0029)
    assert p["clip_count"] == 6 and p["total_sec"] == 58.0        # 60 - 5 cho noi x 0.4s
    assert p["muse_seconds"] == 60 and p["est_cost_usd"] == 0.174
    assert plan.plan(120, 10, SMOOTH)["clip_count"] == 12
    assert plan.plan(300, 10, SMOOTH)["clip_count"] == plan.MAX_CLIPS
    assert plan.plan(15, 10, SMOOTH)["clip_count"] == 2           # 19.6s gan 15 hon 10s
    assert plan.plan(5, 10, SMOOTH)["clip_count"] == 1
    assert plan.plan(60, 8, SMOOTH)["clip_count"] == 8            # 8 x 8 - 7 x 0.4 = 61.2


def test_api_plan_va_doi_do_dai_job(client):
    client.put("/api/settings", json={"muse": {"provider": "mock", "target_sec": 60, "clip_seconds": 10},
                                      "vision": {"provider": "none"}})
    r = client.get("/api/plan", params={"target_sec": 90}).json()
    assert r["clip_count"] == 9 and r["max_sec"] == 300
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")}).json()
    assert j["target_sec"] == 60 and len(j["clips"]) == 6
    assert "Đây là đoạn 6/6" in j["clips"][5]["prompt"]
    j = client.put("/api/jobs/" + j["id"], json={"target_sec": 120}).json()
    assert j["clip_count"] == 12 and len(j["clips"]) == 12
    j = client.put("/api/jobs/" + j["id"], json={"target_sec": 30, "clip_seconds": 5}).json()
    assert j["clip_count"] == plan.clips_for(30, 5, config.load()["merge"]) == 6   # 6x5-5x0.4=28s


def test_chuoi_dai_60s_mock(client):
    """10 clip x 3s (mock) -> kiem tra chuoi dai van noi frame cuoi + ghep dung do dai."""
    client.put("/api/settings", json={"muse": {"provider": "mock", "target_sec": 27, "clip_seconds": 3},
                                      "vision": {"provider": "none"}})
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")}).json()
    n = j["clip_count"]
    assert n == 10
    client.post("/api/jobs/%s/start" % j["id"])
    j = _wait(client, j["id"], timeout=300)
    assert j["status"] == "done", j["error"]
    assert abs(j["final_duration"] - plan.total_for(n, 3, config.load()["merge"])) < 0.15
    tasks = muse.MockMuseClient._tasks
    d = jobs.job_dir(j["id"])
    for c in j["clips"][1:]:
        prev = media.to_data_uri(d / ("frame_%02d.jpg" % (c["index"] - 1)))
        assert tasks[c["task_id"]]["images"][0] == prev   # dung frame cuoi clip truoc


def test_key_dan_kem_khoang_trang_xuong_dong(client):
    client.put("/api/settings", json={"vision": {"provider": "anthropic", "api_key": "  sk-ant-api03-abc123XYZ\n"}})
    assert config.load()["vision"]["api_key"] == "sk-ant-api03-abc123XYZ"
    client.put("/api/settings", json={"muse": {"api_key": "Bearer  muse-key-777888 "}})
    assert config.load()["muse"]["api_key"] == "muse-key-777888"
    assert config.resolve_secret("vision", {"provider": "anthropic", "api_key": "\tsk-ant-api03-new\r\n"})["api_key"] == "sk-ant-api03-new"

    seen = {}
    def h(req):
        seen["k"] = req.headers["x-api-key"]
        return httpx.Response(401, json={})
    r = providers.list_vision_models({"provider": "anthropic", "api_key": "sk-ant-api03-x"}, transport=httpx.MockTransport(h))
    assert not r["ok"] and "sk-ant-api03-" in r["message"]
    r = providers.list_vision_models({"provider": "anthropic", "api_key": "sk-ant-oat01-x"})
    assert not r["ok"] and "token đăng nhập" in r["message"]


def test_401_hien_loi_goc_cua_nha_cung_cap():
    def h(req):
        return httpx.Response(401, json={"error": {"message": "Incorrect API key provided: sk-proj-****abcd."}})
    r = providers.list_vision_models({"provider": "openai", "api_key": "sk-proj-1234567890abcd"},
                                     transport=httpx.MockTransport(h))
    assert "Incorrect API key provided" in r["message"] and "22 ký tự" in r["message"] and "sk-proj…abcd" in r["message"]


# ---------------------------------------------------------------- Responses API (relay chi nhan /responses)
DISABLED = {"error": {"code": "chat_completions_disabled",
                      "message": "本站已停用 /v1/chat/completions 接口，请改用 /v1/responses（Responses API）",
                      "type": "invalid_request_error"}}
JSON_OUT = '{"name":"Túi da mini","category":"tui-xach","details":"da nâu, khóa vàng","confidence":0.9}'


def _sse(text):
    half = len(text) // 2
    evs = [{"type": "response.created", "response": {"id": "r1"}},
           {"type": "response.output_text.delta", "delta": text[:half]},
           {"type": "response.output_text.delta", "delta": text[half:]},
           {"type": "response.completed", "response": {"output": [{"type": "message", "content": [
               {"type": "output_text", "text": text}]}]}}]
    return "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e, ensure_ascii=False)) for e in evs)


def test_tu_chuyen_sang_responses_khi_relay_tat_chat():
    calls = []

    def h(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/chat/completions"):
            return httpx.Response(400, json=DISABLED)
        body = json.loads(req.content)
        assert req.url.path == "/v1/responses" and body["stream"] is True
        content = body["input"][0]["content"]
        assert content[1] == {"type": "input_image", "image_url": "data:image/jpeg;base64,AA"}
        return httpx.Response(200, text=_sse(JSON_OUT), headers={"content-type": "text/event-stream"})

    meta = {}
    cfg = {"provider": "custom", "base_url": "https://relay.example/v1", "api_key": "sk-823d", "model": "gpt-5"}
    r = vision.analyze(cfg, "data:image/jpeg;base64,AA", b"AA", transport=httpx.MockTransport(h), meta=meta)
    assert r["category"] == "tui-xach" and r["details"] == "da nâu, khóa vàng"
    assert calls == ["/v1/chat/completions", "/v1/responses"] and meta == {"api_style": "responses"}

    # da biet la responses -> goi thang, khong thu chat nua
    calls.clear()
    vision.analyze(dict(cfg, api_style="responses"), "data:image/jpeg;base64,AA", b"AA",
                   transport=httpx.MockTransport(h))
    assert calls == ["/v1/responses"]


def test_responses_khong_stream_va_che_do_chat_bao_loi_ro():
    def h(req):
        if req.url.path.endswith("/chat/completions"):
            return httpx.Response(400, json=DISABLED)
        return httpx.Response(200, json={"output": [{"type": "message", "content": [
            {"type": "output_text", "text": JSON_OUT}]}]})
    cfg = {"provider": "custom", "base_url": "https://relay.example/v1", "api_key": "k", "model": "m"}
    r = vision.analyze(dict(cfg, api_style="responses"), "data:image/jpeg;base64,AA", b"AA",
                       transport=httpx.MockTransport(h))
    assert r["name"] == "Túi da mini"
    with pytest.raises(vision.VisionError, match="chỉ nhận /responses"):
        vision.analyze(dict(cfg, api_style="chat"), "data:image/jpeg;base64,AA", b"AA",
                       transport=httpx.MockTransport(h))


def test_job_nho_kieu_responses(client, monkeypatch):
    def fake(cfg, uri, raw, hint="", transport=None, meta=None):
        if meta is not None:
            meta["api_style"] = "responses"
        return vision.normalize({"name": "A", "category": "giay"})
    monkeypatch.setattr(vision, "analyze", fake)
    client.put("/api/settings", json={"vision": {"provider": "custom", "base_url": "https://relay.example/v1",
                                                 "api_key": "sk-x-123456789"}})
    assert config.load()["vision"]["api_style"] == "auto"
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")},
                    data={"analyze": "true"}).json()
    assert j["product"]["category"] == "giay"
    assert config.load()["vision"]["api_style"] == "responses"
    # doi nha cung cap -> ve auto
    client.put("/api/settings", json={"vision": {"provider": "gemini", "api_key": "AIza-123456789"}})
    assert config.load()["vision"]["api_style"] == "auto"



def test_tu_nhap_san_pham_khong_goi_ai(client, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("khong duoc goi AI")
    monkeypatch.setattr(vision, "analyze", boom)
    # ke ca khi da cai key AI, mac dinh van khong goi
    client.put("/api/settings", json={"vision": {"provider": "openai", "api_key": "sk-test-123456789"}})
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")}, data={
        "name": "Giày sneaker nữ đế cao 5cm", "category": "giay", "shop": "Sneaker House",
        "details": "da trắng, đế xám"}).json()
    assert j["error"] is None and j["analysis"] is None
    assert j["product"]["category"] == "giay" and j["product"]["name"] == "Giày sneaker nữ đế cao 5cm"
    p1 = j["clips"][0]["prompt"]
    assert 'chiếc giày "Giày sneaker nữ đế cao 5cm", shop Sneaker House' in p1
    assert "Đặc điểm nhận diện theo ảnh thật: da trắng, đế xám." in p1
    assert pov_prompt_lens("giay") in p1
    # danh muc la / bo trong -> khoi "khac", ten mac dinh
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")},
                    data={"category": "xe-may"}).json()
    assert j["product"]["category"] == "khac" and j["product"]["name"] == "Sản phẩm"


def test_mac_dinh_moi_khong_dung_ai():
    assert config.DEFAULTS["vision"]["provider"] == "none"


def pov_prompt_lens(cat):
    from app import pov_prompt
    return pov_prompt.CATEGORIES[cat]["lens"]


# ---------------------------------------------------------------- ghep: anh bia nhung + chuoi du phong
def _clip_with_cover(path, tmp_path):
    import subprocess
    raw, cover = tmp_path / "raw.mp4", tmp_path / "cover.jpg"
    subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=30:duration=2",
                    "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(raw)], check=True)
    Image.new("RGB", (300, 300), (9, 9, 9)).save(cover)
    # anh bia la stream video DAU TIEN -> [0:v] cu se chon nham
    subprocess.run([media.FFMPEG, "-v", "error", "-y", "-i", str(cover), "-i", str(raw),
                    "-map", "0", "-map", "1", "-c", "copy", "-disposition:v:0", "attached_pic", str(path)], check=True)
    return path


def test_ghep_bo_qua_anh_bia(tmp_path):
    a = _clip_with_cover(tmp_path / "a.mp4", tmp_path)
    info = media.probe(a)
    assert (info["width"], info["height"]) == (720, 1280) and info["vduration"] > 1.5
    r = media.concat_smooth([a, a], tmp_path / "o.mp4", xfade=0.3, trim_frames=3)
    o = media.probe(tmp_path / "o.mp4")
    assert abs(o["duration"] - r["duration"]) < 0.15 and abs(r["duration"] - 3.6) < 0.1
    media.normalize_clip(a, tmp_path / "n.mp4")
    assert media.probe(tmp_path / "n.mp4")["width"] == 720


def test_ghep_muot_loi_thi_du_phong(client, monkeypatch):
    client.put("/api/settings", json={"muse": {"provider": "mock", "clips": 2, "clip_seconds": 2}})
    j = client.post("/api/jobs", files={"image": ("a.png", _png(), "image/png")}).json()
    client.post("/api/jobs/%s/start" % j["id"])
    j = _wait(client, j["id"])
    assert j["status"] == "done"

    real = media.concat_smooth
    calls = {"n": 0}

    def flaky(*a, **k):          # lan 1 loi, lan 2 (sau chuan hoa) chay that
        calls["n"] += 1
        if calls["n"] == 1:
            raise media.MediaError("ffmpeg lỗi: Error reinitializing filters!", log="FULL LOG 1")
        return real(*a, **k)
    monkeypatch.setattr(media, "concat_smooth", flaky)
    j = client.post("/api/jobs/%s/remerge" % j["id"]).json()
    assert j["status"] == "done" and j["merge"]["mode"] == "smooth" and "chuẩn hóa" in j["merge"]["note"]
    d = jobs.job_dir(j["id"])
    assert "FULL LOG 1" in (d / "merge_error.log").read_text(encoding="utf-8")

    def always_bad(*a, **k):
        raise media.MediaError("ffmpeg lỗi: hỏng", log="FULL LOG X")
    monkeypatch.setattr(media, "concat_smooth", always_bad)
    j = client.post("/api/jobs/%s/remerge" % j["id"]).json()
    assert j["status"] == "done" and j["merge"]["mode"] == "fast" and "ghép nhanh" in j["step"]
    assert media.probe(d / "final.mp4")["has_video"]


def test_filtergraph_dat_fps_sau_setpts(tmp_path, monkeypatch):
    """ffmpeg 7.x: setpts lam mat frame_rate -> xfade loi. Moi nhanh video phai co fps SAU setpts."""
    seen = {}
    real_run = media._run

    def spy(cmd, timeout=600):
        if "-filter_complex" in cmd:
            seen["fc"] = cmd[cmd.index("-filter_complex") + 1]
        return real_run(cmd, timeout)
    monkeypatch.setattr(media, "_run", spy)
    import subprocess
    a = tmp_path / "a.mp4"
    subprocess.run([media.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=30:duration=2",
                    "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(a)], check=True)
    media.concat_smooth([a, a, a], tmp_path / "o.mp4")
    branches = [b for b in seen["fc"].split(";") if "setpts=PTS-STARTPTS" in b and "[v" in b]
    assert len(branches) == 3
    assert all(b.split("setpts=PTS-STARTPTS", 1)[1].startswith(",fps=30") for b in branches)
