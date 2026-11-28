"""Verify running workbench, repeatable AutoManga import and file exports."""

import json
from datetime import datetime, timezone

import httpx

from studio.settings import DATA
from studio.images import composition


def main():
    with httpx.Client(base_url="http://127.0.0.1:8765", trust_env=False, timeout=90) as client:
        health = client.get("/api/health")
        health.raise_for_status()
        assert health.json()["automanga_available"], "排版服务未启动"
        jobs = client.get("/api/jobs").json()["jobs"]
        job = next((j for j in jobs if j["mode"] == "demo" and j["status"] == "completed"), None)
        assert job, "请先在页面创建一个演示任务"
        job_id = job["id"]
        full_job = client.get(f"/api/jobs/{job_id}").raise_for_status().json()
        exported = client.post(f"/api/jobs/{job_id}/export")
        exported.raise_for_status()
        for record in exported.json()["files"]:
            downloaded = client.get(record["url"])
            downloaded.raise_for_status()
            if record["name"].endswith(".pdf"):
                assert downloaded.content.startswith(b"%PDF")
            elif record["name"].endswith(".zip"):
                assert downloaded.content.startswith(b"PK")
        for _ in range(2):
            imported = client.post(f"/api/jobs/{job_id}/automanga")
            imported.raise_for_status()
        project_id = imported.json()["project_id"]
        with httpx.Client(base_url="http://127.0.0.1:5180", trust_env=False, timeout=90) as layout:
            project = layout.get("/api/agent/projects/" + project_id).json()
            assert project["stats"]["panels"] == job["panel_count"]
            assert project["stats"]["pages"] == len(composition(full_job)), "重复导入产生重复页面"
            assert not project["stats"]["panels_missing_image"]
            assert not project["stats"]["panels_missing_page"]
            result = layout.post("/api/agent/export", json={
                "project_id": project_id, "format": "both", "scale": 1, "page_numbers": True,
            })
            result.raise_for_status()
            for kind in ("pdf", "zip"):
                response = layout.get(result.json()[kind]["url"])
                response.raise_for_status()
                assert len(response.content) > 100
        evidence = {
            "time": datetime.now(timezone.utc).isoformat(), "health": health.json(),
            "demo_job": job_id, "panels": job["panel_count"], "automanga_project": project_id,
            "workbench_exports_verified": len(exported.json()["files"]),
            "automanga_exports_verified": ["pdf", "zip"], "repeat_import_without_duplicate_pages": True,
            "real_model_and_muse_generation_tested": False,
        }
        (DATA / "verification.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
