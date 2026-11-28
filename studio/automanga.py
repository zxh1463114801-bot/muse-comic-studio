import httpx

from .images import composition, lettering, resolve_asset
from .settings import Settings
from .store import store


def template_for(spec: dict, assets: dict[str, str]) -> dict:
    """Prebound images avoid TT's row-bucket slot reordering (notably L03)."""
    width, height = spec["width"], spec["height"]
    elements = []
    for picture in spec["pictures"]:
        x, y, w, h = picture["box"]
        elements.append({"type": "image", "src": assets[picture["panel_id"]],
                         "x": x / width * 100, "y": y / height * 100,
                         "width": w / width * 100, "height": h / height * 100})
    for index, line in enumerate(spec["lines"]):
        if line:
            elements.append({"type": "text", "content": line, "x": 60 / width * 100,
                             "y": (110 + index * 36) / height * 100,
                             "width": 1460 / width * 100, "height": 36 / height * 100,
                             "fontSize": 24, "textAlign": "left", "color": "#283b40"})
    return {"kind": "custom", "width": width, "height": height, "elements": elements}


async def push_project(settings: Settings, job: dict) -> dict:
    specs = composition(job)  # validates completeness and exact page membership
    ready = job["panels"]
    async with httpx.AsyncClient(base_url=settings.automanga_url, timeout=120, trust_env=False) as client:
        project_id = job.get("automanga_project_id")
        if not project_id:
            response = await client.post("/api/agent/projects", json={"name": job["title"]})
            response.raise_for_status()
            body = response.json()
            project_id = body.get("project_id") or body.get("id") or body.get("project", {}).get("id")
            if not project_id:
                raise ValueError("漫画工作台未返回项目编号")
            store.update(job["id"], automanga_project_id=project_id)
        response = await client.get(f"/api/agent/projects/{project_id}")
        response.raise_for_status()
        project = response.json().get("project", {})
        owned_panels = set(job.get("automanga_panel_ids", []))
        if "automanga_panel_ids" not in job and job.get("schema_version") != 2:
            # Before 0.2 the task's original panel IDs were used without a namespace.
            # Migrate only unchanged records that match this task's saved import.
            originals = {panel["id"]: panel for panel in ready}
            for remote in project.get("panels", []):
                original = originals.get(remote["id"])
                if (original and remote.get("scene") == original["description"]
                        and (remote.get("prompt") or {}).get("turbo") == original["prompt"]):
                    owned_panels.add(remote["id"])
        existing = [p for p in project.get("panels", []) if p["id"] not in owned_panels]
        remote_ids = {p["id"]: f"muse-{job['id']}-{p['id']}" for p in ready}
        if set(remote_ids.values()) & {p["id"] for p in existing}:
            raise ValueError("TT 中存在同名且不属于本任务的画格，已停止以保护人工内容")
        shots = {"全景": "wide", "中景": "medium", "特写": "close-up", "大特写": "extreme-close-up"}
        panels = [{"id": remote_ids[p["id"]], "order": len(existing) + index + 1,
                   "scene": p["description"],
                   "characters": p.get("characters") or next((s["characters"] for s in job.get("scenes", []) if s["id"] == p["scene_id"]), []),
                   "dialogue": lettering(p), "shot": shots.get(p["shot"], "medium"),
                   "prompt": {"turbo": p["prompt"], "enhanced": p["prompt"],
                              "negativePrompt": p.get("negative_prompt", "")}}
                  for index, p in enumerate(ready)]
        response = await client.put(f"/api/agent/projects/{project_id}/panels", json={"panels": existing + panels})
        response.raise_for_status()
        store.update(job["id"], automanga_panel_ids=list(remote_ids.values()))
        assets = {}
        for panel in ready:
            path = resolve_asset(job["id"], panel["image_path"])
            with path.open("rb") as image:
                response = await client.post(
                    f"/api/assets/upload/{project_id}/{remote_ids[panel['id']]}",
                    files={"file": (path.name, image, "image/png")})
            response.raise_for_status()
            assets[panel["id"]] = response.json()["image"]
        # Create replacements before deleting known-owned pages. Persist each
        # receipt so a partial import is recoverable and cannot become orphaned.
        old_ids = list(job.get("automanga_page_ids", []))
        page_ids = []
        warnings = []
        for spec in specs:
            response = await client.post(f"/api/agent/projects/{project_id}/pages", json={
                "template": template_for(spec, assets), "panel_ids": [],
                "reading": job.get("reading_direction", "ltr"), "bubbles": {"mode": "none"},
                "dynamic": False, "dry_run": False, "name": spec["name"],
            })
            response.raise_for_status()
            body = response.json()
            page_ids.append(body["page"]["id"])
            warnings.extend(body.get("warnings", []))
            store.update(job["id"], automanga_page_ids=old_ids + page_ids)
        present = {p["id"] for p in project.get("composerPages", [])}
        for page_id in old_ids:
            if page_id in present:
                response = await client.delete(f"/api/agent/projects/{project_id}/pages/{page_id}")
                response.raise_for_status()
        store.update(job["id"], automanga_page_ids=page_ids)
        message = "已按原页码、版式和阅读方向导入；文字置于独立制作页，气泡位置需在 TT 编辑。"
        if job.get("medium") == "bw":
            message += "TT 保留源图颜色；黑白转换以本地 PNG/PDF 导出为准。"
        if warnings:
            message += " TT 提示：" + "；".join(warnings)
        return {"project_id": project_id, "url": settings.automanga_url + f"/?project={project_id}&lang=zh",
                "message": message}
