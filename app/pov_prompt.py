#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pov_prompt.py — Prompt compiler cho video POV affiliate (TikTok/Shopee), 9:16.

Dung y nguyen tac cua POV Affiliate Factory 1.23.3:
  prompt = template ghep chuoi, KHONG phai LLM sinh ra.
  Cac khoi: [mo dau clip] -> [header video] -> [san pham + anh that]
            -> [goc nhin theo danh muc] -> [rang buoc vat ly]
            -> [trang phuc / mong tay / phu kien] -> [boi canh rieng]
            -> [dong vat goc xa] -> [nhac nen] -> [LUAT CUNG]

  Khac biet duy nhat giua 10 danh muc la 1 khoi (goc nhin + rang buoc).
  Phan con lai giong nhau byte-for-byte.

Muc tieu: thay tang render (Muse -> Zaka/fal/Veo/Runway) ma khong doi pipeline,
va sinh prompt on dinh giua cac clip nho "seed-chain" (ref_image = frame cuoi
clip truoc, cung boi canh, cung trang phuc).

------------------------------------------------------------------
CACH DUNG (thu vien)
------------------------------------------------------------------
    from pov_prompt import BatchContext, build_prompt

    ctx = BatchContext(seed=2026)          # 1 ctx cho ca lo -> khong lap boi canh/nhac/thu
    product = {
        "name": "Giay the thao nu dep chan",
        "shop": "Shop XYZ",
        "image_tag": "giay-01",
        "outfit": "quan jogger be, ao thun trang",
        "nails": "son nude ngan",
        "accessories": "khong",
        "duration_sec": 23,
        "category": "giay",
    }
    prompt = build_prompt(product, ctx=ctx)          # clip 1/1
    # hoac nhieu clip lien mach:
    p1 = build_prompt(product, ctx=ctx, clip_index=1, total_clips=2)
    p2 = build_prompt(product, ctx=ctx, clip_index=2, total_clips=2)

------------------------------------------------------------------
CACH DUNG (CLI)
------------------------------------------------------------------
    python3 pov_prompt.py --demo                      # in 3 prompt mau
    python3 pov_prompt.py --products products.json --out prompts.json
    python3 pov_prompt.py --products products.json --out prompts.txt --format txt
    python3 pov_prompt.py --list-categories

products.json: mang hoac {"products": [...]}, moi phan tu la dict nhu tren
(thieu field nao thi lay default; category mac dinh "giay").

------------------------------------------------------------------
GHI CHU VE DO CHINH XAC
------------------------------------------------------------------
- CATEGORIES: nguyen van tu binary (goc nhin + rang buoc + nhan "giu nguyen").
- Cac cau khung (header, san pham, boi canh, dong vat, nhac, LUAT CUNG): nguyen van.
- Cau "Trang phuc: ..." / "Phu kien: ..." duoc lap lai theo dung nhan cua tung
  danh muc trong binary ("Trang phuc hop voi giay" / "Trang phuc hop voi mon nay"
  / "Phoi cung mon nay") — phan nay binary ghep chuoi dong, khong phai 1 literal.
"""

import argparse
import json
import random
import sys

# ======================================================================
# 1. 10 DANH MUC — nguyen van tu POVFactory.exe
# ======================================================================
# nom          : danh tu co loai tu, dung trong cau "San pham: <nom> ..."
# short        : ten ngan, dung trong "khong doi <short>/trang phuc/boi canh"
# keep         : "giu nguyen <keep>" — chi tiet phai giu theo anh that
# lens         : goc nhin (khoi KHAC NHAU giua cac danh muc)
# outfit_label : nhan cau trang phuc
# nails_hint   : %s thu 2 trong "Mong tay: %s, hop voi trang phuc va %s."
# constraint   : rang buoc vat ly (di lien khoi lens)

CATEGORIES = {
    "giay": {
        "nom": "chiếc giày",
        "short": "giày",
        "keep": "kiểu dáng, màu sắc, chất liệu và chi tiết đặc trưng của giày",
        "lens": (
            "Góc nhìn ngôi thứ nhất từ trên xuống chân mình, mũi giày hướng lên khung hình: "
            "một chiếc giày đang mang ở chân, chiếc còn lại cầm trên tay trái ở góc dưới trái "
            "khung hình, tay xoay rất chậm để khoe mũi, mặt bên, gót và lót giày."
        ),
        "outfit_label": "Trang phục hợp với giày",
        "nails_hint": "đôi giày",
        "constraint": (
            "chân mang giày PHẢI chạm đất, gót chạm sàn, tư thế tự nhiên; "
            "tuyệt đối không giơ chân lơ lửng trên không"
        ),
    },
    "quan-ao": {
        "nom": "món đồ",
        "short": "món đồ",
        "keep": "phom dáng, màu sắc, chất vải và chi tiết đặc trưng của món đồ",
        "lens": (
            "Góc nhìn ngôi thứ nhất từ trên xuống người mình: đang mặc đúng món đồ này, "
            "một tay khẽ kéo vạt hoặc gấu rồi thả ra rất chậm để khoe chất vải, đường may "
            "và phom dáng."
        ),
        "outfit_label": "Phối cùng món này",
        "nails_hint": "món đồ",
        "constraint": (
            "Món đồ PHẢI mặc vừa vặn, tự nhiên trên người, giữ đúng phom và màu; "
            "bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "tui-xach": {
        "nom": "chiếc túi",
        "short": "túi",
        "keep": "kiểu dáng, màu sắc, chất liệu, quai và khóa đặc trưng của túi",
        "lens": (
            "Góc nhìn ngôi thứ nhất từ trên xuống: chiếc túi đặt trên đùi, một tay nâng quai "
            "và xoay túi rất chậm để khoe mặt trước, quai và khóa."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "chiếc túi",
        "constraint": (
            "Túi PHẢI giữ đúng phom và kích thước như ảnh thật, quai và khóa không biến dạng; "
            "bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "vong-co": {
        "nom": "sợi dây chuyền",
        "short": "dây chuyền",
        "keep": "kiểu dáng, màu sắc, độ dài dây và mặt dây đặc trưng",
        "lens": (
            "Góc nhìn ngôi thứ nhất: hai tay cầm sợi dây chuyền đưa ra trước ngực, mặt dây ở "
            "giữa khung hình, tay nghiêng rất chậm để mặt dây bắt sáng, khoe mắt xích và khóa."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "sợi dây chuyền",
        "constraint": (
            "Dây PHẢI liền mạch, mắt xích không đứt và không biến dạng; bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "vong-tay": {
        "nom": "chiếc vòng tay",
        "short": "vòng",
        "keep": "kiểu dáng, màu sắc, chất liệu và chi tiết đặc trưng của vòng",
        "lens": (
            "Góc nhìn ngôi thứ nhất nhìn xuống cổ tay trái đang đeo chiếc vòng, cổ tay đặt yên "
            "trên mặt bàn hoặc đùi, tay phải khẽ xoay vòng rất chậm để khoe mặt vòng và khóa."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "chiếc vòng",
        "constraint": (
            "Vòng PHẢI ôm đúng cổ tay, không xuyên vào da, không biến dạng; bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "dong-ho": {
        "nom": "chiếc đồng hồ",
        "short": "đồng hồ",
        "keep": "kiểu dáng, màu sắc, mặt số và dây đặc trưng của đồng hồ",
        "lens": (
            "Góc nhìn ngôi thứ nhất nhìn xuống cổ tay trái đang đeo đồng hồ, mặt số hướng lên "
            "khung hình, cổ tay nghiêng rất chậm để khoe mặt số, viền và dây."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "chiếc đồng hồ",
        "constraint": (
            "Mặt số PHẢI giữ đúng như ảnh thật, kim và vạch không biến dạng, dây ôm đúng cổ tay; "
            "bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "phu-kien-nu": {
        "nom": "món phụ kiện",
        "short": "phụ kiện",
        "keep": "kiểu dáng, màu sắc, chất liệu và chi tiết đặc trưng của phụ kiện",
        "lens": (
            "Góc nhìn ngôi thứ nhất: tay cầm món phụ kiện đưa ra giữa khung hình, xoay rất chậm "
            "để khoe mặt trước, mặt bên và chi tiết."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "món phụ kiện",
        "constraint": (
            "Phụ kiện PHẢI giữ đúng hình dáng và kích thước như ảnh thật, không biến dạng; "
            "bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "my-pham": {
        "nom": "sản phẩm mỹ phẩm",
        "short": "sản phẩm",
        "keep": "bao bì, màu sắc, nhãn và chữ trên nhãn",
        "lens": (
            "Góc nhìn ngôi thứ nhất: tay trái cầm sản phẩm ngang ngực, nhãn hướng vào máy, "
            "tay xoay rất chậm để khoe mặt trước, mặt bên và nắp."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "sản phẩm",
        "constraint": (
            "Bao bì và nhãn PHẢI giữ đúng như ảnh thật, không chế thêm chữ, "
            "không diễn tả công dụng trước/sau; bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "cham-soc-da": {
        "nom": "sản phẩm chăm sóc da",
        "short": "sản phẩm",
        "keep": "bao bì, màu sắc, nhãn và chữ trên nhãn",
        "lens": (
            "Góc nhìn ngôi thứ nhất: tay trái cầm sản phẩm ngang ngực, nhãn hướng vào máy, "
            "tay xoay rất chậm để khoe bao bì, rồi lấy một lượng nhỏ lên mu bàn tay để thấy kết cấu."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "sản phẩm",
        "constraint": (
            "Bao bì và nhãn PHẢI giữ đúng như ảnh thật, không chế thêm chữ, "
            "không diễn tả hiệu quả trước/sau hay điều trị; bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
    "trang-diem": {
        "nom": "sản phẩm trang điểm",
        "short": "sản phẩm",
        "keep": "bao bì, màu sắc, tông màu và chữ trên bao bì",
        "lens": (
            "Góc nhìn ngôi thứ nhất: tay trái cầm sản phẩm ngang ngực, tay xoay rất chậm để "
            "khoe bao bì, rồi quẹt một đường nhỏ lên mu bàn tay để thấy đúng tông màu."
        ),
        "outfit_label": "Trang phục hợp với món này",
        "nails_hint": "sản phẩm",
        "constraint": (
            "Bao bì và tông màu PHẢI giữ đúng như ảnh thật, không chế thêm chữ; "
            "bàn tay tự nhiên, đủ 5 ngón"
        ),
    },
}

# fallback khi category la — dung "bao bì/hộp" chung cua binary
CATEGORIES["khac"] = {
    "nom": "sản phẩm",
    "short": "sản phẩm",
    "keep": "bao bì, màu sắc, nhãn và chữ trên nhãn",
    "lens": (
        "Góc nhìn ngôi thứ nhất: tay trái cầm sản phẩm ngang ngực, nhãn hướng vào máy, "
        "tay xoay rất chậm để khoe mặt trước, mặt bên và nắp."
    ),
    "outfit_label": "Trang phục hợp với món này",
    "nails_hint": "sản phẩm",
    "constraint": (
        "Bao bì và nhãn PHẢI giữ đúng như ảnh thật, không chế thêm chữ, "
        "không diễn tả công dụng trước/sau; bàn tay tự nhiên, đủ 5 ngón"
    ),
}

DEFAULT_CATEGORY = "giay"

# ======================================================================
# 2. CAU KHUNG — nguyen van tu binary
# ======================================================================
T_CLIP_SINGLE = "Video một đoạn duy nhất, chuyển động chậm, mở và kết thúc tự nhiên."
T_CLIP_FIRST = "Đoạn mở đầu, chuyển động chậm và kết thúc ở tư thế có thể quay tiếp."
T_CLIP_NEXT = "Đây là đoạn %d/%d, dài %d giây, của cùng một video liền mạch."
T_CLIP_MID_END = "Kết thúc đoạn này ở tư thế có thể quay tiếp, không dừng hẳn chuyển động."
T_CLIP_LAST_END = "Đây là đoạn cuối: chuyển động chậm dần và dừng yên, sản phẩm ở giữa khung hình."
T_DETAILS = "Đặc điểm nhận diện theo ảnh thật: %s."
T_CLIP_REF = (
    "Ảnh tham chiếu là khung hình cuối của đoạn trước: quay tiếp đúng từ khung hình đó, "
    "giữ nguyên sản phẩm, tay, bối cảnh, góc máy và ánh sáng."
)
T_HEADER = (
    "Video POV affiliate %d giây, dọc 9:16 (1080x1920), theo format gốc TikTok của skill "
    "Video POV thời trang: CHỈ 1 cảnh, 1 góc máy cố định, không cắt, không đổi %s/trang phục/"
    "bối cảnh, không đi lại."
)
T_PRODUCT = (
    'Sản phẩm: %s "%s"%s, dùng đúng ảnh sản phẩm thật @%s làm tham chiếu, giữ nguyên %s; '
    "tuyệt đối không thay bằng sản phẩm tưởng tượng khác."
)
T_REF_STRICT = (
    'Tham chiếu bắt buộc: dùng đúng ảnh sản phẩm thật @%s của sản phẩm "%s", giữ nguyên '
    "kiểu dáng, màu sắc, chi tiết của sản phẩm thật, không thay bằng sản phẩm tưởng tượng."
)
T_NAILS = "Móng tay: %s, hợp với trang phục và %s."
T_BG = "Bối cảnh riêng của %s (không lặp lại với %s trong lô): %s."
# Muse tu sinh am thanh cho tung doan. Khi ghep nhieu doan, chi fade in o doan dau va
# fade out o doan cuoi, de khong bi hut tieng moi 10 giay.
T_MUSIC = (
    "Nhạc nền: %s (nhạc không lời), %s, âm lượng vừa phải, giữ cùng giai điệu và nhịp trong "
    "cả video. Không chữ cháy, không giá, không CTA, không voiceover trong video."
)
FADE_SINGLE = "fade in 1 giây đầu, fade out 2 giây cuối"
FADE_FIRST = "fade in 1 giây đầu, không fade out ở cuối đoạn"
FADE_MID = "không fade in, không fade out (nối liền đoạn trước và sau)"
FADE_LAST = "không fade in, fade out 2 giây cuối"
T_MUSIC_DEMO = (
    "Nhạc nền: %s (bài demo có bản quyền, chỉ dùng cho bản demo nội bộ, không khẳng định "
    "an toàn Content ID khi đăng công khai), fade in 1 giây đầu, fade out 2 giây cuối, "
    "âm lượng vừa phải. Không chữ cháy, không giá, không CTA, không voiceover trong video."
)
# Ban goc dua cau "RANDOM ... 50%..." (huong dan noi bo) vao prompt -> model video co the
# tu them thu. Khi da boc tham "khong co thu" thi noi thang voi model.
T_ANIMAL_NONE = "KHÔNG có động vật trong khung hình."
T_ANIMAL_ONE = (
    "ĐỘNG VẬT GÓC XA: 1 con %s %s màu %s, %s, %s. Thú chỉ ở nền góc xa, rất nhỏ trong khung, "
    "không che sản phẩm, không nhìn thẳng vào máy; giữ đúng 1 con này trong cả video. "
    "LUẬT CỨNG vẫn áp dụng: vật đang di chuyển có hướng chỉ đi xuôi đúng 1 lần rồi "
    "nằm/ngồi/đậu yên, tuyệt đối không ping-pong, không lặp lại chuyển động."
)
T_HARD_1 = (
    "LUẬT CỨNG: không ghép ping-pong tới-lui cho bất kỳ chuyển động có hướng nào trong "
    "khung hình (vật đang chạy chỉ đi xuôi 1 lần rồi nằm/ngồi yên)."
)
T_HARD_2 = "LUẬT CỨNG: %s; không ghép ping-pong cho chuyển động có hướng (vật chạy chỉ đi xuôi 1 lần rồi nằm/ngồi yên)."
T_VIDEO_ONLY = (
    "(Chỉ tạo VIDEO. Nếu công cụ tạo video báo lỗi, hãy trả lời nguyên văn mã lỗi và thông "
    "báo lỗi rồi dừng; không tạo ảnh tĩnh hay phương án thay thế.)"
)
T_MOTION = "Chuyển động mượt, ánh sáng tự nhiên, cảm giác quay thật bằng điện thoại."

# meta-prompt cua nut improvePrompt (nguyen van)
IMPROVE_PROMPT = (
    "Bạn là người viết prompt video POV quảng cáo sản phẩm cho TikTok/Shopee.\n"
    "Viết lại prompt dưới đây cho rõ ràng, sinh động và dễ tạo video đẹp hơn: góc quay POV "
    "từ mắt người cầm sản phẩm, ánh sáng, chuyển động tay, chi tiết chất liệu.\n"
    "- KHÔNG tạo video, KHÔNG tạo ảnh, KHÔNG gọi công cụ nào. Chỉ trả lời bằng văn bản.\n"
    "- Chỉ trả về đúng prompt mới, không lời chào, không giải thích, không đặt trong dấu "
    "ngoặc hay khối code.\n\n"
    "%s"
)

# ======================================================================
# 3. THU VIEN BOI CANH / DONG VAT / NHAC
# ======================================================================
SCENES = [
    "bàn gỗ sáng màu cạnh cửa sổ, nắng xiên nhẹ, nền trắng sạch",
    "mặt bàn đá trắng bóng, tường trắng, ánh sáng mềm từ bên trái",
    "thảm linen màu kem trên sàn gỗ, ánh sáng ban ngày tán xạ",
    "bàn trang điểm gỗ óc chó, gương mờ phía sau, đèn vàng ấm",
    "ghế sofa vải bố màu be, cửa sổ lớn, hậu cảnh mờ",
    "bàn bếp đá granite sáng, tủ trắng, ánh sáng trên cao",
    "sàn gỗ sồi, tường trắng, một chậu cây nhỏ ở góc xa",
    "bàn làm việc tối giản, tường xám nhạt, nắng chiều ấm",
    "khăn trải giường trắng, ánh sáng cửa sổ buổi sáng",
    "mặt bàn mây tre, tường vôi trắng, ánh sáng tự nhiên dịu",
    "bàn kính trong suốt, hậu cảnh trắng mờ, ánh sáng studio mềm",
    "kệ gỗ thấp, tường kem, đèn tròn phía sau tạo quầng sáng nhẹ",
    "sàn gạch bông sáng, tường trắng, nắng qua rèm voan",
    "bàn ăn gỗ sáng, khăn linen xám nhạt, cửa sổ lớn hậu cảnh",
    "góc ban công, lan can trắng mờ, ánh sáng ban ngày",
    "mặt bàn đá đen mờ, tường xám, ánh sáng một chiều",
    "bàn gỗ trắng sữa, hậu cảnh tường trắng trơn, không chi tiết",
    "sàn gỗ tối, thảm trắng, ánh sáng ấm từ đèn bàn",
    "bàn phấn gỗ sáng, hậu cảnh mờ, ánh sáng khuếch tán",
    "mặt bàn xi măng mịn, tường trắng, nắng chéo nhẹ",
]

SCENE_MODIFIERS = [
    "ánh sáng chiều ấm hơn một chút",
    "ánh sáng ban mai dịu hơn",
    "góc máy hơi cao hơn",
    "góc máy hơi thấp hơn",
    "hậu cảnh xa hơn, mờ hơn",
    "đèn trời tán xạ mạnh hơn",
]

ANIMALS = [
    # (loai, giong, mau, hoat dong, vi tri)
    ("chó", "corgi con", "vàng trắng", "nằm chơi yên tĩnh", "ở nền góc xa"),
    ("chó", "poodle con", "trắng kem", "ngồi yên nhìn quanh", "ở nền góc xa"),
    ("mèo", "Anh lông ngắn", "xám", "nằm cuộn tròn", "ở nền góc xa"),
    ("mèo", "ta", "vàng nhạt", "đi qua chậm rồi nằm yên", "ở nền góc xa"),
    ("chuột hamster", "lông mượt", "nâu vàng", "ngồi yên nhấm nháp hạt", "trong góc lồng nhỏ ở nền"),
    ("vẹt", "cảnh nhỏ", "xanh lá", "nhấm hạt kê rồi đậu yên", "trên giá nhỏ ở nền"),
]

MUSIC_LIBRARY = [
    "Lofi Girl Dreams",
    "Chill Piano Morning",
    "Soft Acoustic Breeze",
    "City Pop Light",
    "Gentle Guitar Loop",
    "Warm Vinyl Lofi",
    "Sunny Ukulele",
    "Mellow Cafe Jazz",
    "Bedroom Pop Loop",
    "Rainy Window Piano",
    "Tropical House Light",
    "Dreamy Ambient Pad",
    "Playful Marimba",
    "Slow R&B Groove",
    "Bright Electro Pop",
    "Minimal Beat Clean",
]

# dong vat kieu co dinh (giong cau trong binary)
ANIMAL_FIXED = {
    "meo": "Ở nền góc xa, thỉnh thoảng có một chú mèo nhỏ đi qua hoặc nằm chơi yên tĩnh, "
           "rất nhỏ trong khung, chỉ xuất hiện đi xuôi một lần, không lặp lại, không đi ngược.",
    "cho": "Ở nền góc xa, thỉnh thoảng có một chú chó nhỏ chạy chơi hoặc nằm chơi yên tĩnh, "
           "rất nhỏ trong khung, chỉ xuất hiện đi xuôi một lần, không lặp lại, không đi ngược.",
}

# ======================================================================
# 4. BATCH CONTEXT — chong trung trong cung 1 lo
# ======================================================================
class BatchContext(object):
    """Giu trang thai cua ca lo: boi canh / nhac / dong vat khong lap, seed on dinh."""

    def __init__(self, seed=None, scenes=None, music=None, animal_ratio=0.5):
        self.seed = seed if seed is not None else random.randrange(1 << 30)
        self.rng = random.Random(self.seed)
        self.scenes = list(scenes or SCENES)
        self.music = list(music or MUSIC_LIBRARY)
        self.animal_ratio = animal_ratio
        self._scene_pool = []
        self._music_pool = []
        self._animal_pool = list(ANIMALS)
        self.used_scenes = []
        self.used_music = []
        self.used_animals = []
        self._prod = {}          # state theo tung san pham (boi canh/nhac/thu giu nguyen giua cac clip)

    def product_state(self, key):
        """Boi canh + nhac + dong vat cua 1 san pham: tinh 1 lan, dung cho moi clip."""
        if key not in self._prod:
            self._prod[key] = {}
        return self._prod[key]

    # boi canh: moi clip 1 boi canh khac nhau; het boi canh goc thi them bien the
    # anh sang de khong bao gio lap y nguyen trong cung lo
    def next_scene(self):
        if not self._scene_pool:
            self._scene_pool = list(self.scenes)
            self.rng.shuffle(self._scene_pool)
            if self._scene_pool and self.used_scenes and self._scene_pool[-1] == self.used_scenes[-1]:
                self._scene_pool.insert(0, self._scene_pool.pop())
        base = self._scene_pool.pop()
        s = base
        if s in self.used_scenes:
            mod = [m for m in SCENE_MODIFIERS if ("%s, %s" % (base, m)) not in self.used_scenes]
            if mod:
                s = "%s, %s" % (base, self.rng.choice(mod))
            else:
                s = "%s, %s" % (base, "góc máy hơi cao, nền sạch hoàn toàn")
        self.used_scenes.append(s)
        return s

    def next_music(self):
        if not self._music_pool:
            self._music_pool = list(self.music)
            self.rng.shuffle(self._music_pool)
        m = self._music_pool.pop()
        self.used_music.append(m)
        return m

    def next_animal(self):
        """50% khong co dong vat; 50% co 1 con (loai ngau nhien)."""
        if self.rng.random() >= self.animal_ratio:
            return T_ANIMAL_NONE
        if not self._animal_pool:
            self._animal_pool = list(ANIMALS)
            self.rng.shuffle(self._animal_pool)
        sp, breed, color, action, pos = self._animal_pool.pop()
        self.used_animals.append((sp, breed, color))
        return T_ANIMAL_ONE % (sp, breed, color, action, pos)


# ======================================================================
# 5. BUILD PROMPT
# ======================================================================
def _cat(category):
    """Danh muc la -> khoi 'khac' (ban goc roi ve 'giay', sinh luat chan cham dat cho noi chien)."""
    key = (category or "").strip().lower()
    if not key:
        key = DEFAULT_CATEGORY
    return CATEGORIES.get(key, CATEGORIES["khac"])


def product_key(product, index=None):
    """Khoa state cua 1 san pham. Ban goc dung name -> 2 san pham trung ten bi chung boi canh."""
    p = product or {}
    if p.get("id"):
        return "id:%s" % p["id"]
    if index is not None:
        return "idx:%d" % index
    return "k:%s|%s|%s" % (p.get("name"), p.get("image_tag"), p.get("category"))


def _sent(x):
    """Chuan hoa 1 cau: viet hoa dau cau, dam bao ket thuc bang dau cham."""
    x = (x or "").strip()
    if not x:
        return ""
    x = x[0].upper() + x[1:]
    if not x.endswith((".", "!", "?")):
        x += "."
    return x


def build_prompt(product, ctx=None, category=None, clip_index=1, total_clips=1, key=None):
    """
    product: dict (id, name, shop, image_tag, outfit, nails, accessories, details,
                   scene, animal, music, duration_sec, category)
    ctx    : BatchContext — truyen cung 1 ctx cho ca lo de khong trung boi canh/nhac.
    key    : khoa state san pham (mac dinh: id, hoac name|image_tag|category).
    Tra ve: str prompt hoan chinh.

    Cung 1 san pham, nhieu clip: boi canh / nhac / dong vat giu nguyen (dung 1 video
    lien mach), chi khac cau mo/ket doan, cau anh tham chieu va cach fade nhac.
    """
    ctx = ctx or BatchContext()
    p = dict(product or {})

    cat = _cat(category or p.get("category"))

    name = (p.get("name") or "sản phẩm").strip()
    shop = (p.get("shop") or "").strip()
    has_real_img = bool((p.get("image_tag") or "").strip())
    image_tag = (p.get("image_tag") or "").strip() or "anh-san-pham"
    outfit = (p.get("outfit") or "").strip()
    nails = (p.get("nails") or "").strip()
    accessories = (p.get("accessories") or "").strip()
    details = (p.get("details") or "").strip().rstrip(".")
    duration = int(p.get("duration_sec") or 23)
    total_clips = max(1, int(total_clips or 1))
    clip_index = max(1, min(int(clip_index or 1), total_clips))
    is_last = clip_index == total_clips

    # state dung chung cho ca san pham
    st = ctx.product_state(key or product_key(p))

    # 1) mo dau clip
    if total_clips == 1:
        parts = [T_CLIP_SINGLE]
    elif clip_index == 1:
        parts = [T_CLIP_FIRST]
    else:
        parts = [T_CLIP_NEXT % (clip_index, total_clips, duration), T_CLIP_REF]

    # 2) header video
    parts.append(T_HEADER % (duration, cat["short"]))

    # 3) san pham + anh that
    if has_real_img:
        suffix = (", shop %s" % shop) if shop else ""
        parts.append(T_PRODUCT % (cat["nom"], name, suffix, image_tag, cat["keep"]))
    else:
        parts.append(T_REF_STRICT % (image_tag, name))
    if details:
        parts.append(T_DETAILS % details)

    # 4) goc nhin + rang buoc (khoi DUY NHAT khac nhau giua cac danh muc)
    parts.append(_sent(cat["lens"]))
    parts.append("LUẬT CỨNG: " + _sent(cat["constraint"]))

    # 5) trang phuc / mong tay / phu kien
    if outfit:
        parts.append(_sent("%s: %s" % (cat["outfit_label"], outfit)))
    if nails:
        parts.append(_sent(T_NAILS % (nails, cat["nails_hint"])))
    if accessories and accessories.lower() not in ("khong", "không", "none", "0"):
        parts.append(_sent("Phụ kiện: %s" % accessories))

    # 6) boi canh rieng — giu nguyen cho moi clip cua cung san pham
    if "scene" not in st:
        scene = (p.get("scene") or "").strip()
        if scene:
            if scene not in ctx.used_scenes:
                ctx.used_scenes.append(scene)
        else:
            scene = ctx.next_scene()
        st["scene"] = scene
    scene = st["scene"]
    others = [x for x in ctx.used_scenes if x != scene]
    prev = others[-1] if others else "các clip khác"
    parts.append(_sent(T_BG % (cat["short"], prev, scene)))

    # 7) dong vat goc xa — quyet 1 lan cho ca san pham
    if "animal_line" not in st:
        mode = (p.get("animal") or "").strip().lower()
        if mode in ANIMAL_FIXED:
            line = ANIMAL_FIXED[mode]
        elif mode in ("khong", "không", "none"):
            line = T_ANIMAL_NONE
        elif mode and mode != "random":
            line = _sent("ĐỘNG VẬT GÓC XA: %s" % mode)
        else:
            line = ctx.next_animal()
        st["animal_line"] = line
    parts.append(st["animal_line"])

    # 8) nhac nen — 1 bai cho ca video, fade theo vi tri doan
    if "music" not in st:
        st["music"] = (p.get("music") or "").strip() or ctx.next_music()
    if total_clips == 1:
        fade = FADE_SINGLE
    elif clip_index == 1:
        fade = FADE_FIRST
    elif is_last:
        fade = FADE_LAST
    else:
        fade = FADE_MID
    parts.append(T_MUSIC % (st["music"], fade))

    # 9) luat cung + cau ket doan
    parts.append(T_HARD_1)
    parts.append(T_MOTION)
    if total_clips > 1:
        parts.append(T_CLIP_LAST_END if is_last else T_CLIP_MID_END)

    return " ".join(x.strip() for x in parts if x and x.strip())


def build_prompts(products, seed=None, clips_per_product=1, **ctx_kw):
    """Sinh prompt cho ca lo. Tra ve list dict {name, category, clips, prompts:[...]}."""
    ctx = BatchContext(seed=seed, **ctx_kw) if not isinstance(seed, BatchContext) else seed
    out = []
    for idx, prod in enumerate(products):
        total = int(prod.get("clips") or clips_per_product or 1)
        key = product_key(prod, idx)
        prompts = [
            build_prompt(prod, ctx=ctx, clip_index=i, total_clips=total, key=key)
            for i in range(1, total + 1)
        ]
        out.append({
            "name": prod.get("name", ""),
            "category": prod.get("category", DEFAULT_CATEGORY),
            "clips": total,
            "prompts": prompts,
        })
    return out


def build_improve_prompt(prompt):
    """Boc prompt theo meta-prompt cua nut improvePrompt."""
    return IMPROVE_PROMPT % prompt


# ======================================================================
# 6. CLI
# ======================================================================
DEMO_PRODUCTS = [
    {
        "name": "Giày sneaker nữ đế cao 5cm",
        "shop": "Sneaker House",
        "category": "giay",
        "image_tag": "giay-01",
        "outfit": "quần jogger be, áo thun trắng",
        "nails": "sơn nude ngắn",
        "duration_sec": 23,
    },
    {
        "name": "Túi xách da mini khóa kim loại",
        "shop": "Leather Mini",
        "category": "tui-xach",
        "image_tag": "tui-01",
        "outfit": "áo sơ mi lụa trắng, quần âu đen",
        "nails": "sơn đỏ rượu",
        "duration_sec": 20,
    },
    {
        "name": "Sữa rửa mặt dịu nhẹ 150ml",
        "shop": "Skin Lab",
        "category": "cham-soc-da",
        "image_tag": "skincare-01",
        "outfit": "áo thun cotton trắng",
        "nails": "sơn trong suốt",
        "duration_sec": 23,
    },
]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sinh prompt video POV affiliate 9:16")
    ap.add_argument("--products", help="file JSON danh sach san pham")
    ap.add_argument("--out", help="file ket qua (.json hoac .txt)")
    ap.add_argument("--format", choices=["json", "txt"], default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--clips", type=int, default=1, help="so clip lien mach / san pham")
    ap.add_argument("--demo", action="store_true", help="in 3 prompt mau")
    ap.add_argument("--list-categories", action="store_true")
    args = ap.parse_args(argv)

    if args.list_categories:
        for k, v in CATEGORIES.items():
            print("%-12s %s" % (k, v["lens"][:70] + "..."))
        return 0

    if args.demo or not args.products:
        products = DEMO_PRODUCTS
    else:
        with open(args.products, encoding="utf-8") as f:
            data = json.load(f)
        products = data.get("products") if isinstance(data, dict) else data

    seed = args.seed if args.seed is not None else random.randrange(1 << 30)
    res = build_prompts(products, seed=seed, clips_per_product=args.clips)

    if not args.out:
        for item in res:
            print("=" * 72)
            print("#", item["name"], "|", item["category"])
            for i, pr in enumerate(item["prompts"], 1):
                print("--- clip %d/%d ---" % (i, len(item["prompts"])))
                print(pr)
        return 0

    fmt = args.format or ("json" if args.out.endswith(".json") else "txt")
    with open(args.out, "w", encoding="utf-8") as f:
        if fmt == "json":
            json.dump({"seed": seed, "items": res}, f, ensure_ascii=False, indent=2)
        else:
            for item in res:
                f.write("=" * 72 + "\n# %s | %s\n" % (item["name"], item["category"]))
                for i, pr in enumerate(item["prompts"], 1):
                    f.write("--- clip %d/%d ---\n%s\n\n" % (i, len(item["prompts"]), pr))
    print("OK -> %s (%d san pham, %d prompt, seed=%d)" % (
        args.out, len(res), sum(len(x["prompts"]) for x in res), seed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
