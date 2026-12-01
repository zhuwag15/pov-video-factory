# -*- coding: utf-8 -*-
"""Nhan dien san pham tu anh bang AI (OpenAI-compatible hoac Anthropic) -> dict thong tin san pham."""
import json
import re

import httpx

from .pov_prompt import CATEGORIES


class VisionError(RuntimeError):
    pass


CATEGORY_HELP = {
    "giay": "giày, dép, sandal, sneaker, boot",
    "quan-ao": "quần, áo, đầm, váy, set đồ, đồ ngủ",
    "tui-xach": "túi xách, balo, ví, clutch",
    "vong-co": "dây chuyền, vòng cổ, choker",
    "vong-tay": "vòng tay, lắc tay, nhẫn",
    "dong-ho": "đồng hồ đeo tay",
    "phu-kien-nu": "kẹp tóc, bờm, khuyên tai, kính, khăn, mũ, thắt lưng",
    "my-pham": "son, nước hoa, sơn móng, mỹ phẩm nói chung",
    "cham-soc-da": "sữa rửa mặt, kem dưỡng, serum, toner, kem chống nắng",
    "trang-diem": "phấn mắt, phấn má, kem nền, mascara, kẻ mắt",
    "khac": "không thuộc nhóm nào ở trên (đồ gia dụng, điện tử, đồ chơi...)",
}

SYSTEM = (
    "Bạn là chuyên gia nhận diện sản phẩm thương mại điện tử (TikTok Shop/Shopee) và stylist "
    "cho video POV quảng cáo. Chỉ trả về đúng 1 object JSON, không giải thích, không markdown."
)

USER = """Nhìn ảnh sản phẩm và trả về JSON với các khóa:
- "name": tên sản phẩm ngắn gọn bằng tiếng Việt kiểu tiêu đề shop (ví dụ "Giày sneaker nữ đế cao 5cm"), không bịa thương hiệu nếu ảnh không thấy rõ.
- "category": đúng MỘT mã trong danh sách sau:
{cats}
- "details": 1 câu mô tả đặc điểm nhìn thấy được để model video giữ đúng sản phẩm (màu, chất liệu, họa tiết, chi tiết nổi bật). Không nêu công dụng, không nêu giá.
- "outfit": gợi ý trang phục người mẫu POV hợp với sản phẩm (ngắn, ví dụ "quần jogger be, áo thun trắng"). Nếu category là quan-ao thì đây là món phối cùng (giày/phụ kiện).
- "nails": gợi ý màu móng tay hợp tông (ví dụ "sơn nude ngắn").
- "confidence": số 0..1, độ chắc chắn về category.
{hint}"""


def _user_text(hint=""):
    cats = "\n".join("  %s: %s" % (k, CATEGORY_HELP.get(k, "")) for k in CATEGORIES)
    h = ("Ghi chú thêm của người dùng: %s" % hint.strip()) if hint and hint.strip() else ""
    return USER.format(cats=cats, hint=h)


def parse_json(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise VisionError("AI không trả JSON hợp lệ: %s" % text[:300])


def normalize(d):
    d = d if isinstance(d, dict) else {}
    cat = str(d.get("category") or "").strip().lower()
    if cat not in CATEGORIES:
        cat = "khac"
    try:
        conf = float(d.get("confidence"))
    except (TypeError, ValueError):
        conf = None
    clean = lambda k: str(d.get(k) or "").strip()
    return {
        "name": clean("name") or "Sản phẩm",
        "category": cat,
        "details": clean("details"),
        "outfit": clean("outfit"),
        "nails": clean("nails"),
        "confidence": conf,
    }


class NeedResponsesAPI(VisionError):
    """Dich vu tat /chat/completions, chi nhan /responses (vd cac trang relay Codex)."""


def _wants_responses(r):
    t = (r.text or "").lower()
    return r.status_code in (400, 403, 404, 405, 410) and (
        "chat_completions_disabled" in t or "/v1/responses" in t or "responses api" in t)


def _chat_completions(cfg, data_uri, hint, transport=None):
    base = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    url = base + "/chat/completions" if not base.endswith("/chat/completions") else base
    body = {
        "model": cfg.get("model") or "gpt-4o-mini",
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": _user_text(hint)},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]},
        ],
    }
    with httpx.Client(timeout=90, transport=transport) as c:
        r = c.post(url, json=body, headers={"Authorization": "Bearer %s" % cfg["api_key"]})
    if r.status_code >= 400:
        if _wants_responses(r):
            raise NeedResponsesAPI(r.text[:300])
        raise VisionError("AI nhận diện lỗi HTTP %d: %s" % (r.status_code, r.text[:300]))
    j = r.json()
    try:
        content = j["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise VisionError("Phản hồi AI lạ: %s" % str(j)[:300])
    if isinstance(content, list):
        content = "".join(x.get("text", "") for x in content if isinstance(x, dict))
    return content


def _responses_text(j):
    """Lay text tu 1 object Response (khong stream)."""
    if isinstance(j.get("output_text"), str) and j["output_text"]:
        return j["output_text"]
    out = []
    for item in j.get("output") or []:
        if item.get("type") == "message":
            for c in item.get("content") or []:
                if c.get("type") in ("output_text", "text") and c.get("text"):
                    out.append(c["text"])
    return "".join(out)


def _parse_sse(text):
    """Gom text tu stream SSE cua Responses API."""
    deltas, final = [], None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            ev = json.loads(data)
        except ValueError:
            continue
        typ = ev.get("type", "")
        if typ == "response.output_text.delta":
            deltas.append(ev.get("delta") or "")
        elif typ in ("response.completed", "response.done") and isinstance(ev.get("response"), dict):
            final = _responses_text(ev["response"]) or final
        elif typ in ("response.failed", "error"):
            err = (ev.get("response") or {}).get("error") or ev.get("error") or ev
            raise VisionError("AI nhận diện lỗi: %s" % str(err)[:300])
    return final or "".join(deltas)


def _responses(cfg, data_uri, hint, transport=None):
    """OpenAI Responses API (/v1/responses). Dung stream vi nhieu relay chi nhan stream."""
    base = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    for suffix in ("/chat/completions", "/responses"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    body = {
        "model": cfg.get("model") or "gpt-4o-mini",
        "instructions": SYSTEM,
        "input": [{"role": "user", "content": [
            {"type": "input_text", "text": _user_text(hint)},
            {"type": "input_image", "image_url": data_uri},
        ]}],
        "stream": True,
        "store": False,
    }
    headers = {"Authorization": "Bearer %s" % cfg["api_key"], "Accept": "text/event-stream"}
    with httpx.Client(timeout=120, transport=transport) as c:
        r = c.post(base + "/responses", json=body, headers=headers)
    if r.status_code >= 400:
        raise VisionError("AI nhận diện (Responses API) lỗi HTTP %d: %s" % (r.status_code, r.text[:300]))
    ctype = r.headers.get("content-type", "")
    if "event-stream" in ctype or r.text.lstrip().startswith(("event:", "data:")):
        text = _parse_sse(r.text)
    else:
        try:
            text = _responses_text(r.json())
        except ValueError:
            raise VisionError("Phản hồi Responses API lạ: %s" % r.text[:300])
    if not text:
        raise VisionError("Responses API không trả nội dung: %s" % r.text[:300])
    return text


def _openai(cfg, data_uri, hint, transport=None, meta=None):
    """api_style: auto (thu chat roi tu chuyen) | chat | responses."""
    style = (cfg.get("api_style") or "auto").lower()
    if style == "responses":
        return _responses(cfg, data_uri, hint, transport)
    try:
        return _chat_completions(cfg, data_uri, hint, transport)
    except NeedResponsesAPI:
        if style == "chat":
            raise VisionError("Dịch vụ này đã tắt /chat/completions, chỉ nhận /responses. "
                              "Vào Cài đặt → Nhận diện ảnh → Nâng cao → Kiểu API: chọn Responses hoặc Tự động.")
        text = _responses(cfg, data_uri, hint, transport)
        if meta is not None:
            meta["api_style"] = "responses"
        return text


def _anthropic(cfg, jpeg_bytes, hint, transport=None):
    import base64
    base = (cfg.get("base_url") or "https://api.anthropic.com").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    body = {
        "model": cfg.get("model") or "claude-haiku-5-5",
        "max_tokens": 800,
        "system": SYSTEM,
        "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.b64encode(jpeg_bytes).decode("ascii")}},
            {"type": "text", "text": _user_text(hint)},
        ]}],
    }
    headers = {"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"}
    with httpx.Client(timeout=90, transport=transport) as c:
        r = c.post(base + "/v1/messages", json=body, headers=headers)
    if r.status_code >= 400:
        raise VisionError("AI nhận diện lỗi HTTP %d: %s" % (r.status_code, r.text[:300]))
    j = r.json()
    return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")


def analyze(cfg, data_uri, jpeg_bytes, hint="", transport=None, meta=None):
    """meta (dict, tuy chon): nhan {"api_style": "responses"} khi app tu phat hien dich vu chi nhan Responses."""
    from . import providers
    prov = (cfg.get("provider") or "openai").lower()
    proto = providers.protocol(prov)
    if proto == "none":
        return normalize({"name": hint or "Sản phẩm", "category": "khac", "confidence": None})
    if not cfg.get("api_key"):
        raise VisionError("Chưa nhập API key cho AI nhận diện (vào Cài đặt), hoặc chọn 'Không dùng AI'.")
    from .config import clean_key
    cfg = dict(cfg, base_url=providers.base_url(prov, cfg.get("base_url")), api_key=clean_key(cfg["api_key"]))
    if not cfg["base_url"]:
        raise VisionError("Chưa có Base URL cho AI nhận diện (vào Cài đặt).")
    if proto == "anthropic":
        text = _anthropic(cfg, jpeg_bytes, hint, transport)
    else:
        text = _openai(cfg, data_uri, hint, transport, meta=meta)
    return normalize(parse_json(text))
