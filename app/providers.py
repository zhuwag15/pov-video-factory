# -*- coding: utf-8 -*-
"""Danh sach nha cung cap AI + kiem tra key + tai danh sach model -> 'chon, dan key la chay'."""
import httpx

# protocol: "openai" (Chat Completions) | "anthropic" (Messages)
VISION_PROVIDERS = {
    "openai": {
        "label": "OpenAI (GPT)",
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
        "key_url": "https://platform.openai.com/api-keys",
        "key_hint": "sk-...",
    },
    "gemini": {
        "label": "Google Gemini",
        "protocol": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
        "key_url": "https://aistudio.google.com/apikey",
        "key_hint": "AIza...",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com",
        "models": ["claude-haiku-5-5", "claude-sonnet-5-5"],
        "key_url": "https://console.anthropic.com/settings/keys",
        "key_hint": "sk-ant-...",
    },
    "openrouter": {
        "label": "OpenRouter (nhiều hãng, 1 key)",
        "protocol": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "models": ["google/gemini-2.5-flash", "openai/gpt-4o-mini"],
        "key_url": "https://openrouter.ai/keys",
        "key_hint": "sk-or-...",
    },
    "custom": {
        "label": "Khác (tương thích OpenAI)",
        "protocol": "openai",
        "base_url": "",
        "models": [],
        "key_url": "",
        "key_hint": "",
    },
    "none": {
        "label": "Không dùng AI (tự nhập thông tin)",
        "protocol": "none",
        "base_url": "",
        "models": [],
        "key_url": "",
        "key_hint": "",
    },
}

MUSE_PROVIDERS = {
    "apimart": {
        "label": "Muse Video (APIMart)",
        "base_url": "https://api.apimart.ai",
        "models": ["muse-video-ext"],
        "key_url": "https://apimart.ai/model/muse-video",
        "key_hint": "Bearer key của APIMart",
    },
    "gateway": {
        "label": "Muse Gateway (muse.exe tự host)",
        "base_url": "",  # để trống: app trong Docker không được mặc định 127.0.0.1 (đó là chính container)
        "base_placeholder": "http://100.x.y.z:8080 (Tailscale) hoặc http://192.168.1.20:8080 (LAN)",
        "models": [],
        "key_url": "",
        "key_hint": "admin key mk_admin_... (muse.exe in ra khi khởi động)",
    },
    "mock": {
        "label": "Mock (clip giả, không tốn tiền)",
        "base_url": "",
        "models": [],
        "key_url": "",
        "key_hint": "",
    },
}

# model khong dung de nhin anh -> an khoi danh sach
_SKIP = ("embedding", "embed", "tts", "whisper", "dall-e", "audio", "realtime", "moderation",
         "transcribe", "search", "gpt-image", "imagen", "veo", "aqa", "babbage", "davinci", "sora")


def protocol(provider):
    return VISION_PROVIDERS.get(provider or "openai", VISION_PROVIDERS["custom"])["protocol"]


def base_url(provider, given=""):
    return (given or "").strip() or VISION_PROVIDERS.get(provider or "", {}).get("base_url", "")


def public_presets():
    return {"vision": VISION_PROVIDERS, "muse": MUSE_PROVIDERS}


def _provider_msg(r):
    try:
        j = r.json()
    except ValueError:
        return (r.text or "")[:200]
    e = j.get("error")
    if isinstance(e, dict):
        return str(e.get("message") or e.get("type") or "")[:300]
    if isinstance(e, list) and e and isinstance(e[0], dict):  # Gemini
        return str((e[0].get("error") or {}).get("message") or "")[:300]
    return str(e or j.get("message") or "")[:300]


def _http_err(r, provider=None):
    if r.status_code in (401, 403):
        msg = "API key không hợp lệ hoặc không có quyền (HTTP %d)." % r.status_code
        detail = _provider_msg(r)
        if detail:
            msg += " Nhà cung cấp trả về: “%s”." % detail
        if provider == "anthropic":
            msg += (" Key Claude API phải bắt đầu bằng sk-ant-api03-, tạo ở console Anthropic (trả tiền theo"
                    " lượt dùng). Gói Claude Pro/Max trên claude.ai không dùng được làm API key.")
        elif provider == "gemini":
            msg += " Key Gemini bắt đầu bằng AIza..., tạo ở aistudio.google.com/apikey."
        elif provider == "openai":
            msg += " Key OpenAI bắt đầu bằng sk-..., cần nạp tiền ở platform.openai.com (gói ChatGPT Plus không dùng được)."
        return msg
    try:
        j = r.json()
        msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error")
        msg = msg or j.get("message")
    except ValueError:
        msg = None
    return "HTTP %d: %s" % (r.status_code, (msg or r.text or "")[:200])


def list_vision_models(cfg, transport=None):
    """Kiem tra key bang cach doc danh sach model. Tra ve {ok, models, message}."""
    prov = cfg.get("provider") or "openai"
    proto = protocol(prov)
    if proto == "none":
        return {"ok": True, "models": [], "message": "Không dùng AI — bạn tự nhập thông tin sản phẩm."}
    if not cfg.get("api_key"):
        return {"ok": False, "models": [], "message": "Chưa dán API key."}
    base = base_url(prov, cfg.get("base_url")).rstrip("/")
    if not base:
        return {"ok": False, "models": [], "message": "Chưa có Base URL."}
    key = cfg["api_key"]
    if prov == "anthropic" and key.startswith("sk-ant-oat"):
        return {"ok": False, "models": [], "message": "Đây là token đăng nhập gói Claude (sk-ant-oat...), không phải API key. "
                "Tạo API key (sk-ant-api03-...) ở console Anthropic."}
    try:
        with httpx.Client(timeout=25, transport=transport) as c:
            if proto == "anthropic":
                root = base[:-3] if base.endswith("/v1") else base
                r = c.get(root + "/v1/models", params={"limit": 100},
                          headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"})
            else:
                r = c.get(base + "/models", headers={"Authorization": "Bearer %s" % cfg["api_key"]})
    except httpx.HTTPError as e:
        return {"ok": False, "models": [], "message": "Không kết nối được %s: %s" % (base, e)}
    if r.status_code >= 400:
        res = {"ok": False, "models": [], "message": _http_err(r, prov)}
        k = cfg["api_key"]
        res["message"] += " (App đã gửi key dài %d ký tự, %s…%s)" % (len(k), k[:7], k[-4:]) if len(k) > 12 else ""
        return res
    try:
        data = r.json().get("data") or r.json().get("models") or []
    except ValueError:
        return {"ok": False, "models": [], "message": "Phản hồi không phải JSON"}
    models = []
    for m in data:
        mid = str(m.get("id") or m.get("name") or "")
        if mid.startswith("models/"):
            mid = mid[7:]
        if not mid or any(k in mid.lower() for k in _SKIP):
            continue
        mods = ((m.get("architecture") or {}).get("input_modalities"))  # OpenRouter
        if isinstance(mods, list) and "image" not in mods:
            continue
        models.append(mid)
    models = sorted(set(models))
    note = "Key hợp lệ — %d model." % len(models) if models else "Key hợp lệ."
    return {"ok": True, "models": models, "message": note}


def test_muse(cfg, transport=None):
    """Kiem tra key Muse.
    - apimart: hoi 1 task khong ton tai (401/403 = key sai, con lai = key OK), khong ton tien.
    - gateway: doc admin API + xac nhan key cua app duoc /v1 chap nhan, kem tinh trang account."""
    prov = (cfg.get("provider") or "")
    if prov == "mock":
        return {"ok": True, "message": "Chế độ Mock — không cần key."}
    if prov == "gateway":
        from .gateway import doctor
        return doctor(cfg, transport=transport)
    if not cfg.get("api_key"):
        return {"ok": False, "message": "Chưa dán API key."}
    base = (cfg.get("base_url") or MUSE_PROVIDERS["apimart"]["base_url"]).rstrip("/")
    try:
        with httpx.Client(timeout=25, transport=transport) as c:
            r = c.get(base + "/v1/tasks/connection-check",
                      headers={"Authorization": "Bearer %s" % cfg["api_key"]})
    except httpx.HTTPError as e:
        return {"ok": False, "message": "Không kết nối được %s: %s" % (base, e)}
    if r.status_code in (401, 403):
        return {"ok": False, "message": _http_err(r)}
    if r.status_code >= 500:
        return {"ok": False, "message": "Máy chủ Muse đang lỗi (HTTP %d), thử lại sau." % r.status_code}
    return {"ok": True, "message": "Key được Muse chấp nhận."}


# ---------------------------------------------------------------- gateway (tu host)
def _gw(cfg):
    from .gateway import GatewayClient
    return GatewayClient(cfg)


def muse_accounts(cfg):
    """Danh sach account trong pool cua gateway (kem trang thai song/chet)."""
    from .gateway import _live
    accs = _gw(cfg).accounts()
    out = []
    for a in accs:
        out.append({
            "id": str(a.get("id") or a.get("account_id") or ""),
            "name": str(a.get("name") or ""),
            "status": str(a.get("status") or a.get("state") or ""),
            "live": _live(a),
            "expires_at": a.get("expires_at") or a.get("expired_at"),
            "last_error": str(a.get("last_error") or a.get("error") or "")[:300],
        })
    return {"ok": True, "accounts": out}


def muse_add_account(cfg, cookie, name="acc", proxy=""):
    """Nap cookie hatch_sess vao gateway. Cookie chi di tu server -> gateway, khong luu trong app."""
    r = _gw(cfg).add_account(name, cookie, proxy)
    return {"ok": True, "message": "Đã nạp cookie vào gateway.", "result": r}


def muse_renew_account(cfg, account_id):
    r = _gw(cfg).renew_account(account_id)
    return {"ok": True, "message": "Đã gửi yêu cầu gia hạn.", "result": r}
