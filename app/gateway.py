# -*- coding: utf-8 -*-
"""
Client cho **muse.exe gateway** (tự host, dùng cookie hatch_sess của bạn).

    App  --HTTP-->  muse.exe (gateway)  --WSS + Noise-->  muse.ai
                      ^
                      +-- cookie hatch_sess nạp 1 lần qua Admin API

App không cần biết Noise / auth_token / vm_id. Nó chỉ cần 2 thứ:
  - base_url của gateway (muse.exe in ra khi khởi động, ví dụ http://127.0.0.1:8080)
  - admin key (mk_admin_...) — app tự tạo API key riêng cho mình từ admin key.

Hợp đồng API dùng ở đây:

  POST /api/admin/accounts            {"name","credential","proxy"}   nạp cookie / link wss
  GET  /api/admin/accounts            -> {"data":[{id,name,status,...}]}
  POST /api/admin/accounts/{id}/renew gia hạn cookie
  POST /api/admin/keys                {"name"} -> {"secret":"mk_live_..."}
  POST /v1/videos/generations         {"prompt","aspect_ratio","duration","reference_image"}
  GET  /v1/jobs/{id}                  -> {"status","progress","output":{"url"},"error"}

Cùng interface với MuseClient (create / status / wait / download) nên jobs.py không phải sửa.
"""
import os
import time
from pathlib import Path

import httpx

DEFAULT_BASE = "http://127.0.0.1:8080"
APP_KEY_NAME = "pov-video-factory"
ADMIN_PREFIX = "mk_admin"

# Gợi ý Base URL khi app chạy trong container: 127.0.0.1 là chính container, không phải máy Windows.
BASE_PLACEHOLDER = "http://100.x.y.z:8080 (Tailscale) hoặc http://192.168.1.20:8080 (LAN)"

_DONE = ("succeeded", "success", "completed", "done", "finished")
_FAIL = ("failed", "error", "cancelled", "canceled", "expired")
_QUEUED = ("queued", "pending", "waiting", "created", "submitted", "idle")
_LIVE = ("active", "ready", "ok", "online", "healthy", "live", "valid")


class GatewayError(RuntimeError):
    pass


def in_docker():
    """App có đang chạy trong container không (Docker/Podman/k8s/LXC).

    Đặt POV_IN_DOCKER=1/0 để ép giá trị (dùng cho test hoặc chạy lạ).
    """
    flag = os.environ.get("POV_IN_DOCKER")
    if flag not in (None, ""):
        return flag.strip().lower() not in ("0", "false", "no")
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        return True
    try:
        cg = Path("/proc/self/cgroup").read_text()
    except OSError:
        return False
    return any(k in cg for k in ("docker", "kubepods", "containerd", "podman", "lxc"))


def _host(url):
    s = str(url or "").strip()
    if "://" in s:
        s = s.split("://", 1)[1]
    s = s.split("/", 1)[0].split("?", 1)[0]
    if s.startswith("["):  # IPv6
        return s[1:s.find("]")] if "]" in s else s
    return s.split(":", 1)[0]


def is_loopback(url):
    """Base URL trỏ về chính máy (localhost / 127.x / ::1 / 0.0.0.0)."""
    h = _host(url).lower()
    return h in ("localhost", "::1", "0.0.0.0", "[::1]") or h.startswith("127.")


def base_hint(base):
    """Cảnh báo cái bẫy hay gặp nhất: Base URL loopback trong khi app chạy trong container."""
    if is_loopback(base) and in_docker():
        return ("Base URL đang là %s — trong container địa chỉ này là chính container, không phải máy Windows "
                "chạy muse.exe. Dùng Tailscale: http://100.x.y.z:8080 (lấy bằng `tailscale ip -4` trên máy "
                "Windows), hoặc https://<tên-máy>.<tailnet>.ts.net nếu đã chạy `tailscale serve`." % base)
    return ""


def _base(cfg):
    b = (os.environ.get("MUSE_GATEWAY_URL") or str(cfg.get("base_url") or "")).strip().rstrip("/")
    if not b or "apimart" in b:  # đổi provider nhưng chưa đổi Base URL
        if in_docker():
            raise GatewayError(
                "Chưa có Base URL của gateway. App đang chạy trong container nên 127.0.0.1 là chính container — "
                "nhập địa chỉ Tailscale của máy Windows, ví dụ http://100.x.y.z:8080 "
                "(hoặc https://<tên-máy>.<tailnet>.ts.net khi dùng `tailscale serve`).")
        b = DEFAULT_BASE
    if not b.startswith(("http://", "https://")):
        b = "http://" + b
    return b.rstrip("/")


def clean_secret(v):
    """Bỏ khoảng trắng / xuống dòng / tiền tố 'Bearer ' khi dán key."""
    v = "".join(str(v or "").split())
    if v.lower().startswith("bearer"):
        v = v[6:]
    return v.strip("'\"")


def clean_cookie(v):
    """Chuỗi cookie dán từ DevTools: bỏ tiền tố 'Cookie:', bỏ xuống dòng, giữ nguyên dấu '; '."""
    s = str(v or "").strip()
    if s.lower().startswith("cookie:"):
        s = s[7:].strip()
    s = s.replace("\r", "").replace("\n", "").strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1].strip()
    return s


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
    except ValueError:
        return "HTTP %d: %s" % (r.status_code, (r.text or "")[:300])
    e = j.get("error")
    if isinstance(e, dict):
        msg = e.get("message") or e.get("type") or ""
    else:
        msg = e
    msg = msg or j.get("message") or j.get("detail") or ""
    if isinstance(msg, (dict, list)):
        msg = str(msg)
    return ("HTTP %d: %s" % (r.status_code, str(msg)[:300])).strip()


def _live(acc):
    st = str(_dig(acc, "status") or _dig(acc, "state") or "").lower()
    return st in _LIVE or bool(acc.get("alive"))


class GatewayClient(object):
    """create / status / wait / download — y như MuseClient, nhưng nói chuyện với gateway."""

    def __init__(self, cfg, transport=None, error_cls=None):
        self.cfg = cfg
        self.error = error_cls or GatewayError
        self.base = _base(cfg)
        self.transport = transport
        self.admin_key = clean_secret(cfg.get("api_key"))
        self.app_key = clean_secret(cfg.get("app_key"))
        if not self.admin_key and not self.app_key:
            raise self.error(
                "Chưa nhập key của gateway. muse.exe in ra key dạng mk_admin_... khi khởi động "
                "(hoặc chạy: muse info).")
        if not self.app_key and not self.admin_key.startswith(ADMIN_PREFIX):
            # người dùng dán thẳng key của app (mk_live_...) -> dùng luôn
            self.app_key = self.admin_key
        self.poll_interval = max(2, int(cfg.get("poll_interval_sec") or 6))
        self.poll_timeout = max(60, int(cfg.get("poll_timeout_sec") or 900))

    # ------------------------------------------------------------ HTTP
    @staticmethod
    def _headers(key):
        # gateway chấp nhận cả 2 kiểu; gửi cả hai cho chắc
        return {"Authorization": "Bearer %s" % key, "x-api-key": key}

    def _new(self, timeout):
        return httpx.Client(timeout=httpx.Timeout(timeout, connect=15), transport=self.transport)

    def _req(self, method, path, key, body=None, timeout=60, extra=None):
        url = self.base + path
        headers = dict(self._headers(key)) if key else {}
        headers.update(extra or {})
        try:
            with self._new(timeout) as c:
                r = c.request(method, url, json=body, headers=headers or None)
        except httpx.HTTPError as e:
            hint = base_hint(self.base)
            fast = ""
            if is_loopback(self.base) and not in_docker():
                fast = "\n  -> app chạy cùng máy Windows thì 127.0.0.1 mới đúng; chạy trong Docker/VM thì phải dùng địa chỉ của máy kia."
            elif not is_loopback(self.base):
                fast = ("\n  -> gateway ở máy khác: kiểm tra đường mạng giữa 2 máy (Tailscale: `tailscale status`, "
                        "`tailscale ping <tên-máy>`), firewall chỉ mở cổng đó cho IP của máy chạy app.")
            raise self.error(
                "Không kết nối được gateway ở %s (%s).\n"
                "  -> muse.exe đã chạy chưa? cổng có đúng không? (xem `muse info`, `netstat -ano | findstr :%s`)%s%s"
                % (self.base, e, self.base.rsplit(":", 1)[-1].strip("/") or "8080",
                   fast, ("\n  -> " + hint) if hint else ""))
        return r

    def _json(self, method, path, key, body=None, timeout=60):
        r = self._req(method, path, key, body, timeout)
        if r.status_code >= 400:
            raise self.error(_err_text(r))
        try:
            return r.json()
        except ValueError:
            raise self.error("Gateway trả về không phải JSON ở %s: %s" % (path, (r.text or "")[:200]))

    # ------------------------------------------------------------ app key
    def ensure_app_key(self, force=False):
        """Trả về key dùng cho /v1/...  Nếu đang có admin key thì tự tạo 1 app key và lưu lại."""
        if self.app_key and not force:
            return self.app_key
        if not self.admin_key:
            raise self.error("Không có admin key để tạo key cho app.")
        if not self.admin_key.startswith(ADMIN_PREFIX):
            if not self.app_key:
                raise self.error(
                    "Key đã nhập không phải admin key (phải bắt đầu bằng mk_admin_...). "
                    "Lấy bằng cách chạy muse.exe và đọc dòng in ra, hoặc `muse info`.")
            return self.app_key
        j = self._json("POST", "/api/admin/keys", self.admin_key, {"name": APP_KEY_NAME}, timeout=30)
        secret = j.get("secret") or j.get("key") or _dig(j, "data", "secret") or _dig(j, "data", "key")
        if not secret:
            raise self.error("Gateway không trả về key cho app: %s" % str(j)[:300])
        self.app_key = clean_secret(secret)
        self._persist_app_key(self.app_key)
        return self.app_key

    @staticmethod
    def _persist_app_key(secret):
        """Lưu server-side để lần sau khỏi tạo lại (gateway có thể đổi key khi restart)."""
        try:
            from . import config
            config.save({"muse": {"app_key": secret}})
        except Exception:  # FS chỉ đọc / chưa cấu hình -> vẫn chạy bằng key trong RAM
            pass

    # ------------------------------------------------------------ tạo / chờ / tải
    def create(self, prompt, image_uris, idempotency_key=None):
        key = self.ensure_app_key()
        body = {
            "prompt": prompt,
            "duration": max(2, min(10, int(self.cfg.get("clip_seconds") or 10))),
            "async": True,
        }
        ar = self.cfg.get("aspect_ratio") or "9:16"
        if ar and ar != "auto":
            body["aspect_ratio"] = ar
        uris = [u for u in (image_uris or []) if u]
        if uris:
            # reference_image = neo chính: khung hình cuối của clip trước (hoặc ảnh sản phẩm ở clip 1)
            body["reference_image"] = uris[0]
            if len(uris) > 1 and self.cfg.get("gateway_multi_refs"):
                body["reference_images"] = uris[:4]

        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        last = None
        for attempt in range(3):
            try:
                r = self._req("POST", "/v1/videos/generations", key, body, timeout=180, extra=headers)
            except self.error as e:  # mất kết nối -> thử lại cùng idempotency key
                last = str(e)
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code in (401, 403):
                if attempt == 0 and self.admin_key.startswith(ADMIN_PREFIX):
                    key = self.ensure_app_key(force=True)  # key cũ bị gateway xoá -> tạo lại 1 lần
                    continue
                raise self.error(
                    "Gateway từ chối key của app (%s). Kiểm tra admin key / tạo lại key." % _err_text(r))
            if r.status_code >= 500 or r.status_code == 429:
                last = _err_text(r)
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise self.error(_err_text(r))
            j = r.json()
            tid = (j.get("id") or j.get("job_id") or j.get("task_id")
                   or _dig(j, "data", 0, "task_id") or _dig(j, "data", "task_id") or _dig(j, "data", 0, "id"))
            if not tid:
                raise self.error("Gateway không trả job id: %s" % str(j)[:300])
            return str(tid)
        raise self.error(last or "Không tạo được job trên gateway")

    def status(self, task_id):
        j = self._json("GET", "/v1/jobs/%s" % task_id, self.ensure_app_key(), timeout=60)
        raw = str(j.get("status") or _dig(j, "data", "status") or "").lower()
        if raw in _DONE:
            st = "completed"
        elif raw in _FAIL:
            st = "failed"
        elif raw in _QUEUED:
            st = "queued"
        else:
            st = raw or "unknown"
        url = (j.get("output") or {}).get("url") or (j.get("output") or {}).get("video_url") \
            or _dig(j, "data", "output", "url") or _dig(j, "result", "videos", 0, "url")
        if isinstance(url, list):
            url = url[0] if url else None
        err = j.get("error")
        if isinstance(err, dict):
            err = err.get("message") or str(err)
        return {"status": st, "url": url, "error": err, "progress": _percent(j), "detail": raw}

    def wait(self, task_id, on_tick=None):
        deadline = time.time() + self.poll_timeout
        fails = 0
        while True:
            try:
                s = self.status(task_id)
                fails = 0
            except (httpx.HTTPError, GatewayError, self.error) as e:
                fails += 1
                if fails >= 5:
                    raise self.error("Không đọc được trạng thái job %s trên gateway: %s" % (task_id, e))
                s = {"status": "unknown"}
            if on_tick:
                on_tick(s)
            if s["status"] == "completed":
                if not s.get("url"):
                    raise self.error("Job %s xong nhưng gateway không trả URL video" % task_id)
                return s
            if s["status"] == "failed":
                raise self.error("Muse/gateway báo lỗi: %s" % (s.get("error") or "không rõ"))
            if time.time() > deadline:
                raise TimeoutError(
                    "Hết thời gian chờ job %s (job vẫn có thể đang chạy — bấm 'Chạy tiếp' để kiểm tra lại)"
                    % task_id)
            time.sleep(self.poll_interval)

    def download(self, url, dst):
        u = str(url)
        if not u.startswith(("http://", "https://")):
            u = self.base + "/" + u.lstrip("/")
        headers = self._headers(self.ensure_app_key()) if u.startswith(self.base) else {}
        tmp = Path(str(dst) + ".part")
        try:
            with self._new(600) as c:
                with c.stream("GET", u, headers=headers or None, follow_redirects=True) as r:
                    if r.status_code >= 400:
                        raise self.error("Tải video từ gateway lỗi HTTP %d" % r.status_code)
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_bytes(1 << 16):
                            f.write(chunk)
        except httpx.HTTPError as e:
            tmp.unlink(missing_ok=True)
            raise self.error("Tải video lỗi mạng: %s" % e)
        if tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            raise self.error("Tải video về 0 byte: %s" % u)
        tmp.replace(dst)
        return dst

    # ------------------------------------------------------------ admin: account pool
    def accounts(self):
        if not self.admin_key:
            raise self.error("Cần admin key (mk_admin_...) để xem danh sách account.")
        j = self._json("GET", "/api/admin/accounts", self.admin_key, timeout=30)
        data = j.get("data") if isinstance(j.get("data"), list) else j.get("accounts")
        return data if isinstance(data, list) else []

    def add_account(self, name, cookie, proxy=""):
        cred = clean_cookie(cookie)
        if not cred:
            raise self.error("Chưa dán cookie.")
        if not cred.startswith(("wss://", "ws://")) and "hatch_sess" not in cred:
            raise self.error(
                "Chuỗi cookie phải có hatch_sess=...\n"
                "  Mở muse.ai (đã đăng nhập) -> F12 -> Application -> Cookies -> https://muse.ai -> "
                "copy giá trị hatch_sess, dán cả chuỗi 'datr=...; sb=...; hatch_sess=...' thì càng tốt "
                "(gateway dùng datr/sb để tự gia hạn link).")
        if not self.admin_key:
            raise self.error("Cần admin key (mk_admin_...) để nạp cookie.")
        body = {"name": (name or "acc").strip()[:40], "credential": cred, "proxy": proxy or ""}
        return self._json("POST", "/api/admin/accounts", self.admin_key, body, timeout=90)

    def renew_account(self, account_id):
        if not self.admin_key:
            raise self.error("Cần admin key (mk_admin_...) để gia hạn account.")
        return self._json("POST", "/api/admin/accounts/%s/renew" % account_id, self.admin_key,
                          timeout=90)

    def probe_v1(self):
        """Key của app có được /v1 chấp nhận không (404 = job không tồn tại = key OK)."""
        r = self._req("GET", "/v1/jobs/pov-video-factory-check", self.ensure_app_key(), timeout=30)
        return r.status_code


def _percent(j):
    p = j.get("progress")
    if p is None:
        p = j.get("progress_percent") or j.get("percent")
    if isinstance(p, str) and "%" in p:
        try:
            return int(float(p.strip().rstrip("%").strip()))
        except ValueError:
            return None
    try:
        return int(float(p))
    except (TypeError, ValueError):
        pass
    txt = str(j.get("progress_text") or j.get("stage") or "")
    if "%" in txt:
        try:
            return int(float(txt.split("%")[0].strip().split()[-1]))
        except (TypeError, ValueError):
            return None
    return None


# ------------------------------------------------------------------ kiểm tra kết nối
def doctor(cfg, transport=None):
    """Nút 'Kiểm tra & lưu': xác nhận admin key + key của app + tình trạng account."""
    # 1. Bắt cái bẫy loopback-in-container trước khi gọi mạng (đỡ timeout 15s vô ích)
    try:
        base = _base(cfg)
    except GatewayError as e:
        return {"ok": False, "message": str(e), "accounts": [], "fix": "tailscale"}
    hint = base_hint(base)
    if hint:
        return {"ok": False, "message": hint, "accounts": [], "fix": "tailscale"}

    try:
        c = GatewayClient(cfg, transport=transport, error_cls=GatewayError)
    except GatewayError as e:
        return {"ok": False, "message": str(e), "accounts": []}

    try:
        accs = c.accounts()
    except GatewayError as e:
        return {"ok": False, "message": "Không vào được gateway: %s" % e, "accounts": []}

    short = [{"id": str(a.get("id") or a.get("account_id") or ""),
              "name": str(a.get("name") or ""),
              "status": str(a.get("status") or a.get("state") or ""),
              "live": _live(a)} for a in accs]

    try:
        c.ensure_app_key()
        code = c.probe_v1()
    except GatewayError as e:
        return {"ok": False, "message": "Admin key đúng nhưng key của app chưa dùng được: %s" % e,
                "accounts": short}
    if code in (401, 403):
        return {"ok": False, "message": "Gateway từ chối key của app (HTTP %d). Tạo lại key giúp mình."
                % code, "accounts": short}

    live = sum(1 for a in short if a["live"])
    if not short:
        msg = "Gateway OK ở %s nhưng chưa có account nào — nạp cookie hatch_sess bên dưới." % c.base
    elif live == 0:
        msg = ("Gateway OK ở %s · %d account nhưng không cái nào sống — cookie hết hạn, "
               "bấm 'Gia hạn' hoặc nạp cookie mới." % (c.base, len(short)))
    else:
        msg = "Gateway OK ở %s · %d/%d account sẵn sàng." % (c.base, live, len(short))
    return {"ok": True, "message": msg, "accounts": short, "base": c.base}
