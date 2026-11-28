import asyncio
import importlib.util
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .adaptation import compose_prompt, enrich_panel
from .automanga import push_project
from .browser import browser_manager
from .images import export_pages, image_url, job_dir, normalize_image, resolve_asset
from .llm import ModelClient
from .models import NewJob, PanelEdit
from .production import export_documents, qc_report
from .settings import ROOT, load_settings, save_settings
from .store import store
from .workflow import finish_generation, runner, update_panel

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    store.recover()
    yield
    tasks = [task for task in runner.tasks.values() if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="墨镜 · 小说漫画工作台", version="0.2.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.middleware("http")
async def same_origin(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "只接受本地工作台页面发起的操作"}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "跨站操作已拒绝"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@app.exception_handler(ValueError)
async def value_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(KeyError)
async def missing(request, exc):
    return JSONResponse({"detail": "任务或画格不存在"}, status_code=404)


@app.exception_handler(httpx.HTTPError)
async def upstream_error(request, exc):
    logger.warning("Upstream request failed: %s", type(exc).__name__)
    return JSONResponse({"detail": "无法连接上游服务，请检查已保存的地址与服务状态"}, status_code=502)


@app.exception_handler(Exception)
async def internal_error(request, exc):
    logger.error("Unhandled request error: %s", type(exc).__name__, exc_info=True)
    return JSONResponse({"detail": "本地服务操作失败，进度已保存。请查看 data/logs/studio.err.log"}, status_code=500)


@app.get("/")
async def index():
    return FileResponse(ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/api/health")
async def health():
    available = False
    try:
        async with httpx.AsyncClient(timeout=1, trust_env=False) as client:
            available = (await client.get(load_settings().automanga_url + "/api/health")).status_code == 200
    except httpx.HTTPError:
        pass
    return {
        "status": "ok", "version": "0.2.0",
        "graph_available": importlib.util.find_spec("langgraph") is not None,
        "browser_use_available": importlib.util.find_spec("browser_use") is not None,
        "automanga_available": available,
    }


@app.get("/api/settings")
async def settings_get():
    return load_settings().public()


@app.put("/api/settings")
async def settings_put(request: Request):
    try:
        return save_settings(await request.json()).public()
    except ValidationError as exc:
        # Pydantic errors can contain plaintext input; keep them off the response.
        fields = "、".join(str(e["loc"][0]) for e in exc.errors())
        raise ValueError("设置字段不合法：" + fields) from exc


@app.post("/api/settings/test")
async def settings_test(role: Literal["a", "b", "c"] | None = None):
    model_client = ModelClient(load_settings())

    async def test_role(target: str) -> dict:
        try:
            message = await model_client.test(target)
            return {"role": target, "ok": True, "message": message}
        except httpx.HTTPError:
            message = f"智能体 {target.upper()} 无法连接，请检查该模型的 URL 与服务状态"
        except ValueError:
            message = f"智能体 {target.upper()} 测试失败，请检查已保存的 URL、Key、模型名及额度"
        return {"role": target, "ok": False, "message": message}

    targets = [role] if role else ["a", "b", "c"]
    results = await asyncio.gather(*(test_role(target) for target in targets))
    return {
        "ok": all(result["ok"] for result in results),
        "message": "；".join(result["message"] for result in results),
        "results": results,
    }


@app.post("/api/browser/open")
async def browser_open():
    if browser_manager.lock.locked():
        raise ValueError("浏览器正在生成画面，请等待当前任务完成")
    return await browser_manager.open(load_settings().muse_url)


@app.get("/api/browser/status")
async def browser_status():
    return await browser_manager.status()


@app.get("/api/jobs")
async def jobs():
    return {"jobs": store.list()}


@app.get("/api/projects")
async def projects():
    return {"projects": store.projects()}


@app.get("/api/projects/{project_id}")
async def project_get(project_id: str):
    return store.project(project_id)


@app.post("/api/jobs")
async def create_job(values: NewJob):
    if values.mode == "live":
        load_settings().require_agents()
    job = store.create(values.model_dump())
    runner.start(job["id"], "prepare")
    return job


@app.get("/api/jobs/{job_id}")
async def job_get(job_id: str):
    return store.get(job_id)


@app.post("/api/jobs/{job_id}/resume")
async def resume(job_id: str):
    if runner.active(job_id):
        raise ValueError("任务正在执行")

    def reset(current):
        for scene in current["scenes"]:
            if not scene.get("script_approved"):
                scene["review_round"] = 0
                # Re-review existing work first, so user edits are not lost.
                scene["draft_ready"] = any(p["scene_id"] == scene["id"] for p in current["panels"])

    store.update(job_id, reset)
    runner.start(job_id, "prepare")
    return store.get(job_id)


@app.post("/api/jobs/{job_id}/generate")
async def start_generation(job_id: str):
    job = store.get(job_id)
    if not job["panels"] or any(not s.get("script_approved") for s in job["scenes"]):
        raise ValueError("分镜尚未审核通过；请点击「继续脚本」完成审核")
    if qc_report(job)["error_count"]:
        raise ValueError("文字稿存在质检错误，请修正后继续脚本")
    if job["mode"] == "live":
        settings = load_settings()
        settings.browser_config()
        if settings.vision_enabled:
            settings.require_agents(("c",))
    runner.start(job_id, "generate")
    return store.get(job_id)


@app.post("/api/jobs/{job_id}/pause")
async def pause(job_id: str):
    if not runner.active(job_id):
        return store.get(job_id)
    return store.log(job_id, "收到暂停请求，将在当前步骤完成后暂停。", pause_requested=True)


def editable(job_id: str) -> dict:
    if runner.active(job_id):
        raise ValueError("任务正在执行，请暂停后再修改")
    return store.get(job_id)


def find_panel(job, panel_id):
    panel = next((p for p in job["panels"] if p["id"] == panel_id), None)
    if panel is None:
        raise KeyError(panel_id)
    return panel


@app.put("/api/jobs/{job_id}/panels/{panel_id}")
async def edit_panel(job_id: str, panel_id: str, values: PanelEdit):
    job = editable(job_id)
    panel = find_panel(job, panel_id)
    updates = values.model_dump(exclude_none=True)
    if "reference_images" in updates:
        allowed = {ref["path"] for ref in job["references"]}
        if any(ref not in allowed for ref in updates["reference_images"]):
            raise ValueError("请从当前任务已上传的参考图库中选择")
    changed = any(panel.get(k) != v for k, v in updates.items())
    if not changed:
        return job

    def save(current):
        target = find_panel(current, panel_id)
        target.update(updates)
        target["user_edited"] = True
        if "prompt" in updates and updates["prompt"] != panel["prompt"]:
            # Preserve the user's editing verbatim. A later review must not silently
            # replace the edited prompt with its earlier generated version.
            target["art_prompt"] = updates["prompt"]
            target["prompt_manually_edited"] = True
        target["review"] = None
        if target["status"] != "needs_attention":
            target["status"] = "pending"
        for scene in current["scenes"]:
            if scene["id"] == target["scene_id"]:
                scene.update(script_approved=False, draft_ready=True, review_round=0)
                if current.get("schema_version") == 2:
                    enrich_panel(target, scene, current)
                    compose_prompt(current, target)
        current["exports"] = []
        current["documents"] = []
        current["qc"] = None

    result = store.update(job_id, save, status="needs_attention", stage="修改后需重审")
    store.commit_episode(job_id)
    return result


async def upload(job_id: str, file: UploadFile, folder="references") -> dict:
    data = await file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("图片不能超过 20 MB")
    directory = job_dir(job_id) / folder
    directory.mkdir(exist_ok=True)
    token = uuid.uuid4().hex
    temp = directory / (token + ".upload")
    target = directory / (token + ".png")
    try:
        temp.write_bytes(data)
        await asyncio.to_thread(normalize_image, temp, target)
    except Exception as exc:
        raise ValueError("图片无效或尺寸过大，请上传正常的 PNG、JPEG、WebP 图片") from exc
    finally:
        temp.unlink(missing_ok=True)
    return {"name": (file.filename or "参考图")[:160], "path": str(target), "url": image_url(job_id, target)}


@app.post("/api/jobs/{job_id}/references")
async def reference_upload(job_id: str, file: UploadFile):
    editable(job_id)
    record = await upload(job_id, file)
    store.update(job_id, lambda job: job["references"].append(record))
    return record


@app.post("/api/jobs/{job_id}/panels/{panel_id}/image")
async def panel_image_upload(job_id: str, panel_id: str, file: UploadFile):
    job = editable(job_id)
    find_panel(job, panel_id)
    record = await upload(job_id, file, "images")
    store.update(job_id, exports=[])
    return update_panel(job_id, panel_id, image_path=record["path"], image_url=record["url"],
                        status="downloaded", review=None)


@app.post("/api/jobs/{job_id}/panels/{panel_id}/approve")
async def panel_approve(job_id: str, panel_id: str):
    job = editable(job_id)
    panel = find_panel(job, panel_id)
    if panel["status"] not in ("downloaded", "rejected") or not panel.get("image_path"):
        raise ValueError("请先导入或下载图片")
    update_panel(job_id, panel_id, status="approved", review={"approved": True, "issues": [], "manual": True})
    finish_generation(job_id)
    return store.get(job_id)


@app.post("/api/jobs/{job_id}/panels/{panel_id}/retry")
async def panel_retry(job_id: str, panel_id: str):
    job = editable(job_id)
    panel = find_panel(job, panel_id)
    if panel["status"] not in ("needs_attention", "rejected"):
        raise ValueError("该画格无需重试")
    if panel["attempts"] >= load_settings().max_review_rounds:
        raise ValueError("已达到出图次数上限，请提高设置中的次数上限或手动导入结果")
    store.update(job_id, exports=[])
    return update_panel(job_id, panel_id, status="pending", review=None)


@app.post("/api/jobs/{job_id}/export")
async def export(job_id: str):
    job = editable(job_id)
    if any(not scene.get("script_approved") for scene in job["scenes"]):
        raise ValueError("请先完成分镜审核")
    if qc_report(job)["error_count"]:
        raise ValueError("请先修正文字稿质检错误")
    files = await asyncio.to_thread(export_pages, job)
    store.update(job_id, exports=files)
    return {"files": files, "message": "已按分镜版式导出 PDF、ZIP 和 PNG；台词在文字制作页，气泡可到 TT 编辑。"}


@app.post("/api/jobs/{job_id}/automanga")
async def automanga(job_id: str):
    job = editable(job_id)
    if any(not scene.get("script_approved") for scene in job["scenes"]):
        raise ValueError("请先完成分镜审核")
    if qc_report(job)["error_count"]:
        raise ValueError("请先修正文字稿质检错误")
    result = await push_project(load_settings(), job)
    store.update(job_id, automanga_project_id=result["project_id"])
    return result


@app.get("/api/jobs/{job_id}/documents")
@app.post("/api/jobs/{job_id}/documents")
async def documents(job_id: str):
    job = editable(job_id)
    result = await asyncio.to_thread(export_documents, job)
    # Do not attach an old snapshot if another local client edited while files were written.
    records = [{"name": f["name"], "url": f["url"]} for f in result["files"]]
    if (store.get(job_id)["updated_at"] == job["updated_at"]
            and (job.get("qc") != result["qc"] or job.get("documents") != records)):
        job = store.update(job_id, qc=result["qc"], documents=records)
    result["source_updated_at"] = job["updated_at"]
    return result


@app.post("/api/jobs/{job_id}/qc")
async def check_manuscript(job_id: str):
    job = editable(job_id)
    report = qc_report(job)
    return store.update(job_id, qc=report) if report != job.get("qc") else job


@app.get("/assets/{job_id}/{asset_path:path}")
async def asset(job_id: str, asset_path: str):
    store.get(job_id)
    path = resolve_asset(job_id, asset_path)
    suffix = path.suffix.lower()
    production_file = (
        suffix in (".md", ".json")
        and (job_dir(job_id) / "production").resolve() in path.parents
    )
    if not path.is_file() or not (suffix in (".png", ".jpg", ".jpeg", ".webp", ".pdf", ".zip") or production_file):
        raise HTTPException(404, "文件不存在")
    is_export = suffix in (".pdf", ".zip", ".md", ".json")
    return FileResponse(path, filename=path.name if is_export else None)
