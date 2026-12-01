# POV Video Factory

Web app tạo video POV affiliate (TikTok/Shopee, dọc 9:16) từ **một ảnh sản phẩm**:

1. **Tải ảnh** → AI nhận diện sản phẩm (tên, danh mục, đặc điểm, gợi ý trang phục và màu móng).
2. **Sinh prompt** cho từng clip bằng `app/pov_prompt.py`. Prompt được ghép từ template có sẵn (10 danh mục, mỗi danh mục có góc quay và luật vật lý riêng), không do LLM viết tự do. Bạn sửa được trước khi chạy.
3. **Gọi Muse Video** (`muse-video-ext` qua APIMart) để tạo **4 clip × 10 giây** (chỉnh được):
   - clip 1: ảnh tham chiếu là ảnh sản phẩm (đã đưa về 9:16, nền mờ, không cắt mất sản phẩm)
   - clip k: ảnh tham chiếu là **khung hình cuối của clip k−1** + ảnh sản phẩm
4. **Ghép** các clip bằng ffmpeg thành một video khoảng 40 giây (720×1280, 30 fps, AAC).

```
ảnh ──► AI nhận diện ──► prompt ×4 ──► Muse clip 1 ──► frame cuối ──► Muse clip 2 ──► … ──► ffmpeg ghép ──► final.mp4
```

## Chạy

### Docker (homelab / Proxmox)

```bash
cp .env.example .env        # đặt APP_PASSWORD nếu mở ra ngoài LAN
docker compose up -d --build
# mở http://<ip-may>:8000  →  tab "Cài đặt API"
```

Dữ liệu (cài đặt, ảnh, clip, video) nằm ở `./data`.

### Chạy trực tiếp

Cần Python 3.10+ và `ffmpeg`.

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## Cài đặt API (tab "Cài đặt API")

| Mục | Ghi chú |
|---|---|
| **Muse Video** | Base URL `https://api.apimart.ai`, model `muse-video-ext`. Lấy API key ở APIMart. Chế độ **Mock** tạo clip giả bằng ffmpeg để thử toàn bộ luồng mà không tốn tiền. |
| **AI nhận diện** | Dùng mọi API tương thích OpenAI Chat Completions (OpenAI, Gemini, OpenRouter…) hoặc Anthropic Claude. Có nút mẫu nhanh. Chọn "Không dùng AI" nếu muốn tự nhập thông tin sản phẩm. |

- API key được lưu trên server (`data/settings.json`, quyền 600). Trình duyệt chỉ nhận lại dạng đã che `****1234`.
- Có thể đặt `MUSE_API_KEY` / `VISION_API_KEY` trong `.env`. Biến môi trường được ưu tiên hơn file.
- `APP_PASSWORD` bật đăng nhập Basic Auth cho toàn bộ app.

## Muse API dùng thế nào

- `POST /v1/videos/generations` với `model`, `prompt`, `image_urls` (data URI), `duration`, `aspect_ratio: 9:16`, `resolution: 720p` và header `Idempotency-Key`.
- `GET /v1/tasks/{task_id}`, hỏi lại đến khi `completed`/`failed`. Link video lấy ở `data.result.videos[0].url[0]`.
- Video trên Muse chỉ giữ **72 giờ**. App tải về ngay khi clip xong.
- Muse **tự sinh âm thanh** cho từng clip và không tắt được. Prompt dặn chỉ fade in ở clip đầu và fade out ở clip cuối, để khi ghép không bị hụt tiếng mỗi 10 giây.

## Lỗi giữa chừng, chạy tiếp, làm lại

- Trạng thái job lưu ở `data/jobs/<id>/job.json`. Lỗi mạng, hết thời gian chờ hay restart server đều chạy tiếp được bằng nút **Chạy tiếp**: clip đã xong không bị tạo lại, task Muse đã gửi thì được hỏi lại bằng `task_id` cũ.
- **Sửa prompt clip k** thì clip k..n được đánh dấu làm lại, clip 1..k−1 giữ nguyên.
- Mỗi clip có nút **Làm lại từ clip này** khi kết quả không ưng.
- **Đổi biến thể** dùng seed mới, để đổi bối cảnh, nhạc và động vật.

## Giới hạn cần biết

- Muse dùng ảnh làm *tham chiếu* chứ không cam kết dùng làm *khung hình đầu*. Chỗ nối giữa các clip thường liền nhưng không bảo đảm khớp từng pixel.
- Mỗi clip 10 giây khoảng 0,02–0,03 USD theo bảng giá APIMart lúc viết (tính theo giây). Giá thật xem trên trang APIMart.
- Hàng đợi chạy **từng job một** trong tiến trình (1 worker uvicorn), tránh bắn nhiều request Muse cùng lúc.

## Cấu trúc

```
app/
  main.py        FastAPI: API + phục vụ giao diện
  jobs.py        job, hàng đợi, pipeline nối clip
  muse.py        client Muse (APIMart) + client mock
  vision.py      AI nhận diện ảnh (OpenAI-compatible / Anthropic)
  media.py       ffmpeg/Pillow: ảnh 9:16, frame cuối, ghép clip
  pov_prompt.py  bộ sinh prompt (bản đã sửa lỗi, dùng được cả CLI)
  config.py      cài đặt
  static/        giao diện (HTML/CSS/JS thuần)
tests/           pytest: prompt, API, pipeline mock, parse phản hồi Muse/AI
examples/        products.example.json cho CLI
```

CLI sinh prompt hàng loạt (không gọi Muse):

```bash
python3 -m app.pov_prompt --products examples/products.example.json --clips 4 --out prompts.txt
```

## Test

```bash
pip install pytest
python3 -m pytest -q
```

## Thay đổi so với `pov_prompt.py` gốc

- Danh mục lạ dùng khối "khác" thay vì góc quay giày.
- Không đưa câu hướng dẫn nội bộ "RANDOM… 50%" vào prompt. Video không có thú thì ghi thẳng "KHÔNG có động vật".
- Sửa lặp chữ "trang phục/trang phục", "mèo mèo ta".
- State tính theo từng sản phẩm (id/vị trí), không theo tên. Hai sản phẩm trùng tên không còn dính chung bối cảnh và nhạc.
- Bỏ câu tự khẳng định "đã kiểm không Content ID". Fade nhạc theo vị trí clip. Có câu kết cho clip giữa và clip cuối.
- Thêm trường `details` (đặc điểm do AI nhận diện) vào prompt. CLI luôn ghi seed để tái tạo được.
