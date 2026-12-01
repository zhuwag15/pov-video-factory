# -*- coding: utf-8 -*-
"""Test cho app/pov_prompt.py (port tu pov_prompt_selftest.py + test cho cac loi da sua)."""
import re

from app import pov_prompt as pp

BASE = {
    "name": "Áo thun cotton form rộng",
    "shop": "Shop Test",
    "category": "quan-ao",
    "image_tag": "ao-01",
    "outfit": "quần jean xanh",
    "nails": "sơn nude",
    "duration_sec": 10,
}
SCENE = r"Bối cảnh riêng của .*?: (.*?)\. "
MUSIC = r"Nhạc nền: (.*?) \("
ANIMAL = r"(ĐỘNG VẬT GÓC XA: .{0,140}|KHÔNG có động vật)"


def get(prompt, pat):
    m = re.search(pat, prompt)
    return m.group(1) if m else None


# ---------- port tu selftest goc ----------
def test_10_danh_muc_goc_nhin_rieng():
    lens = {k: v["lens"] for k, v in pp.CATEGORIES.items() if k != "khac"}
    assert len(lens) == 10
    assert len(set(lens.values())) == 10


def test_boi_canh_khong_lap_20_san_pham():
    prods = [dict(BASE, name="SP %02d" % i, image_tag="t%02d" % i) for i in range(20)]
    res = pp.build_prompts(prods, seed=11, clips_per_product=2)
    scenes = [get(it["prompts"][0], SCENE) for it in res]
    assert len(set(scenes)) == 20


def test_4_clip_dung_chung_boi_canh_nhac_thu():
    res = pp.build_prompts([BASE], seed=3, clips_per_product=4)[0]["prompts"]
    for pat in (SCENE, MUSIC, ANIMAL):
        vals = {get(p, pat) for p in res}
        assert len(vals) == 1, pat


def test_clip_sau_co_cau_noi_tiep():
    res = pp.build_prompts([BASE], seed=3, clips_per_product=4)[0]["prompts"]
    assert res[0].startswith(pp.T_CLIP_FIRST)
    for i, p in enumerate(res[1:], 2):
        assert ("Đây là đoạn %d/4" % i) in p
        assert "khung hình cuối của đoạn trước" in p


def test_khoi_danh_muc_dung():
    p = pp.build_prompt(dict(BASE, category="giay"), ctx=pp.BatchContext(seed=1))
    assert pp.CATEGORIES["giay"]["lens"] in p
    assert pp.CATEGORIES["tui-xach"]["lens"] not in p


def test_ti_le_dong_vat_khoang_50():
    ctx = pp.BatchContext(seed=5)
    hits = sum(1 for _ in range(400) if "ĐỘNG VẬT GÓC XA: 1 con" in ctx.next_animal())
    assert 0.38 <= hits / 400.0 <= 0.62


def test_cung_seed_cung_prompt():
    prods = [dict(BASE, name="SP %d" % i) for i in range(3)]
    assert pp.build_prompts(prods, seed=42) == pp.build_prompts(prods, seed=42)


def test_thieu_field_van_chay():
    p = pp.build_prompt({"name": "Sản phẩm tối giản"})
    assert len(p) > 300 and "Sản phẩm tối giản" in p


# ---------- test cho cac loi da sua ----------
def test_danh_muc_la_dung_khoi_khac_khong_phai_giay():
    p = pp.build_prompt({"name": "Nồi chiên", "category": "do-gia-dung", "image_tag": "x"})
    assert pp.CATEGORIES["giay"]["lens"] not in p
    assert "chạm đất" not in p
    assert pp.CATEGORIES["khac"]["lens"] in p


def test_khong_co_cau_random_noi_bo_trong_prompt():
    ctx = pp.BatchContext(seed=5)
    for i in range(50):
        p = pp.build_prompt(dict(BASE, name="SP %d" % i), ctx=ctx)
        assert "RANDOM" not in p and "bốc thăm" not in p
        assert ("ĐỘNG VẬT GÓC XA: 1 con" in p) or ("KHÔNG có động vật" in p)


def test_khong_lap_chu():
    ctx = pp.BatchContext(seed=0)
    for cat in pp.CATEGORIES:
        p = pp.build_prompt(dict(BASE, category=cat), ctx=ctx)
        assert "trang phục/trang phục" not in p
    for _ in range(60):
        assert "mèo mèo" not in ctx.next_animal()


def test_trung_ten_khong_dinh_state():
    res = pp.build_prompts([dict(BASE, name="A"), dict(BASE, name="A")], seed=1)
    a, b = res[0]["prompts"][0], res[1]["prompts"][0]
    assert get(a, SCENE) != get(b, SCENE)
    assert get(a, MUSIC) != get(b, MUSIC)


def test_fade_chi_o_dau_va_cuoi():
    res = pp.build_prompts([BASE], seed=3, clips_per_product=4)[0]["prompts"]
    assert pp.FADE_FIRST in res[0]
    assert pp.FADE_MID in res[1] and pp.FADE_MID in res[2]
    assert pp.FADE_LAST in res[3]
    assert pp.T_CLIP_LAST_END in res[3]
    single = pp.build_prompt(BASE)
    assert pp.FADE_SINGLE in single and pp.T_CLIP_SINGLE in single


def test_khong_tu_khang_dinh_content_id():
    assert "Content ID" not in pp.build_prompt(BASE)


def test_details_tu_ai_duoc_chen():
    p = pp.build_prompt(dict(BASE, details="cổ tròn, logo nhỏ ngực trái"))
    assert "Đặc điểm nhận diện theo ảnh thật: cổ tròn, logo nhỏ ngực trái." in p
