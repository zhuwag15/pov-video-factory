# -*- coding: utf-8 -*-
"""
Job = 1 anh san pham -> N clip Muse noi tiep -> 1 video dai.

  clip 1: anh tham chieu = anh san pham (da dua ve 9:16)
  clip k: anh tham chieu = [khung hinh cuoi clip k-1, anh san pham]
  xong het: chuan hoa + ghep bang ffmpeg -> final.mp4

Trang thai luu o data/jobs/<id>/job.json -> tat server van "Chay tiep" duoc
(task Muse da tao thi dung lai task_id, khong tao moi/khong mat tien them).
"""
import hashlib
import json
import os
import queue
import random
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import config, media, muse, plan, vision
from . import pov_prompt as pp

REF_ORDER_NOTE = "Ảnh tham chiếu thứ nhất là khung hình cuối đó, ảnh thứ hai là ảnh sản phẩm thật @san-pham."
IMAGE_TAG = "san-pham"
ACTIVE = ("queued", "running")

_locks = {}
_locks_guard = threading.Lock()
_queue = queue.Queue()
_worker = None


def _lock(job_id):
    with _locks_guard:
        return _locks.setdefault(job_id, threading.RLock())


def job_dir(job_id):
    if not job_id or any(c not in "0123456789abcdef" for c in job_id):
        raise KeyError(job_id)
    return config.JOBS_DIR / job_id


def load(job_id):
    f = job_dir(job_id) / "job.json"
    if not f.exists():
        raise KeyError(job_id)
    return json.loads(f.read_text(encoding="utf-8"))


def save(job):
    job["updated_at"] = time.time()
    d = job_dir(job["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "job.json.tmp"
    tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, d / "job.json")
    return job


def update(job_id, fn):
    with _lock(job_id):
        job = load(job_id)
        fn(job)
        return save(job)


def list_jobs():
    out = []
    if config.JOBS_DIR.exists():
        for d in config.JOBS_DIR.iterdir():
            try:
                out.append(load(d.name))
            except (KeyError, ValueError):
                continue
    out.sort(key=lambda j: j.get("created_at", 0), reverse=True)
    return out


def delete(job_id):
    import shutil
    with _lock(job_id):
        job = load(job_id)
        if job["status"] in ACTIVE:
            raise RuntimeError("Job đang chạy, không xóa được.")
        shutil.rmtree(job_dir(job_id))


# ----------------------------------------------------------------- tao job
PRODUCT_FIELDS = ("name", "shop", "category", "details", "outfit", "nails", "accessories", "animal")


def create(image_bytes, hint="", product=None):
    """product (tuy chon): nguoi dung tu nhap -> tao prompt ngay, khong can AI nhan dien."""
    job_id = uuid.uuid4().hex[:16]
    d = job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)
    orig = d / "product_original"
    orig.write_bytes(image_bytes)
    try:
        media.fit_9x16(orig, d / "product_ref.jpg")
    except Exception as e:  # Pillow khong doc duoc
        import shutil
        shutil.rmtree(d, ignore_errors=True)
        raise ValueError("Không đọc được ảnh: %s" % e)
    s = config.load()
    pl = plan.plan(s["muse"]["target_sec"], s["muse"]["clip_seconds"], s["merge"], s["muse"]["price_per_sec"])
    job = {
        "id": job_id,
        "created_at": time.time(),
        "status": "draft",
        "step": "Đã tải ảnh",
        "error": None,
        "hint": hint or "",
        "seed": random.randrange(1 << 30),
        "clip_seconds": s["muse"]["clip_seconds"],
        "clip_count": pl["clip_count"],
        "target_sec": pl["target_sec"],
        "product": {},
        "analysis": None,
        "clips": [],
        "final": None,
    }
    if product is not None:
        p = {k: str(product.get(k) or "").strip() for k in PRODUCT_FIELDS}
        p["name"] = p["name"] or "Sản phẩm"
        p["category"] = p["category"] if p["category"] in pp.CATEGORIES else "khac"
        p["outfit"] = p["outfit"] or s["prompt"]["default_outfit"]
        p["nails"] = p["nails"] or s["prompt"]["default_nails"]
        job["product"] = p
        job["step"] = "Đã tải ảnh · tạo prompt từ thông tin bạn nhập"
        _rebuild_prompts(job, s)
    return save(job)


def analyze(job_id):
    s = config.load()
    d = job_dir(job_id)
    uri, raw = media.small_preview_uri(d / "product_original")
    job = load(job_id)
    meta = {}
    result = vision.analyze(s["vision"], uri, raw, hint=job.get("hint", ""), meta=meta)
    if meta.get("api_style") and s["vision"].get("api_style", "auto") == "auto":
        # dich vu chi nhan Responses API -> ghi nho de lan sau goi thang, khoi thu chat truoc
        config.save({"vision": {"api_style": meta["api_style"]}})

    def fn(j):
        j["analysis"] = result
        p = {k: result.get(k, "") for k in ("name", "category", "details", "outfit", "nails")}
        if not p["outfit"]:
            p["outfit"] = s["prompt"]["default_outfit"]
        if not p["nails"]:
            p["nails"] = s["prompt"]["default_nails"]
        p["shop"] = j["product"].get("shop", "")
        j["product"] = p
        _rebuild_prompts(j, s)
        j["step"] = "Đã nhận diện sản phẩm"
    return update(job_id, fn)


def _make_prompts(job, s=None):
    s = s or config.load()
    n, secs = int(job["clip_count"]), int(job["clip_seconds"])
    ctx = pp.BatchContext(seed=job["seed"], animal_ratio=s["prompt"]["animal_ratio"])
    prod = dict(job["product"], image_tag=IMAGE_TAG, duration_sec=secs)
    out = []
    for i in range(1, n + 1):
        p = pp.build_prompt(prod, ctx=ctx, clip_index=i, total_clips=n, key="job")
        if i > 1:
            p = p.replace(pp.T_CLIP_REF, pp.T_CLIP_REF + " " + REF_ORDER_NOTE, 1)
        out.append(p)
    return out


def _rebuild_prompts(job, s=None):
    prompts = _make_prompts(job, s)
    job["clips"] = [{"index": i, "prompt": p, "task_id": None, "status": "pending",
                     "video": None, "last_frame": None, "error": None}
                    for i, p in enumerate(prompts, 1)]
    job["final"] = None


def edit(job_id, product=None, prompts=None, clip_count=None, clip_seconds=None,
         new_seed=False, regenerate=False, target_sec=None):
    """Sua thong tin san pham / prompt. Sua prompt clip k -> clip k..n phai lam lai."""
    def fn(j):
        if j["status"] in ACTIVE:
            raise RuntimeError("Job đang chạy, đợi xong hoặc lỗi rồi mới sửa.")
        changed_struct = False
        if product is not None:
            j["product"].update({k: str(v) for k, v in product.items() if k in PRODUCT_FIELDS})
        old_n, old_c = j["clip_count"], j["clip_seconds"]
        if clip_seconds is not None:
            j["clip_seconds"] = max(2, min(10, int(clip_seconds)))
        if target_sec is not None:
            s = config.load()
            j["target_sec"] = max(2, min(plan.MAX_CLIPS * 10, int(target_sec)))
            j["clip_count"] = plan.clips_for(j["target_sec"], j["clip_seconds"], s["merge"])
        elif clip_count is not None:
            j["clip_count"] = max(1, min(plan.MAX_CLIPS, int(clip_count)))
        if (j["clip_count"], j["clip_seconds"]) != (old_n, old_c):
            changed_struct = True
        if new_seed:
            j["seed"] = random.randrange(1 << 30)
        if regenerate or changed_struct or new_seed or not j["clips"]:
            _rebuild_prompts(j)
        elif prompts is not None:
            first_changed = None
            for c, p in zip(j["clips"], prompts):
                if p is not None and p.strip() and p.strip() != c["prompt"]:
                    c["prompt"] = p.strip()
                    if first_changed is None:
                        first_changed = c["index"]
            if first_changed is not None:
                for c in j["clips"]:
                    if c["index"] >= first_changed:
                        _reset_clip(c)
                j["final"] = None
        if j["status"] in ("done", "error"):
            j["status"] = "draft"
        j["error"] = None
    return update(job_id, fn)


def _reset_clip(c):
    c.update(task_id=None, status="pending", video=None, last_frame=None, error=None)


def reset_from(job_id, index):
    """Lam lai tu clip index (vd ket qua clip 3 xau)."""
    def fn(j):
        if j["status"] in ACTIVE:
            raise RuntimeError("Job đang chạy.")
        for c in j["clips"]:
            if c["index"] >= int(index):
                _reset_clip(c)
        j["final"] = None
        j["status"] = "draft"
    return update(job_id, fn)


# ----------------------------------------------------------------- chay job
def start(job_id):
    def fn(j):
        if j["status"] in ACTIVE:
            raise RuntimeError("Job đã đang chạy.")
        if not j["clips"]:
            raise RuntimeError("Chưa có prompt. Nhận diện sản phẩm hoặc tạo prompt trước.")
        j["status"] = "queued"
        j["step"] = "Đang xếp hàng"
        j["error"] = None
    update(job_id, fn)
    _ensure_worker()
    _queue.put(job_id)


def _ensure_worker():
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_work_loop, name="muse-worker", daemon=True)
        _worker.start()


def _work_loop():
    while True:
        job_id = _queue.get()
        try:
            run(job_id)
        except Exception as e:  # khong de worker chet
            traceback.print_exc()
            try:
                update(job_id, lambda j: j.update(status="error", error=str(e)))
            except Exception:
                pass
        finally:
            _queue.task_done()


def _idem_key(job_id, clip):
    h = hashlib.sha1(clip["prompt"].encode("utf-8")).hexdigest()[:10]
    return "%s-%d-%s" % (job_id, clip["index"], h)


def run(job_id):
    s = config.load()
    client = muse.make_client(s["muse"])
    d = job_dir(job_id)
    product_ref = d / "product_ref.jpg"

    def setj(**kw):
        return update(job_id, lambda j: j.update(**kw))

    def setc(idx, **kw):
        def fn(j):
            j["clips"][idx - 1].update(**kw)
        return update(job_id, fn)

    job = setj(status="running", step="Bắt đầu", error=None)
    n = len(job["clips"])
    try:
        for clip in job["clips"]:
            i = clip["index"]
            video = d / ("clip_%02d.mp4" % i)
            frame = d / ("frame_%02d.jpg" % i)
            if clip["status"] == "done" and video.exists() and frame.exists():
                continue

            refs = [media.to_data_uri(product_ref)]
            if i > 1:
                prev = d / ("frame_%02d.jpg" % (i - 1))
                if not prev.exists():
                    raise RuntimeError("Thiếu khung hình cuối của clip %d" % (i - 1))
                refs = [media.to_data_uri(prev)] + refs

            task_id = clip.get("task_id")
            if not task_id:
                setj(step="Clip %d/%d: gửi Muse" % (i, n))
                task_id = client.create(clip["prompt"], refs, idempotency_key=_idem_key(job_id, clip))
                setc(i, task_id=task_id, status="processing", error=None)
            else:
                setc(i, status="processing", error=None)

            def tick(st, i=i):
                prog = st.get("progress")
                setj(step="Clip %d/%d: Muse đang tạo (%s%s)" % (
                    i, n, st.get("status") or "...", (", %s%%" % prog) if prog not in (None, "") else ""))

            try:
                res = client.wait(task_id, on_tick=tick)
            except muse.MuseError as e:
                # task hong -> lan "Chay tiep" sau se tao task moi
                setc(i, status="error", error=str(e), task_id=None)
                raise
            except TimeoutError as e:
                setc(i, status="error", error=str(e))  # giu task_id de kiem tra lai
                raise

            setj(step="Clip %d/%d: tải video" % (i, n))
            client.download(res["url"], video)
            info = media.probe(video)
            if not info["has_video"]:
                setc(i, status="error", error="File tải về không phải video", task_id=None)
                raise RuntimeError("Clip %d: file tải về không phải video" % i)

            setj(step="Clip %d/%d: lấy khung hình cuối" % (i, n))
            raw_last = d / ("frame_%02d_raw.jpg" % i)
            media.extract_last_frame(video, raw_last)
            media.fit_9x16(raw_last, frame)
            raw_last.unlink(missing_ok=True)
            setc(i, status="done", video=video.name, last_frame=frame.name, error=None,
                 duration=round(info["duration"], 2))

        merge_clips(job_id, s)

    except Exception as e:
        setj(status="error", error=str(e), step="Lỗi")
        raise


def merge_clips(job_id, s=None):
    """Ghep cac clip da co. Goi lai duoc rieng (doi che do ghep) ma khong goi Muse."""
    s = s or config.load()
    g = s["merge"]
    d = job_dir(job_id)
    job = load(job_id)
    clips = [d / c["video"] for c in job["clips"]]
    n = len(clips)
    tmp = d / "final.tmp.mp4"
    if g["mode"] == "fast":
        update(job_id, lambda j: j.update(step="Đang ghép nhanh %d clip (cắt thẳng)" % n))
        if n == 1:
            media.normalize_clip(clips[0], tmp)
        else:
            media.concat_clips(clips, tmp, d / "tmp")
        info = {"xfade": 0}
    else:
        info = _merge_smooth_with_fallback(job_id, clips, tmp, g, d)
    final = d / "final.mp4"
    os.replace(tmp, final)
    dur = media.probe(final)["duration"]
    mode = info.get("mode", g["mode"])
    merge_info = {"mode": mode, "xfade_sec": info.get("xfade", 0),
                  "trim_frames": g["trim_frames"] if mode == "smooth" else 0,
                  "loudnorm": bool(g["loudnorm"]) if mode == "smooth" else False,
                  "note": info.get("note")}
    step = "Xong" if not info.get("note") else "Xong (%s)" % info["note"]
    return update(job_id, lambda j: j.update(status="done", step=step, final=final.name,
                                             final_duration=round(dur, 2), merge=merge_info))


def _merge_smooth_with_fallback(job_id, clips, tmp, g, d):
    """Muot -> (loi) chuan hoa tung clip roi Muot lai -> (loi) Nhanh. Luon ra video neu co the.
    Log ffmpeg day du ghi vao merge_error.log de chan doan."""
    n = len(clips)
    log = d / "merge_error.log"
    kw = dict(xfade=g["xfade_sec"], trim_frames=g["trim_frames"], loudnorm=g["loudnorm"])
    update(job_id, lambda j: j.update(step="Đang ghép mượt %d clip (crossfade %.2fs, chuẩn âm lượng)" % (n, g["xfade_sec"])))
    try:
        info = media.concat_smooth(clips, tmp, **kw)
        log.unlink(missing_ok=True)
        return info
    except media.MediaError as e1:
        log.write_text("== Lần 1: ghép mượt trực tiếp ==\n%s\n" % (e1.log or e1), encoding="utf-8")

    update(job_id, lambda j: j.update(step="Ghép mượt lỗi — chuẩn hóa từng clip rồi ghép lại"))
    work = d / "tmp"
    work.mkdir(exist_ok=True)
    normed = []
    try:
        for i, c in enumerate(clips, 1):
            nf = work / ("smooth_norm_%02d.mp4" % i)
            media.normalize_clip(c, nf)
            normed.append(nf)
        info = media.concat_smooth(normed, tmp, **kw)
        info["note"] = "đã chuẩn hóa clip trước khi ghép"
        return info
    except media.MediaError as e2:
        with open(log, "a", encoding="utf-8") as f:
            f.write("== Lần 2: chuẩn hóa rồi ghép mượt ==\n%s\n" % (e2.log or e2))
    finally:
        for nf in normed:
            nf.unlink(missing_ok=True)

    update(job_id, lambda j: j.update(step="Ghép mượt vẫn lỗi — chuyển sang ghép nhanh (cắt thẳng)"))
    if n == 1:
        media.normalize_clip(clips[0], tmp)
    else:
        media.concat_clips(clips, tmp, work)
    return {"xfade": 0, "mode": "fast",
            "note": "ghép mượt lỗi nên đã ghép nhanh — xem merge_error.log"}


def remerge(job_id):
    """Ghep lai (vd doi Nhanh <-> Muot) — khong ton tien Muse."""
    def fn(j):
        if j["status"] in ACTIVE:
            raise RuntimeError("Job đang chạy.")
        if not j["clips"] or any(c["status"] != "done" for c in j["clips"]):
            raise RuntimeError("Chưa đủ clip để ghép.")
        j["status"] = "running"
        j["error"] = None
    update(job_id, fn)
    try:
        return merge_clips(job_id)
    except Exception as e:
        update(job_id, lambda j: j.update(status="error", step="Lỗi", error="Ghép lỗi: %s" % e))
        raise RuntimeError("Ghép lỗi: %s" % e)


def recover_on_boot():
    """Server khoi dong lai: job dang chay -> danh dau loi de nguoi dung bam 'Chay tiep'."""
    for j in list_jobs():
        if j["status"] in ACTIVE:
            update(j["id"], lambda x: x.update(
                status="error", step="Bị gián đoạn",
                error="Server khởi động lại khi job đang chạy. Bấm 'Chạy tiếp' — task Muse đã tạo sẽ được dùng lại."))
