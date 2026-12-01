# Triển khai POV Video Factory lên Proxmox (chạy thử)

Mô hình: **một VM Ubuntu 24.04 mới** trên host `pve`, nằm sau NAT `vmbr0` (10.10.10.0/24) giống các VM khác. Truy cập **qua Tailscale**, không mở port ra Internet. App chạy bằng Docker Compose.

```
Laptop ──Tailscale──► VM 103 "povfactory" (10.10.10.103, Docker)
                          └─► Internet qua NAT của pve ─► api.apimart.ai (Muse) + API AI nhận diện
```

**Cấu hình VM gợi ý:** 4 vCPU, 4 GB RAM, ổ 40 GB.
- ffmpeg dùng CPU khi ghép video, RAM dùng ít.
- Một video 1 phút 720p cùng các clip con chiếm khoảng 50–80 MB, nên 40 GB đủ cho vài trăm job.

> Thay `103`, `10.10.10.103` và `quang` cho khớp quy ước của bạn. Kiểm tra IP chưa bị VM nào dùng ở bước 1.2.

---

## Bước 0: Chuẩn bị

- [ ] SSH được vào host `pve` (qua Tailscale).
- [ ] Key Muse: tài khoản APIMart có nạp tiền ([trang Muse Video](https://apimart.ai/model/muse-video)).
- [ ] Key AI nhận diện ảnh. Gemini có gói miễn phí, dễ thử nhất: <https://aistudio.google.com/apikey>.
- [ ] Quyền admin repo `zhuwag15/pov-video-factory` trên GitHub để thêm Deploy key, vì repo đang private.

---

## Bước 1: Tạo VM trên `pve`

Chạy trên **host pve** (SSH vào pve, quyền root).

### 1.1 Tải cloud image Ubuntu 24.04

```bash
cd /var/lib/vz/template/iso
wget -nc https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
```

### 1.2 Kiểm tra VMID và IP còn trống

```bash
qm list                                  # 103 chưa có trong danh sách là được
ping -c 2 -W 1 10.10.10.103 || echo "IP trống"
```

### 1.3 Tạo VM

```bash
VMID=103
qm create $VMID --name povfactory --ostype l26 \
  --cores 4 --cpu host --memory 4096 --balloon 0 \
  --net0 virtio,bridge=vmbr0 \
  --scsihw virtio-scsi-single \
  --scsi0 local-lvm:0,import-from=/var/lib/vz/template/iso/noble-server-cloudimg-amd64.img,discard=on,ssd=1,iothread=1 \
  --ide2 local-lvm:cloudinit \
  --boot order=scsi0 \
  --serial0 socket --vga serial0 \
  --agent enabled=1 \
  --onboot 1

qm disk resize $VMID scsi0 40G
```

### 1.4 Cloud-init: user, mật khẩu, IP tĩnh

```bash
qm set $VMID --ciuser quang --cipassword 'DOI-MAT-KHAU-NAY' \
  --ipconfig0 ip=10.10.10.103/24,gw=10.10.10.1 \
  --nameserver 1.1.1.1 --searchdomain lan
```

Muốn đăng nhập bằng SSH key thay cho mật khẩu (nên làm): chép public key của laptop lên pve rồi thêm:

```bash
qm set $VMID --sshkeys /root/laptop.pub
```

### 1.5 Khởi động

```bash
qm start $VMID
sleep 40
ping -c 2 10.10.10.103
```

> Không ping được thì mở *pve → 103 → Console* (dùng serial `xterm.js`) xem quá trình boot. Kiểm tra lại gateway `10.10.10.1`: đây là IP của `vmbr0` trên pve, và các VM khác cũng dùng gateway này.

---

## Bước 2: Vào VM, cài Tailscale

Từ pve:

```bash
ssh quang@10.10.10.103
```

Trong VM:

```bash
# VM ra Internet qua NAT của pve được chưa
curl -sS -o /dev/null -w "%{http_code}\n" https://api.apimart.ai      # ra số bất kỳ (200/404...) là OK

# Tailscale
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --hostname povfactory      # mở link nó in ra để đăng nhập
tailscale ip -4                              # ghi lại IP 100.x.y.z
```

Từ giờ bạn SSH thẳng từ laptop: `ssh quang@povfactory` (bật MagicDNS) hoặc `ssh quang@100.x.y.z`.

---

## Bước 3: Lấy source (repo private, dùng Deploy key chỉ đọc)

Trong VM:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/pov_deploy -N "" -C "povfactory-vm"
cat ~/.ssh/pov_deploy.pub
```

Trên GitHub: **zhuwag15/pov-video-factory → Settings → Deploy keys → Add deploy key**
- Title: `povfactory-vm`
- Key: dán dòng `ssh-ed25519 ...` vừa in
- **Không** tick *Allow write access*

Trong VM:

```bash
cat >> ~/.ssh/config <<'EOF'
Host github-pov
  HostName github.com
  User git
  IdentityFile ~/.ssh/pov_deploy
  IdentitiesOnly yes
EOF
chmod 600 ~/.ssh/config

git clone git@github-pov:zhuwag15/pov-video-factory.git ~/pov-video-factory
```

Lần đầu git hỏi `Are you sure you want to continue connecting` thì gõ `yes`.

---

## Bước 4: Cài và chạy (1 lệnh)

```bash
cd ~/pov-video-factory
bash scripts/setup-ubuntu.sh
```

Script sẽ:
1. Cài Docker và qemu-guest-agent.
2. Tạo `.env` với **mật khẩu web ngẫu nhiên** và in ra màn hình. Ghi lại mật khẩu này.
3. `docker compose up -d --build`. Lần đầu mất khoảng 2–4 phút vì phải tải image Python và ffmpeg.
4. Gọi `/healthz` để kiểm tra, rồi in địa chỉ truy cập.

Kết quả mong đợi ở cuối:

```
App chạy OK: http://10.10.10.103:8000
Qua Tailscale:  http://100.x.y.z:8000  hoặc  http://povfactory:8000
ffmpeg version 7.x ...
```

> Đây là **lần đầu build Docker image**. Môi trường lúc viết code không chạy được Docker, nên bước này chưa được thử trên máy thật. Nếu lỗi, gửi kết quả của `docker compose logs --tail 100`.

---

## Bước 5: Chạy thử trên web

Mở trên laptop (đang bật Tailscale): **http://povfactory:8000**, đăng nhập `admin` / mật khẩu ở bước 4.

### 5.1 Thử không tốn tiền (Mock)

1. **Cài đặt API**:
   - Muse chọn **Mock (clip giả, không tốn tiền)**.
   - AI nhận diện chọn **Không dùng AI**.
   - Bấm **Lưu tất cả**.
2. **Tạo video**: kéo một ảnh sản phẩm vào → **Nhận diện & tạo prompt**. Ở bước này app không gọi AI, bạn tự sửa tên và danh mục.
3. Độ dài: **40 giây** → **Bắt đầu tạo video**. Sau khoảng 30 giây sẽ có video giả: ảnh zoom chậm, có tiếng bíp.
4. Kiểm tra: video phát được, **Tải video** về được, mỗi clip có ảnh "Khung hình cuối".

Bước này xác nhận Docker, ffmpeg, ổ đĩa và giao diện đều chạy.

### 5.2 Thử AI nhận diện thật

1. **Cài đặt API → Nhận diện ảnh** → chọn **Google Gemini** → dán key → **Kiểm tra & lưu**.
   - Hiện "✓ Key hợp lệ — N model. Đã lưu." → chọn model `gemini-2.5-flash`.
2. Tạo job mới với ảnh sản phẩm thật → xem AI điền tên, danh mục, đặc điểm, trang phục có hợp lý không.

### 5.3 Thử Muse thật (tốn khoảng $0,06)

1. **Cài đặt API → Muse** → chọn **Muse Video (APIMart)** → dán key → **Kiểm tra & lưu**. Bước kiểm tra này không tạo video, không tốn tiền.
2. Trong job: **Độ dài video = 20 giây** (2 clip × 10s, khoảng $0,06) → **Bắt đầu tạo video**.
3. Mỗi clip Muse mất vài phút. Theo dõi dòng trạng thái "Clip 1/2: Muse đang tạo…".
4. Xong thì xem kỹ **chỗ nối ở giây thứ 10**. Thử **Ghép lại** sau khi đổi *Cài đặt → Ghép video* giữa **Mượt** và **Nhanh** để so sánh. Việc này không tốn thêm tiền Muse.

Ổn rồi mới chạy video 1 phút trở lên.

### 5.4 Đường B — `muse.exe` gateway trên máy Windows, app trong Docker (qua Tailscale)

Trong container, `127.0.0.1` **là chính container**, không phải máy Windows. Đừng nhập loopback.

1. Máy Windows: cài Tailscale, đăng nhập cùng tailnet với VM → `tailscale ip -4` → `100.x.y.z`.
2. Máy Windows: chạy `muse.exe`, xem cổng + admin key (`muse info`), và kiểm tra nó nghe ở đâu:
   `netstat -ano | findstr :8080`.
   - `0.0.0.0:8080` → dùng `http://100.x.y.z:8080`.
   - `127.0.0.1:8080` → `tailscale serve --bg http://127.0.0.1:8080` rồi dùng
     `https://<tên-máy>.<tailnet>.ts.net` (bật HTTPS certs trong tailnet settings).
3. Trong VM, test đường trước khi mở UI:

   ```bash
   docker compose exec pov-video-factory python -c "import urllib.request as u;u.urlopen('http://100.x.y.z:8080/api/admin/accounts',timeout=8)"
   ```

   `401` = thông đường (chỉ thiếu key). `timeout` = Tailscale/firewall chưa thông.
4. Web app → **Cài đặt API → Muse Gateway** → Base URL = địa chỉ trên → dán admin key → **Kiểm tra & lưu**.
   Kết quả đúng: `Gateway OK ở http://100.x.y.z:8080 · 1/1 account sẵn sàng`.
5. Khung **Cookie muse.ai** hiện ra → dán `datr=...; sb=...; hatch_sess=...` → **Nạp cookie vào gateway**.
6. Cố định: thêm `MUSE_GATEWAY_URL=http://100.x.y.z:8080` vào `.env` → `docker compose up -d`
   (biến môi trường thắng giá trị trong UI, đừng đặt 2 nơi khác nhau).

Máy Windows ngủ / đổi IP → job gãy giữa chừng: đặt DHCP reservation, tắt sleep,
cho muse.exe tự chạy lại (Task Scheduler hoặc NSSM). Đừng port-forward cổng gateway ra Internet.

---

## Vận hành hằng ngày

| Việc | Lệnh (trong VM, thư mục `~/pov-video-factory`) |
|---|---|
| Xem log trực tiếp | `docker compose logs -f` |
| Khởi động lại | `docker compose restart` |
| Cập nhật code mới | `git pull && docker compose up -d --build` |
| Dừng | `docker compose down` (dữ liệu trong `./data` vẫn còn) |
| Xem mật khẩu web | `grep APP_PASSWORD .env` |
| Dung lượng video | `du -sh data/jobs` |
| Dọn job cũ | Xóa trong tab **Lịch sử** (nút *Xóa job*) |

- **Job đang chạy mà VM hoặc container khởi động lại:** job chuyển sang *Lỗi: bị gián đoạn*. Bấm **Chạy tiếp**: task Muse đã gửi sẽ được hỏi lại bằng `task_id` cũ, không tạo task mới.
- **Muse chỉ giữ video 72 giờ.** App tải về ngay khi mỗi clip xong, nên không bị mất.

### Sao lưu

- Cả VM: *pve → Datacenter → Backup* (vzdump) ra Synology NAS, hoặc chạy:
  ```bash
  vzdump 103 --mode snapshot --storage <ten-storage-nas> --compress zstd
  ```
- Chỉ dữ liệu: thư mục `~/pov-video-factory/data`. Trong đó `settings.json` chứa API key, `jobs/` chứa ảnh, clip và video.

---

## Lỗi thường gặp

| Hiện tượng | Kiểm tra |
|---|---|
| Trình duyệt không vào được `povfactory:8000` | Laptop đã bật Tailscale chưa? Nếu MagicDNS tắt thì dùng IP `100.x`. Trong VM chạy `curl localhost:8000/healthz` |
| Hỏi đăng nhập mãi | Sai mật khẩu, xem `grep APP_PASSWORD .env`. Đổi mật khẩu xong phải chạy `docker compose up -d` |
| "Kiểm tra & lưu" báo *Không kết nối được* | VM chưa ra Internet. Chạy `curl -I https://api.apimart.ai` trong VM. Kiểm tra NAT/masquerade của `vmbr0` trên pve và DNS (`resolvectl status`) |
| Báo *API key không hợp lệ (HTTP 401)* | Key sai, hết hạn, hoặc nhầm nhà cung cấp, ví dụ chọn OpenAI nhưng dán key Gemini |
| Clip báo lỗi Muse | Xem dòng lỗi đỏ dưới clip và `docker compose logs`. Lỗi kiểm duyệt nội dung thì sửa prompt rồi **Chạy tiếp** |
| *Hết thời gian chờ task* | Muse đang chậm. Bấm **Chạy tiếp**: app hỏi lại đúng task cũ. Có thể tăng *Chờ tối đa* trong Cài đặt → Muse → Nâng cao |
| Build Docker lỗi khi `pip install` | VM thiếu mạng hoặc DNS. Chạy lại `bash scripts/setup-ubuntu.sh` |
| Hết dung lượng | `df -h`. Xóa job cũ, hoặc tăng ổ: `qm disk resize 103 scsi0 +20G` trên pve rồi `sudo growpart /dev/sda 1 && sudo resize2fs /dev/sda1` trong VM |

---

## (Tùy chọn) Mở ra Internet sau này

Chưa nên làm khi đang chạy thử: key Muse tốn tiền thật. Khi cần:
- **Cloudflare Tunnel** hoặc **Tailscale Funnel**, giữ `APP_PASSWORD`.
- **Không** port-forward thẳng cổng 8000 ra router.
