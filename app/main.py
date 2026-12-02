# -*- coding: utf-8 -*-
"""POV Video Factory — web app: anh san pham -> AI nhan dien -> prompt -> Muse x N clip -> 1 video."""
import base64
from contextlib import asynccontextmanager
import os
import secrets
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, jobs, plan, providers, vision
from . import pov_prompt as pp

STATIC = Path(__file__).resolve().parent / "static"
MAX_UPLOAD = 15 * 1024 * 1024
APP_USER = os.environ.get("APP_USER", "admin")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")

@asynccontextmanager
async def lifespan(_app):
    config.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    jobs.recover_on_boot()
    yield


app = FastAPI(title="POV Video Factory", lifespan=lifespan)


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    """Dat APP_PASSWORD de khoa app (API key Muse ton tien -> khong de lo ra Internet)."""
    if APP_PASSWORD and request.url.path != "/healthz":
        ok = False
        h = request.headers.get("authorization", "")
        if h.lower().startswith("basic "):
            try:
                u, _, p = base64.b64decode(h[6:]).decode("utf-8").partition(":")
                ok = secrets.compare_digest(u, APP_USER) and secrets.compare_digest(p, APP_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response("Cần đăng nhập", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="POV Video Factory"'})
    return await call_next(request)


def _job_or_404(job_id):
    try:
        return jobs.load(job_id)
    except KeyError:
        raise HTTPException(404, "Không tìm thấy job")


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except KeyError:
        raise HTTPException(404, "Không tìm thấy job")
    except (RuntimeError, ValueError, vision.VisionError) as e:
        raise HTTPException(400, str(e))


@app.get("/healthz")
def healthz():
    return {"ok": True}


# ------------------------------------------------------------ settings
@app.get("/api/settings")
def get_settings():
    return config.public()


@app.put("/api/settings")
def put_settings(body: dict):
    return config.public(config.save(body))


@app.get("/api/providers")
def get_providers():
    from . import gateway
    data = providers.public_presets()
    # UI can biet dang chay trong container de canh bao Base URL loopback (127.0.0.1 = chinh container)
    data["runtime"] = {"in_docker": gateway.in_docker()}
    return data


@app.post("/api/providers/vision/check")
def check_vision(body: dict):
    """Kiem tra key AI + tai danh sach model (khong luu)."""
    return providers.list_vision_models(config.resolve_secret("vision", body))


@app.post("/api/providers/muse/check")
def check_muse(body: dict):
    return providers.test_muse(config.resolve_secret("muse", body))


# --- gateway tu host (muse.exe): quan ly pool account / cookie hatch_sess ---
@app.get("/api/providers/muse/accounts")
def muse_accounts():
    return _guard(providers.muse_accounts, config.load()["muse"])


@app.post("/api/providers/muse/account")
def muse_add_account(body: dict):
    """Nap cookie muse.ai vao gateway. Cookie chi chay server -> gateway, khong luu trong app."""
    return _guard(providers.muse_add_account, config.resolve_secret("muse", body),
                  body.get("cookie") or "", body.get("name") or "acc", body.get("proxy") or "")


@app.post("/api/providers/muse/account/{account_id}/renew")
def muse_renew_account(account_id: str):
    return _guard(providers.muse_renew_account, config.load()["muse"], account_id)


@app.get("/api/plan")
def get_plan(target_sec: int, clip_seconds: Optional[int] = None):
    """Do dai mong muon -> so clip, do dai that, uoc tinh chi phi (theo che do ghep dang chon)."""
    s = config.load()
    c = clip_seconds or s["muse"]["clip_seconds"]
    t = max(2, min(plan.MAX_CLIPS * 10, int(target_sec)))
    out = plan.plan(t, max(2, min(10, int(c))), s["merge"], s["muse"]["price_per_sec"])
    out["choices"] = plan.TARGET_CHOICES
    out["max_sec"] = plan.MAX_CLIPS * 10
    return out


@app.get("/api/categories")
def categories():
    return [{"key": k, "label": vision.CATEGORY_HELP.get(k, k)} for k in pp.CATEGORIES]


# ------------------------------------------------------------ jobs
@app.get("/api/jobs")
def list_jobs():
    return jobs.list_jobs()


@app.post("/api/jobs")
def create_job(image: UploadFile = File(...), hint: str = Form(""), analyze: bool = Form(False),
               name: str = Form(""), category: str = Form(""), shop: str = Form(""),
               details: str = Form(""), outfit: str = Form(""), nails: str = Form("")):
    """Mac dinh KHONG goi AI: nguoi dung chon danh muc + ten, app tao prompt ngay.
    analyze=true -> goi AI nhan dien (can key trong Cai dat)."""
    # def thuong (khong async): FastAPI chay trong threadpool, goi AI khong chan event loop
    data = image.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Ảnh quá lớn (tối đa 15 MB)")
    if not data:
        raise HTTPException(400, "Ảnh rỗng")
    product = None if analyze else {"name": name, "category": category, "shop": shop,
                                    "details": details, "outfit": outfit, "nails": nails}
    job = _guard(jobs.create, data, hint, product)
    if analyze:
        try:
            job = jobs.analyze(job["id"])
        except Exception as e:
            # van giu job: nguoi dung tu nhap thong tin san pham roi tao prompt
            job = jobs.update(job["id"], lambda j: j.update(error="Nhận diện lỗi: %s" % e))
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return _job_or_404(job_id)


@app.post("/api/jobs/{job_id}/analyze")
def reanalyze(job_id: str):
    return _guard(jobs.analyze, job_id)


class EditBody(BaseModel):
    product: Optional[dict] = None
    prompts: Optional[List[Optional[str]]] = None
    clip_count: Optional[int] = None
    clip_seconds: Optional[int] = None
    new_seed: bool = False
    regenerate: bool = False
    target_sec: Optional[int] = None


@app.put("/api/jobs/{job_id}")
def edit_job(job_id: str, body: EditBody):
    return _guard(jobs.edit, job_id, product=body.product, prompts=body.prompts,
                  clip_count=body.clip_count, clip_seconds=body.clip_seconds,
                  new_seed=body.new_seed, regenerate=body.regenerate, target_sec=body.target_sec)


@app.post("/api/jobs/{job_id}/start")
def start_job(job_id: str):
    _guard(jobs.start, job_id)
    return jobs.load(job_id)


@app.post("/api/jobs/{job_id}/remerge")
def remerge_job(job_id: str):
    return _guard(jobs.remerge, job_id)


@app.post("/api/jobs/{job_id}/reset/{index}")
def reset_job(job_id: str, index: int):
    return _guard(jobs.reset_from, job_id, index)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    _guard(jobs.delete, job_id)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/files/{name}")
def job_file(job_id: str, name: str, download: bool = False):
    _job_or_404(job_id)
    if "/" in name or "\\" in name or name.startswith(".") or name == "job.json":
        raise HTTPException(400, "Tên file không hợp lệ")
    f = jobs.job_dir(job_id) / name
    if not f.is_file():
        raise HTTPException(404, "Không có file")
    kw = {"filename": "pov_%s_%s" % (job_id[:6], name)} if download else {}
    return FileResponse(f, **kw)


# ------------------------------------------------------------ frontend
app.mount("/", StaticFiles(directory=str(STATIC), html=True), name="static")


@app.exception_handler(500)
async def _err500(request, exc):
    return JSONResponse({"detail": "Lỗi server: %s" % exc}, status_code=500)
