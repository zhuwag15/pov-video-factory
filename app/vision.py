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


def _openai(cfg, data_uri, hint, transport=None):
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
        raise VisionError("AI nhận diện lỗi HTTP %d: %s" % (r.status_code, r.text[:300]))
    j = r.json()
    try:
        content = j["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise VisionError("Phản hồi AI lạ: %s" % str(j)[:300])
    if isinstance(content, list):
        content = "".join(x.get("text", "") for x in content if isinstance(x, dict))
    return content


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


def analyze(cfg, data_uri, jpeg_bytes, hint="", transport=None):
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
        text = _openai(cfg, data_uri, hint, transport)
    return normalize(parse_json(text))
