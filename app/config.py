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
        # "apimart": goi Muse Video that qua APIMart; "mock": sinh clip gia bang ffmpeg de test
        "provider": "apimart",
        "base_url": "https://api.apimart.ai",
        "api_key": "",
        "model": "muse-video-ext",
        "clip_seconds": 10,
        "clips": 4,
        "aspect_ratio": "9:16",
        "resolution": "720p",
        "poll_interval_sec": 6,
        "poll_timeout_sec": 900,
    },
    "vision": {
        # "openai": moi API tuong thich OpenAI Chat Completions (OpenAI, Gemini, OpenRouter...)
        # "anthropic": Claude Messages API
        # "none": khong goi AI, nguoi dung tu nhap thong tin san pham
        "provider": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "model": "gpt-4o-mini",
    },
    "prompt": {
        "default_outfit": "",
        "default_nails": "",
        "animal_ratio": 0.5,
    },
}

SECRET_FIELDS = (("muse", "api_key"), ("vision", "api_key"))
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
    if os.environ.get("VISION_API_KEY"):
        s["vision"]["api_key"] = os.environ["VISION_API_KEY"]
    return s


def save(new):
    """Luu cau hinh. API key de trong hoac dang mask (****) -> giu key cu."""
    cur = load()
    merged = _merge(cur, new or {})
    for sec, field in SECRET_FIELDS:
        val = ((new or {}).get(sec) or {}).get(field)
        if val is None or val == "" or "****" in str(val):
            merged[sec][field] = cur[sec][field]
    m = merged["muse"]
    m["clip_seconds"] = max(2, min(10, int(m.get("clip_seconds") or 10)))
    m["clips"] = max(1, min(8, int(m.get("clips") or 4)))
    m["poll_interval_sec"] = max(2, int(m.get("poll_interval_sec") or 6))
    m["poll_timeout_sec"] = max(60, int(m.get("poll_timeout_sec") or 900))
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
