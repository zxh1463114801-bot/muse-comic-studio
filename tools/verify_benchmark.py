"""Verify the benchmark upgrade against both real local HTTP services, without model calls."""

import io
import json
import time
import zipfile
from datetime import datetime, timezone

import httpx
from PIL import Image

from studio.images import composition
from studio.settings import DATA


def wait_job(client: httpx.Client, job_id: str, target: str):
    for _ in range(200):
        job = client.get(f"/api/jobs/{job_id}").raise_for_status().json()
        if job["status"] == target:
            return job
        if job["status"] in ("error", "needs_attention"):
            raise AssertionError(job.get("error") or job["stage"])
        time.sleep(.1)
    raise AssertionError("本地演示任务超时")


def main():
    with httpx.Client(base_url="http://127.0.0.1:8765", trust_env=False, timeout=90) as client:
        health = client.get("/api/health").raise_for_status().json()
        assert health["version"] == "0.2.0" and health["automanga_available"]
        summaries = client.get("/api/jobs").raise_for_status().json()["jobs"]
        summary = next(j for j in summaries if j.get("schema_version") == 2
                       and j["mode"] == "demo" and j["status"] == "completed")
        job_id = summary["id"]
        job = client.get(f"/api/jobs/{job_id}").raise_for_status().json()
        result = client.get(f"/api/jobs/{job_id}/documents").raise_for_status().json()
        assert result["qc"]["error_count"] == 0
        modified = client.get(f"/api/jobs/{job_id}").json()["updated_at"]
        assert client.get(f"/api/jobs/{job_id}/documents").status_code == 200
        assert client.get(f"/api/jobs/{job_id}").json()["updated_at"] == modified, "预览不应使自己失效"
        for item in result["files"]:
            downloaded = client.get(item["url"]).raise_for_status()
            if item["name"].endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
                    assert len(archive.namelist()) == 11
                    assert "第01话/02_分镜脚本.md" in archive.namelist()
            else:
                assert downloaded.content.decode("utf-8") == item["content"]
        exported = client.post(f"/api/jobs/{job_id}/export").raise_for_status().json()
        for item in exported["files"]:
            content = client.get(item["url"]).raise_for_status().content
            if item["name"].endswith(".pdf"):
                assert content.startswith(b"%PDF")
            elif item["name"].endswith(".png"):
                with Image.open(io.BytesIO(content)) as image:
                    assert image.size == (1600, 2200)
        specs = composition(job)
        for _ in range(2):
            imported = client.post(f"/api/jobs/{job_id}/automanga").raise_for_status().json()
        project_id = imported["project_id"]
        with httpx.Client(base_url="http://127.0.0.1:5180", trust_env=False, timeout=90) as tt:
            project = tt.get(f"/api/agent/projects/{project_id}").raise_for_status().json()
            assert project["stats"]["pages"] == len(specs), "重复导入产生了多余页面"
            assert project["stats"]["panels"] == len(job["panels"])
            assert not project["stats"]["panels_missing_image"]
            assert not project["stats"]["panels_missing_page"]
            for page, spec in zip(project["project"]["composerPages"], specs):
                assert page["name"] == spec["name"]
                images = [element for element in page["elements"] if element["type"] == "image"]
                assert len(images) == len(spec["pictures"])
                for element, picture in zip(images, spec["pictures"]):
                    assert abs(element["x"] - picture["box"][0] / spec["width"] * 100) < .001
                preview = tt.get(f"/api/agent/projects/{project_id}/pages/{page['id']}/preview.png?scale=0.5")
                preview.raise_for_status()
                assert preview.content.startswith(b"\x89PNG")
            tt_files = tt.post("/api/agent/export", json={
                "project_id": project_id, "format": "both", "scale": .5,
            }).raise_for_status().json()
            for kind in ("pdf", "zip"):
                assert len(tt.get(tt_files[kind]["url"]).raise_for_status().content) > 100

        project = client.get(f"/api/projects/{job['project_id']}").raise_for_status().json()
        if project["next_episode_number"] == 2:
            values = {
                "project_id": job["project_id"], "episode_number": 2, "mode": "demo", "text_only": True,
                "title": "应沿用作品名", "novel": "天亮以后，阿禾来到仓库门前。\n\n他打开工具箱，看见昨夜留下的纸星。",
                "target_pages": 2,
            }
            second = client.post("/api/jobs", json=values).raise_for_status().json()
            second = wait_job(client, second["id"], "ready")
        else:
            second_id = next(e["job_id"] for e in project["episodes"] if e["number"] == 2)
            second = client.get(f"/api/jobs/{second_id}").raise_for_status().json()
        assert second["style_bible"] == job["style_bible"]
        assert second["characters"] == job["characters"]
        assert all(p["attempts"] == 0 and not p["image_path"] for p in second["panels"])
        evidence = {
            "time": datetime.now(timezone.utc).isoformat(), "health": health,
            "demo_job": job_id, "source_paragraphs": job["source_paragraph_count"],
            "panels": len(job["panels"]), "story_pages": len(job["pages"]),
            "qc_errors": result["qc"]["error_count"], "production_files_downloaded": len(result["files"]),
            "preview_does_not_invalidate_itself": True, "image_files_downloaded": len(exported["files"]),
            "automanga_project": project_id, "repeat_import_without_duplicate_pages": True,
            "actual_tt_geometry_and_preview_verified": True, "tt_pdf_and_zip_downloaded": True,
            "second_episode": second["id"], "confirmed_design_inherited": True,
            "second_episode_text_only_without_images": True,
            "real_model_and_muse_generation_tested": False,
        }
        (DATA / "benchmark-verification.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        print(json.dumps(evidence, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
