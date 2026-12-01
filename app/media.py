# -*- coding: utf-8 -*-
"""Xu ly anh/video: chuan hoa anh tham chieu 9:16, lay frame cuoi, ghep clip bang ffmpeg."""
import base64
import io
import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"

# Muse: "co anh tham chieu thi video theo ti le anh" -> anh phai dung 9:16
TARGET_W, TARGET_H = 720, 1280
MAX_REF_BYTES = 3 * 1024 * 1024  # Muse gioi han tong 11 MiB cho tat ca anh


class MediaError(RuntimeError):
    pass


def _run(cmd, timeout=600):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise MediaError("ffmpeg loi: %s" % (p.stderr or "")[-800:])
    return p


def fit_9x16(src, dst, w=TARGET_W, h=TARGET_H):
    """Dua anh ve dung 9:16 ma khong cat mat san pham: nen la ban phong to + lam mo cua chinh anh."""
    img = Image.open(src)
    img = ImageOps.exif_transpose(img).convert("RGB")
    bg = ImageOps.fit(img, (w, h), Image.LANCZOS).filter(ImageFilter.GaussianBlur(28))
    fg = img.copy()
    fg.thumbnail((w, h), Image.LANCZOS)
    bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
    save_jpeg(bg, dst)
    return dst


def save_jpeg(img, dst, max_bytes=MAX_REF_BYTES):
    q = 92
    while True:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, optimize=True)
        if buf.tell() <= max_bytes or q <= 50:
            break
        q -= 8
    Path(dst).write_bytes(buf.getvalue())


def to_data_uri(path):
    data = Path(path).read_bytes()
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


def small_preview_uri(path, max_side=1024):
    """Anh nho gui cho AI nhan dien (giam token/chi phi)."""
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii"), buf.getvalue()


def probe(path):
    p = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
              "-of", "json", str(path)], timeout=60)
    info = json.loads(p.stdout or "{}")
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    return {
        "duration": float((info.get("format") or {}).get("duration") or 0),
        "width": v.get("width"),
        "height": v.get("height"),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "has_video": bool(v),
    }


def extract_last_frame(video, dst):
    """Lay khung hinh cuoi cung (doc 1 giay cuoi, ghi de lien tuc -> con lai frame cuoi)."""
    dst = Path(dst)
    if dst.exists():
        dst.unlink()
    _run([FFMPEG, "-y", "-v", "error", "-sseof", "-1", "-i", str(video),
          "-update", "1", "-q:v", "2", str(dst)])
    if not dst.exists() or dst.stat().st_size == 0:
        # video qua ngan -> lay frame dau tien sau khi tua gan het
        _run([FFMPEG, "-y", "-v", "error", "-i", str(video), "-vf", "reverse",
              "-frames:v", "1", "-q:v", "2", str(dst)])
    if not dst.exists():
        raise MediaError("Không lấy được khung hình cuối của %s" % video)
    return dst


def normalize_clip(src, dst, w=TARGET_W, h=TARGET_H, fps=30):
    """Dua moi clip ve cung kich thuoc/fps/codec/audio de ghep khong loi."""
    info = probe(src)
    vf = ("scale=%d:%d:force_original_aspect_ratio=decrease,"
          "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=%d,format=yuv420p" % (w, h, w, h, fps))
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src)]
    if not info["has_audio"]:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    cmd += ["-map", "0:v:0", "-map", "0:a:0" if info["has_audio"] else "1:a:0",
            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2",
            "-shortest", "-movflags", "+faststart", str(dst)]
    _run(cmd)
    return dst


def concat_clips(clips, dst, workdir):
    """Ghep cac clip thanh 1 video. Chuan hoa truoc roi concat demuxer -c copy."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    normed = []
    for i, c in enumerate(clips, 1):
        n = workdir / ("norm_%02d.mp4" % i)
        normalize_clip(c, n)
        normed.append(n)
    lst = workdir / "concat.txt"
    lst.write_text("".join("file '%s'\n" % n.resolve().as_posix().replace("'", "'\\''") for n in normed),
                   encoding="utf-8")
    _run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
          "-c", "copy", "-movflags", "+faststart", str(dst)])
    for n in normed:
        n.unlink(missing_ok=True)
    return dst


def make_mock_clip(ref_image, dst, seconds, label=""):
    """Clip gia (zoom cham tu anh tham chieu + tieng sine) de test pipeline khong ton tien."""
    frames = int(seconds * 30)
    vf = ("scale=%d:%d,zoompan=z='min(zoom+0.0008,1.15)':d=%d:s=%dx%d:fps=30,"
          "drawtext=text='%s':x=20:y=20:fontsize=36:fontcolor=white:box=1:boxcolor=black@0.5"
          % (TARGET_W * 2, TARGET_H * 2, frames, TARGET_W, TARGET_H, label.replace(":", " ").replace("'", "")))
    cmd = [FFMPEG, "-y", "-v", "error", "-loop", "1", "-i", str(ref_image),
           "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
           "-t", str(seconds), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(dst)]
    try:
        _run(cmd)
    except MediaError:
        # ffmpeg khong co drawtext (thieu freetype) -> bo nhan
        cmd[cmd.index("-vf") + 1] = vf.split(",drawtext")[0]
        _run(cmd)
    return dst
