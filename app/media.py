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


FPS = 30
# Profile encode co dinh cho MOI doan -> concat demuxer -c copy khong vo hinh o cho noi
VIDEO_ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-profile:v", "high",
             "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 2), "-keyint_min", str(FPS * 2),
             "-sc_threshold", "0", "-video_track_timescale", "15360"]
AUDIO_ENC = ["-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]


class MediaError(RuntimeError):
    def __init__(self, msg, log=""):
        super().__init__(msg)
        self.log = log


def _run(cmd, timeout=600):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        err = (p.stderr or "").strip()
        # giu ca dau (nguyen nhan goc) lan cuoi (hau qua)
        short = err if len(err) <= 900 else err[:450] + "\n…\n" + err[-450:]
        raise MediaError("ffmpeg lỗi: %s" % short, log=err)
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
    p = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,duration:stream_disposition=attached_pic",
              "-of", "json", str(path)], timeout=60)
    info = json.loads(p.stdout or "{}")
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), {})
    return {
        "duration": float((info.get("format") or {}).get("duration") or 0),
        "width": v.get("width"),
        "height": v.get("height"),
        "vduration": float(v.get("duration") or 0),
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


def _vnorm(w=TARGET_W, h=TARGET_H, fps=FPS):
    return ("scale=%d:%d:force_original_aspect_ratio=decrease,"
            "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=%d,format=yuv420p" % (w, h, w, h, fps))


def normalize_clip(src, dst, w=TARGET_W, h=TARGET_H, fps=FPS):
    """Dua moi clip ve cung kich thuoc/fps/SAR/GOP/timebase/audio de concat -c copy khong loi."""
    info = probe(src)
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src)]
    if not info["has_audio"]:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    cmd += ["-map", "0:V:0", "-map", "0:a:0" if info["has_audio"] else "1:a:0",
            "-vf", _vnorm(w, h, fps)] + VIDEO_ENC + AUDIO_ENC + [
            "-shortest", "-movflags", "+faststart", str(dst)]
    _run(cmd)
    return dst


def concat_clips(clips, dst, workdir):
    """Che do NHANH: chuan hoa tung doan cung 1 profile roi concat demuxer -c copy (cat thang)."""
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


def _clip_dur(info):
    """Uu tien thoi luong stream video (format duration co the dai hon vi audio)."""
    return max(0.1, float(info.get("vduration") or info["duration"] or 0))


def seam_plan(durations, xfade, trim_sec):
    """
    Tinh thoi luong tung doan sau khi cat frame trung + offset xfade theo THOI LUONG THAT.
    Tra ve (lens, offsets, total, xfade_thuc_te). offsets[k] = thoi diem bat dau chuyen sang doan k+1.
    """
    lens = [max(0.1, d - (trim_sec if i else 0.0)) for i, d in enumerate(durations)]
    x = max(0.0, min(xfade, min(lens) / 2.0 - 0.05)) if len(lens) > 1 else 0.0
    offsets, acc = [], lens[0]
    for L in lens[1:]:
        offsets.append(round(acc - x, 4))
        acc += L - x
    return lens, offsets, round(acc, 4), x


def concat_smooth(clips, dst, xfade=0.3, trim_frames=3, loudnorm=True, w=TARGET_W, h=TARGET_H, fps=FPS):
    """
    Che do MUOT: 1 lan encode duy nhat.
      - chuan hoa tung doan (scale/pad/SAR/fps/yuv420p, audio 44.1k stereo; thieu tieng -> chen im lang)
      - doan 2..n: bo trim_frames frame dau (gan trung frame cuoi doan truoc -> tranh 1 nhip dung hinh)
      - xfade hinh + acrossfade tieng o moi cho noi, offset tinh tu thoi luong that (ffprobe)
      - loudnorm I=-14 TP=-1.5 cho ca track, GOP/timebase co dinh, +faststart
    """
    clips = [str(c) for c in clips]
    infos = [probe(c) for c in clips]
    trim_sec = trim_frames / float(fps)
    lens, offsets, total, x = seam_plan([_clip_dur(i) for i in infos], xfade, trim_sec)

    cmd = [FFMPEG, "-y", "-v", "error"]
    for c in clips:
        # ffmpeg 7.x: thong so frame doi giua chung (mau/kich thuoc/kenh am) -> mac dinh khoi tao lai
        # filtergraph; graph co xfade/acrossfade khong khoi tao lai duoc -> "Error reinitializing
        # filters!". Tat reinit: scale/fps/format/aformat phia sau tu chuan hoa frame.
        cmd += ["-reinit_filter", "0", "-i", c]
    silent = {}
    for i, info in enumerate(infos):
        if not info["has_audio"]:
            silent[i] = len(clips) + len(silent)
            cmd += ["-f", "lavfi", "-t", "%.3f" % (_clip_dur(info) + 1), "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=44100"]

    f = []
    for i, L in enumerate(lens):
        st = trim_sec if i else 0.0
        # ffmpeg 7.x: setpts xoa frame_rate cua link (thanh 1/0) -> xfade tu choi
        # ("inputs needs to be a constant frame rate"). Dat lai fps SAU setpts.
        f.append("[%d:V:0]%s,trim=start=%.4f:duration=%.4f,setpts=PTS-STARTPTS,fps=%d[v%d]"
                 % (i, _vnorm(w, h, fps), st, L, fps, i))
        ain = silent.get(i, i)
        f.append("[%d:a:0]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                 "atrim=start=%.4f,asetpts=PTS-STARTPTS,apad,atrim=duration=%.4f[a%d]"
                 % (ain, st, L, i))
    if len(clips) == 1:
        vlast, alast = "v0", "a0"
    elif x > 0:
        vlast, alast = "v0", "a0"
        for k, off in enumerate(offsets, 1):
            f.append("[%s][v%d]xfade=transition=fade:duration=%.3f:offset=%.4f[vx%d]" % (vlast, k, x, off, k))
            f.append("[%s][a%d]acrossfade=d=%.3f:c1=tri:c2=tri[ax%d]" % (alast, k, x, k))
            vlast, alast = "vx%d" % k, "ax%d" % k
    else:
        ins = "".join("[v%d][a%d]" % (i, i) for i in range(len(clips)))
        f.append("%sconcat=n=%d:v=1:a=1[vc][ac]" % (ins, len(clips)))
        vlast, alast = "vc", "ac"
    if loudnorm:
        f.append("[%s]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout]" % alast)
    else:
        f.append("[%s]anull[aout]" % alast)

    cmd += ["-filter_complex", ";".join(f), "-map", "[%s]" % vlast, "-map", "[aout]"]
    cmd += VIDEO_ENC + AUDIO_ENC + ["-t", "%.4f" % total, "-movflags", "+faststart", str(dst)]
    _run(cmd, timeout=1800)
    return {"duration": total, "xfade": x, "seams": len(offsets)}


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
