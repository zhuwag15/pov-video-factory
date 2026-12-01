# -*- coding: utf-8 -*-
"""Cau hinh luu o data/settings.json (tren server, khong luu API key o trinh duyet)."""
import copy
import json
import os
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
SETTINGS_FILE = DATA_DIR / "settings.json"
JOBS_DIR = DATA_DIR / "jobs"

DEFAULTS = {
    "muse": {
        # "apimart": goi Muse Video that qua APIMart; "gateway": muse.exe tu host (cookie hatch_sess);
        # "mock": sinh clip gia bang ffmpeg de test
        "provider": "apimart",
        "base_url": "https://api.apimart.ai",
        "api_key": "",
        "app_key": "",          # key mk_live_... do app tu tao tu admin key (luu server-side)
        "model": "muse-video-ext",
        "clip_seconds": 10,
        "clips": 4,             # ban cu; nay tinh tu target_sec
        "target_sec": 40,       # do dai video mong muon (giay)
        "price_per_sec": 0.0029,  # USD/giay Muse de uoc tinh chi phi (gia APIMart "Official")
        "aspect_ratio": "9:16",
        "resolution": "720p",
        "gateway_multi_refs": False,  # gateway: gui them reference_images[] (chi khi gateway ho tro)
        "poll_interval_sec": 6,
        "poll_timeout_sec": 900,
    },
    "vision": {
        # openai | gemini | anthropic | openrouter | custom (tuong thich OpenAI) | none
        # (xem app/providers.py — base_url de trong thi lay mac dinh cua nha cung cap)
        "provider": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "gpt-4o-mini",
        # kieu API cho nha cung cap tuong thich OpenAI: auto | chat (/chat/completions) | responses (/responses)
        "api_style": "auto",
    },
    "merge": {
        # "smooth": cat frame trung + xfade/acrossfade + loudnorm, encode 1 lan
        # "fast": chuan hoa tung doan cung profile + concat demuxer -c copy (cat thang)
        "mode": "smooth",
        "xfade_sec": 0.3,
        "trim_frames": 3,
        "loudnorm": True,
    },
    "prompt": {
        "default_outfit": "",
        "default_nails": "",
        "animal_ratio": 0.5,
    },
}

SECRET_FIELDS = (("muse", "api_key"), ("muse", "app_key"), ("vision", "api_key"))


def clean_key(k):
    """Bo khoang trang / xuong dong / tien to 'Bearer ' / dau nhay khi dan key."""
    k = "".join(str(k or "").split())
    if k.lower().startswith("bearer"):
        k = k[6:]
    return k.strip("'\"")
_lock = threading.Lock()


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k in out or not isinstance(base, dict):
            out[k] = v
    return out


def load():
    with _lock:
        if SETTINGS_FILE.exists():
            try:
                data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except ValueError:
                data = {}
        else:
            data = {}
    s = _merge(DEFAULTS, data)
    # bien moi truong uu tien hon file (tien cho Docker)
    if os.environ.get("MUSE_API_KEY"):
        s["muse"]["api_key"] = os.environ["MUSE_API_KEY"]
    if os.environ.get("MUSE_APP_KEY"):
        s["muse"]["app_key"] = os.environ["MUSE_APP_KEY"]
    if os.environ.get("MUSE_GATEWAY_URL"):
        s["muse"]["base_url"] = os.environ["MUSE_GATEWAY_URL"]
    if os.environ.get("VISION_API_KEY"):
        s["vision"]["api_key"] = os.environ["VISION_API_KEY"]
    return s


def save(new):
    """Luu cau hinh. API key de trong hoac dang mask (****) -> giu key cu."""
    cur = load()
    merged = _merge(cur, new or {})
    for sec, field in SECRET_FIELDS:
        val = ((new or {}).get(sec) or {}).get(field)
        if val is None or clean_key(val) == "" or "****" in str(val):
            merged[sec][field] = cur[sec][field]
        else:
            merged[sec][field] = clean_key(val)
    # doi nha cung cap AI ma khong dan key moi -> bo key cu (khong gui key OpenAI sang Gemini)
    nv = (new or {}).get("vision") or {}
    if nv.get("provider") and nv["provider"] != cur["vision"]["provider"] and not (
            clean_key(nv.get("api_key")) and "****" not in str(nv["api_key"])):
        merged["vision"]["api_key"] = ""
    # muse: apimart <-> gateway la 2 he khac nhau -> doi ben thi bo key cua ben kia,
    # va sua Base URL cho dung ben (apimart.ai <-> gateway noi bo).
    # Rieng apimart <-> mock thi GIU key (doi qua lai de test khong phai dan lai).
    m = merged["muse"]
    nm = (new or {}).get("muse") or {}
    from .providers import MUSE_PROVIDERS
    if nm.get("provider") and nm["provider"] != cur["muse"]["provider"] \
            and "gateway" in (cur["muse"]["provider"], nm["provider"]):
        new_app = clean_key(nm.get("app_key"))
        if not (new_app and "****" not in str(nm.get("app_key"))):
            merged["muse"]["app_key"] = ""
        if not (clean_key(nm.get("api_key")) and "****" not in str(nm["api_key"])):
            m["api_key"] = ""
    if m.get("provider") == "gateway" and ("apimart" in str(m.get("base_url") or "") or not m.get("base_url")):
        m["base_url"] = MUSE_PROVIDERS["gateway"]["base_url"]
    elif m.get("provider") == "apimart" and ("127.0.0.1" in str(m.get("base_url") or "")
                                             or "localhost" in str(m.get("base_url") or "")
                                             or not m.get("base_url")):
        m["base_url"] = MUSE_PROVIDERS["apimart"]["base_url"]
    m["gateway_multi_refs"] = m.get("gateway_multi_refs") not in (False, "false", "0", 0, "")
    m["clip_seconds"] = max(2, min(10, int(m.get("clip_seconds") or 10)))
    from .plan import MAX_CLIPS, total_for
    m["clips"] = max(1, min(MAX_CLIPS, int(m.get("clips") or 4)))
    if "clips" in nm and "target_sec" not in nm:
        # tuong thich ban cu: chi gui so clip -> doi ra do dai tuong ung
        m["target_sec"] = int(round(total_for(m["clips"], m["clip_seconds"], merged["merge"])))
    m["target_sec"] = max(2, min(MAX_CLIPS * 10, int(m.get("target_sec") or 40)))
    m["price_per_sec"] = max(0.0, float(m.get("price_per_sec") or 0))
    m["poll_interval_sec"] = max(2, int(m.get("poll_interval_sec") or 6))
    m["poll_timeout_sec"] = max(60, int(m.get("poll_timeout_sec") or 900))
    v = merged["vision"]
    v["api_style"] = v.get("api_style") if v.get("api_style") in ("auto", "chat", "responses") else "auto"
    if nv.get("provider") and nv["provider"] != cur["vision"]["provider"] and "api_style" not in nv:
        v["api_style"] = "auto"   # doi nha cung cap -> phat hien lai
    g = merged["merge"]
    g["mode"] = g.get("mode") if g.get("mode") in ("smooth", "fast") else "smooth"
    g["xfade_sec"] = round(max(0.0, min(1.5, float(g.get("xfade_sec") or 0))), 2)
    g["trim_frames"] = max(0, min(15, int(g.get("trim_frames") or 0)))
    g["loudnorm"] = g.get("loudnorm") not in (False, "false", "0", 0, "")
    merged["prompt"]["animal_ratio"] = max(0.0, min(1.0, float(merged["prompt"].get("animal_ratio", 0.5))))
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, SETTINGS_FILE)
        try:
            os.chmod(SETTINGS_FILE, 0o600)
        except OSError:
            pass
    return merged


def resolve_secret(section, body):
    """Body tu nut 'Kiem tra': key rong/mask -> dung key da luu (chi khi cung nha cung cap)."""
    cur = load()[section]
    cfg = dict(cur)
    cfg.update({k: v for k, v in (body or {}).items() if k in cur})
    key = (body or {}).get("api_key")
    same = (body or {}).get("provider", cur.get("provider")) == cur.get("provider")
    if not clean_key(key) or "****" in str(key):
        cfg["api_key"] = cur["api_key"] if same else ""
    else:
        cfg["api_key"] = clean_key(key)
    return cfg


def mask(key):
    if not key:
        return ""
    return ("****" + key[-4:]) if len(key) > 8 else "****"


def public(s=None):
    """Ban cau hinh tra ve cho trinh duyet: API key da bi che."""
    s = copy.deepcopy(s or load())
    for sec, field in SECRET_FIELDS:
        s[sec][field + "_set"] = bool(s[sec][field])
        s[sec][field] = mask(s[sec][field])
    return s
