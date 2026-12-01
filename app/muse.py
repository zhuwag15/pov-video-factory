# -*- coding: utf-8 -*-
"""
Client cho Muse Video. Co 2 duong, cung 1 interface (create / wait / download):

  1) "apimart"  -> APIMart (ben thu 3 giu account muse cua ho, tra tien theo clip)
       POST {base}/v1/videos/generations   -> data[0].task_id
       GET  {base}/v1/tasks/{task_id}      -> data.status, data.result.videos[0].url[0]

  2) "gateway"  -> muse.exe tu host (dung cookie hatch_sess cua ban) - xem app/gateway.py
       POST {base}/v1/videos/generations   -> id
       GET  {base}/v1/jobs/{id}            -> status, output.url

Ket qua APIMart chi luu 72 gio -> tai ve ngay khi xong.
"""
import time
import uuid
from pathlib import Path

import httpx

from . import media


class MuseError(RuntimeError):
    pass


def _dig(obj, *path):
    for k in path:
        if isinstance(obj, list):
            if not obj or not isinstance(k, int) or k >= len(obj):
                return None
            obj = obj[k]
        elif isinstance(obj, dict):
            obj = obj.get(k)
        else:
            return None
    return obj


def _err_text(r):
    try:
        j = r.json()
        msg = _dig(j, "error", "message") or _dig(j, "data", "error", "message") or j.get("message")
        if msg:
            return "HTTP %d: %s" % (r.status_code, msg)
    except ValueError:
        pass
    return "HTTP %d: %s" % (r.status_code, r.text[:300])


class MuseClient(object):
    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        if not cfg.get("api_key"):
            raise MuseError("Chưa nhập Muse API key (vào Cài đặt).")
        self.base = cfg.get("base_url", "https://api.apimart.ai").rstrip("/")
        from .config import clean_key
        self.http = httpx.Client(
            timeout=httpx.Timeout(120, connect=20),
            headers={"Authorization": "Bearer %s" % clean_key(cfg["api_key"])},
            transport=transport,
        )

    def create(self, prompt, image_uris, idempotency_key=None):
        body = {
            "model": self.cfg.get("model") or "muse-video-ext",
            "prompt": prompt,
            "n": 1,
            "duration": int(self.cfg.get("clip_seconds") or 10),
            "resolution": self.cfg.get("resolution") or "720p",
        }
        if self.cfg.get("aspect_ratio") and self.cfg["aspect_ratio"] != "auto":
            body["aspect_ratio"] = self.cfg["aspect_ratio"]
        if image_uris:
            body["image_urls"] = list(image_uris)[:9]
        headers = {"Idempotency-Key": idempotency_key or str(uuid.uuid4())}
        last = None
        for attempt in range(3):
            try:
                r = self.http.post(self.base + "/v1/videos/generations", json=body, headers=headers)
            except httpx.HTTPError as e:  # mat ket noi -> thu lai voi CUNG idempotency key
                last = "Lỗi mạng: %s" % e
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code >= 500 or r.status_code == 429:
                last = _err_text(r)
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise MuseError(_err_text(r))
            j = r.json()
            tid = (_dig(j, "data", 0, "task_id") or _dig(j, "data", "task_id")
                   or _dig(j, "task_id") or _dig(j, "data", 0, "id"))
            if not tid:
                raise MuseError("Muse không trả task_id: %s" % str(j)[:300])
            return str(tid)
        raise MuseError(last or "Không tạo được task")

    def status(self, task_id):
        r = self.http.get(self.base + "/v1/tasks/%s" % task_id)
        if r.status_code >= 400:
            raise MuseError(_err_text(r))
        j = r.json()
        d = j.get("data") if isinstance(j.get("data"), dict) else j
        st = str(d.get("status") or "").lower()
        url = _dig(d, "result", "videos", 0, "url")
        if isinstance(url, list):
            url = url[0] if url else None
        err = _dig(d, "error", "message") or (d.get("error") if isinstance(d.get("error"), str) else None)
        return {"status": st, "url": url, "error": err, "progress": d.get("progress")}

    def wait(self, task_id, on_tick=None):
        interval = int(self.cfg.get("poll_interval_sec") or 6)
        deadline = time.time() + int(self.cfg.get("poll_timeout_sec") or 900)
        fails = 0
        while True:
            try:
                s = self.status(task_id)
                fails = 0
            except (httpx.HTTPError, MuseError) as e:
                fails += 1
                if fails >= 5:
                    raise MuseError("Không đọc được trạng thái task %s: %s" % (task_id, e))
                s = {"status": "unknown"}
            if on_tick:
                on_tick(s)
            if s["status"] in ("completed", "succeeded", "success"):
                if not s.get("url"):
                    raise MuseError("Task %s xong nhưng không có URL video" % task_id)
                return s
            if s["status"] in ("failed", "error", "cancelled", "canceled"):
                raise MuseError("Muse báo lỗi: %s" % (s.get("error") or "không rõ"))
            if time.time() > deadline:
                raise TimeoutError("Hết thời gian chờ task %s (task vẫn có thể đang chạy - bấm 'Chạy tiếp' để kiểm tra lại)" % task_id)
            time.sleep(interval)

    def download(self, url, dst):
        with httpx.stream("GET", url, timeout=300, follow_redirects=True) as r:
            if r.status_code >= 400:
                raise MuseError("Tải video lỗi HTTP %d" % r.status_code)
            tmp = Path(str(dst) + ".part")
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    f.write(chunk)
        tmp.replace(dst)
        return dst


class MockMuseClient(object):
    """Khong goi API: sinh clip gia tu anh tham chieu dau tien. Dung de test toan bo pipeline."""

    _tasks = {}  # dung chung giua cac instance (de "Chay tiep" van tim thay task)

    def __init__(self, cfg):
        self.cfg = cfg

    def create(self, prompt, image_uris, idempotency_key=None):
        tid = "mock-" + uuid.uuid4().hex[:10]
        self._tasks[tid] = {"prompt": prompt, "images": image_uris}
        return tid

    def wait(self, task_id, on_tick=None):
        if on_tick:
            on_tick({"status": "processing"})
        return {"status": "completed", "url": "mock://" + task_id}

    def download(self, url, dst):
        import base64
        import tempfile
        tid = url.split("://", 1)[1]
        task = self._tasks.get(tid)
        if not task or not task["images"]:
            raise MuseError("Mock: task không có ảnh tham chiếu")
        raw = base64.b64decode(task["images"][0].split(",", 1)[1])
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
            f.write(raw)
            ref = f.name
        try:
            media.make_mock_clip(ref, dst, int(self.cfg.get("clip_seconds") or 10), label=tid)
        finally:
            Path(ref).unlink(missing_ok=True)
        return dst


def make_client(cfg):
    p = (cfg.get("provider") or "").lower()
    if p == "mock":
        return MockMuseClient(cfg)
    if p == "gateway":
        # gateway tu host: dung cookie hatch_sess, khong ton phi theo clip
        from .gateway import GatewayClient
        return GatewayClient(cfg, error_cls=MuseError)
    return MuseClient(cfg)
