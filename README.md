# POV Video Factory

Web app tạo video POV affiliate (TikTok/Shopee, dọc 9:16) từ **một ảnh sản phẩm**:

1. **Tải ảnh** và **tự chọn danh mục, nhập tên sản phẩm** (mặc định, không cần AI). Có thể bật *AI nhận diện ảnh* trong Cài đặt nếu muốn AI tự điền.
2. **Sinh prompt** cho từng clip bằng `app/pov_prompt.py`. Prompt được ghép từ template có sẵn (10 danh mục, mỗi danh mục có góc quay và luật vật lý riêng), không do LLM viết tự do. Bạn sửa được trước khi chạy.
3. **Chọn độ dài video** (15 giây … 5 phút, hoặc tự nhập). App tự tính số clip, rồi **gọi Muse Video** (`muse-video-ext` qua APIMart), mỗi clip tối đa 10 giây:
   - clip 1: ảnh tham chiếu là ảnh sản phẩm (đã đưa về 9:16, nền mờ, không cắt mất sản phẩm)
   - clip k: ảnh tham chiếu là **khung hình cuối của clip k−1** + ảnh sản phẩm
4. **Ghép** các clip bằng ffmpeg thành một video khoảng 39 giây (720×1280, 30 fps). Mặc định có crossfade ở chỗ nối và chuẩn âm lượng.

```
ảnh ──► AI nhận diện ──► prompt ×4 ──► Muse clip 1 ──► frame cuối ──► Muse clip 2 ──► … ──► ffmpeg ghép ──► final.mp4
```

## Chạy

### Docker (homelab / Proxmox)

**Hướng dẫn từng bước lên Proxmox: [docs/DEPLOY-PROXMOX.md](docs/DEPLOY-PROXMOX.md)** (tạo VM, Tailscale, deploy key, script cài 1 lệnh, chạy thử Mock → AI → Muse thật).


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

## Cài đặt API: chọn, dán key, chạy

Vào tab **Cài đặt API**:

1. **Muse:** chọn *Muse Video (APIMart)* → dán key → **Kiểm tra & lưu**. Chọn *Mock* nếu muốn thử luồng không tốn tiền. Có sẵn account Muse (cookie `hatch_sess`) thì chọn *Muse Gateway (muse.exe tự host)* — xem mục dưới.
2. **AI nhận diện:** bấm chọn **OpenAI**, **Google Gemini**, **Anthropic Claude**, **OpenRouter** hoặc *Khác (tương thích OpenAI)* → dán key → **Kiểm tra & lưu**. App tự điền Base URL, kiểm tra key và **tải danh sách model thật** từ nhà cung cấp, chỉ giữ model nhìn được ảnh. Sau đó chọn model trong danh sách.
3. Mỗi nhà cung cấp có link **"Lấy key ở đâu?"**.

Chi tiết:
- Key chỉ được lưu khi kiểm tra thành công, hoặc khi bấm **Lưu tất cả**. Key lưu trên server (`data/settings.json`, quyền 600), trình duyệt chỉ thấy `****1234`.
- Đổi sang nhà cung cấp AI khác mà không dán key mới thì key cũ bị bỏ, để không lỡ gửi key OpenAI sang Gemini.
- Kiểm tra key Muse **không tạo task và không tốn tiền**: app hỏi một task không tồn tại. Trả 401/403 là key sai.
- Base URL và model nằm trong mục **Nâng cao**. Có thể đặt `MUSE_API_KEY` / `VISION_API_KEY` trong `.env`, biến môi trường được ưu tiên hơn file.
- `APP_PASSWORD` bật đăng nhập Basic Auth cho toàn bộ app.

## Độ dài video

Chọn ở trang job (hoặc đặt mặc định trong Cài đặt): 15 giây, 20, 30, 40, 1 phút, 1 phút 30, 2, 3, 5 phút, hoặc **Tùy chỉnh**. App tính số clip sao cho video ra **gần nhất** với độ dài đã chọn, có tính phần hao ở chỗ nối khi ghép Mượt:

```
độ dài thật = N × giây_mỗi_clip − (N − 1) × (crossfade + frame bỏ)
```

| Chọn | Số clip (10 giây/clip, ghép Mượt) | Video ra | Muse tính tiền |
|---|---|---|---|
| 40 giây | 4 | ≈ 38,8 giây | 40 giây |
| 1 phút | 6 | ≈ 58 giây | 60 giây |
| 2 phút | 12 | ≈ 1 phút 56 giây | 120 giây |
| 5 phút | 30 (tối đa) | ≈ 4 phút 48 giây | 300 giây |

Dưới ô chọn có dòng ước tính chi phí, theo giá USD/giây chỉnh trong *Cài đặt → Muse → Nâng cao*. Mặc định 0,0029 USD/giây là giá "Official" trên APIMart lúc viết.

**Vì sao không tạo một lần 60 giây?** Model video tạo cả khối không gian × thời gian cùng lúc. Chi phí tính toán tăng nhanh theo độ dài, dữ liệu huấn luyện phần lớn là clip ngắn, và càng dài thì sản phẩm, tay, logo càng "trôi". Muse giới hạn 2–10 giây mỗi lần gọi, nên video dài = nhiều clip nối nhau:

- clip k nhận **[khung hình cuối của clip k−1, ảnh sản phẩm]**: khung hình cuối giữ liền mạch, ảnh sản phẩm gửi lại ở **mọi** clip để chuỗi dài không bị trôi dần khỏi sản phẩm thật
- prompt của mọi clip dùng chung bối cảnh, nhạc, động vật, trang phục (cùng seed)

Giới hạn: Muse coi ảnh là tham chiếu, không cam kết dùng làm khung hình đầu. Ảnh tĩnh chỉ mang hình dáng, không mang chuyển động (tay đang xoay ở cuối clip trước, clip sau có thể bắt đầu từ trạng thái đứng yên). Chế độ ghép Mượt che phần này bằng cách bỏ frame trùng và crossfade. Video càng dài thì động tác lặp lại càng dễ thấy, nên với video trên 1 phút, hãy đọc lại và thêm biến tấu động tác vào prompt các clip giữa.

## Ghép video: 2 chế độ

| Chế độ | Cách làm | Khi nào dùng |
|---|---|---|
| **Mượt** (mặc định) | Một lần encode: chuẩn hóa từng đoạn (scale/pad/SAR/fps/yuv420p, audio 44.1k stereo, thiếu tiếng thì chèn im lặng) → bỏ 3 frame đầu clip 2..n (gần trùng frame cuối clip trước, tránh nhịp đứng hình) → `xfade` + `acrossfade` 0,3 giây ở mỗi chỗ nối, offset tính từ thời lượng thật đo bằng `ffprobe` → `loudnorm=I=-14:TP=-1.5` | Video đăng TikTok/Shopee |
| **Nhanh** | Encode từng đoạn cùng một profile, rồi concat demuxer `-c copy` | Cần nhanh, chấp nhận cắt thẳng |

Cả hai chế độ đều ghim cố định profile encode: H.264 high, yuv420p, 30 fps, GOP 60 (`-g 60 -keyint_min 60 -sc_threshold 0`), timebase `1/15360`, AAC 44.1 kHz stereo, `+faststart`.

Mỗi chỗ nối ở chế độ Mượt làm video ngắn đi `crossfade + frame bỏ` (mặc định 0,4 giây). Bảng ở mục *Độ dài video* đã tính phần này.

Nút **Ghép lại** trong job ghép lại các clip đã có theo chế độ đang chọn trong Cài đặt, **không gọi Muse**. Dùng để thử Mượt với Nhanh, hoặc đổi độ dài crossfade.

Chưa làm khớp màu tự động giữa các clip (`eq`/`colorbalance`), vì tự khớp histogram dễ làm sai tông màu sản phẩm, đúng thứ prompt đang yêu cầu giữ nguyên.

## Muse API dùng thế nào

- `POST /v1/videos/generations` với `model`, `prompt`, `image_urls` (data URI), `duration`, `aspect_ratio: 9:16`, `resolution: 720p` và header `Idempotency-Key`.
- `GET /v1/tasks/{task_id}`, hỏi lại đến khi `completed`/`failed`. Link video lấy ở `data.result.videos[0].url[0]`.
- Video trên Muse chỉ giữ **72 giờ**. App tải về ngay khi clip xong.
- Muse **tự sinh âm thanh** cho từng clip và không tắt được. Prompt dặn chỉ fade in ở clip đầu và fade out ở clip cuối, để khi ghép không bị hụt tiếng mỗi 10 giây.

### Đường B — tự host `muse.exe` gateway (dùng cookie `hatch_sess` của bạn)

muse.ai **không có public API**. Thứ duy nhất tồn tại là phiên đăng nhập trên web (cookie `hatch_sess`),
và `muse.exe` đã làm sẵn phần khó đó (WSS + Noise tới `hatch.metaaivm.com`, tự gia hạn link, quản lý slot)
rồi mở ra API kiểu OpenAI ở cổng cục bộ. App chỉ nói chuyện HTTP với gateway:

```
App  --HTTP-->  muse.exe (gateway :PORT)  --WSS + Noise-->  muse.ai
                   ^
                   +-- cookie hatch_sess nạp 1 lần qua Admin API
```

**5 bước, làm 1 lần:**

1. Chạy `muse.exe` trên máy Windows. Nó in ra `listen` (cổng) và `admin_key` (`mk_admin_...`).
   Không thấy nữa thì chạy `muse info`.
2. Trong app: **Cài đặt API** → chọn *Muse Gateway* → dán **admin key** → sửa **Base URL** nếu gateway
   không cùng máy với app (ví dụ `http://192.168.1.20:8080`) → bấm **Kiểm tra & lưu**.
   App tự tạo một key riêng cho mình (`mk_live_...`) từ admin key và lưu ở `data/settings.json`.
3. Khung **"Cookie muse.ai"** hiện ra → dán chuỗi `datr=...; sb=...; hatch_sess=...` → **Nạp cookie vào gateway**.
   Lấy ở muse.ai (đã đăng nhập) → F12 → Application → Cookies → `https://muse.ai`.
   Copy cả `datr`, `sb`: gateway dùng chúng để tự gia hạn link, thiếu thì cookie chết sớm.
4. Bấm **Kiểm tra & lưu** lần nữa: phải thấy `Gateway OK · 1/1 account sẵn sàng`.
5. Tạo job như bình thường. Mỗi account chạy được **1 clip song song**, muốn chạy 4 clip cùng lúc thì
   nạp 4 account.

**Cookie không nằm trong app.** Nó đi thẳng từ server này sang gateway (1 lần POST), app không lưu,
trình duyệt không thấy. App chỉ giữ admin key + key app (đều bị che `****` khi trả ra UI).

**Gateway ở máy khác (app chạy Docker/Proxmox, gateway chạy Windows):**

Đây là cấu hình mặc định của repo này. Nhớ 1 điều: **trong container, `127.0.0.1` là chính container**,
không phải máy Windows. Vì vậy ô Base URL **để trống mặc định** và app sẽ cảnh báo nếu bạn nhập loopback
trong khi đang chạy Docker.

**Cách khuyên dùng — Tailscale** (sạch hơn LAN, không mở cổng nào ra LAN):

1. Cài Tailscale trên máy Windows và trên VM Ubuntu, đăng nhập cùng 1 tailnet.
2. Trên máy Windows: `tailscale ip -4` → được `100.x.y.z`.
   - `netstat -ano | findstr :8080` ra `0.0.0.0:8080` → dùng `http://100.x.y.z:8080`.
   - Ra `127.0.0.1:8080` (chỉ nghe loopback) → bọc lại: `tailscale serve --bg http://127.0.0.1:8080`
     rồi dùng `https://<tên-máy>.<tailnet>.ts.net` (bật HTTPS certs trong tailnet settings).
3. Kiểm tra từ trong container trước khi mở UI:

   ```bash
   docker compose exec pov-video-factory python -c "import urllib.request as u;u.urlopen('http://100.x.y.z:8080/api/admin/accounts',timeout=8)"
   ```

   `401` = tới được gateway, chỉ thiếu key (đúng đường). `timeout / refused` = chưa thông đường.
4. Cài đặt API → *Muse Gateway* → Base URL = địa chỉ trên → dán admin key → **Kiểm tra & lưu**.
   Phải ra `Gateway OK ở http://100.x.y.z:8080 · 1/1 account sẵn sàng`.
5. Cố định khỏi nhập lại: thêm `MUSE_GATEWAY_URL=http://100.x.y.z:8080` vào `.env` rồi
   `docker compose up -d` (env thắng giá trị trong UI).

**Cách 2 — LAN IP** (nếu Windows cùng dải với máy Proxmox):

- Base URL = `http://<ip-may-windows>:<cong>`, mở firewall cổng đó **chỉ cho IP của máy chạy app**
  (VM sau NAT thì phía Windows thấy IP của pve, không phải IP VM).
- Gateway chỉ nghe loopback → bắc cầu bằng `netsh interface portproxy` (xem docs/DEPLOY-PROXMOX.md).

**Đừng** port-forward cổng gateway ra Internet: ai vào được cổng là dùng hết account Muse của bạn.
Chỉ LAN hoặc Tailscale/WireGuard giữa 2 máy. Máy Windows ngủ hoặc đổi IP → job gãy giữa chừng:
đặt DHCP reservation, tắt sleep, và cho muse.exe tự chạy lại (Task Scheduler / NSSM).

**Khi có lỗi:**

| Thông báo | Nghĩa |
|---|---|
| `Base URL đang là http://127.0.0.1:8080 — trong container ...` | app chạy Docker nên loopback là chính container → nhập địa chỉ Tailscale của máy Windows |
| `Chưa có Base URL của gateway ...` | ô Base URL đang trống trong khi chạy container |
| `Không kết nối được gateway ở ...` | muse.exe chưa chạy / sai cổng / firewall chặn / Tailscale chưa thông (`tailscale ping`) |
| `... 401: invalid admin key` | dán nhầm key app (`mk_live_`) vào ô admin key |
| `Gateway OK ... nhưng chưa có account` | chưa nạp cookie (bước 3) |
| `... không cái nào sống` | cookie hết hạn → nạp cookie mới hoặc bấm **Gia hạn** |
| `Gateway từ chối key của app` | gateway restart đổi key → bấm **Kiểm tra & lưu** lại (app tự tạo key mới) |

Đường này **không tốn phí theo clip** (dùng hạn mức account của bạn), nhưng phải có 1 máy Windows
chạy `muse.exe` thường trực. `muse.exe` là PE32+ nên **không chạy native trên VPS Linux**;
muốn bỏ Windows thì phải tự port tầng Noise (1–2 tuần, dễ vỡ khi muse đổi).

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
  muse.py        client Muse: APIMart / gateway tự host / mock (cùng 1 interface)
  gateway.py     client cho muse.exe gateway: tạo job, chờ, tải, nạp cookie, pool account
  vision.py      AI nhận diện ảnh (OpenAI-compatible / Anthropic)
  providers.py   danh sách nhà cung cấp, kiểm tra key, tải danh sách model
  media.py       ffmpeg/Pillow: ảnh 9:16, frame cuối, ghép Nhanh/Mượt
  pov_prompt.py  bộ sinh prompt (bản đã sửa lỗi, dùng được cả CLI)
  config.py      cài đặt
  plan.py        độ dài mong muốn → số clip, độ dài thật, ước tính chi phí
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
