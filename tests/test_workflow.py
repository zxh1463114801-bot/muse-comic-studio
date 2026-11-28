import asyncio
import importlib
import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio import images, settings, workflow
from studio.models import NewJob, PanelDraft, Plan, Review, Storyboard
from studio.store import Store

api_module = importlib.import_module("studio.app")

NOVEL = "雨后的车站只剩一盏旧灯，阿禾提着工具箱走向月台。\n\n白色纸鹿站在轨道上，请阿禾修理胸前的灯。"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA", tmp_path)
    monkeypatch.setattr(images, "DATA", tmp_path)
    db = Store(tmp_path / "test.sqlite3")
    monkeypatch.setattr(workflow, "store", db)
    monkeypatch.setattr(api_module, "store", db)
    monkeypatch.setattr(workflow, "runner", workflow.Runner())
    monkeypatch.setattr(api_module, "runner", workflow.runner)
    return db


def configured():
    return settings.save_settings({
        "api_base": "https://example.invalid/v1", "api_key": "test-secret-not-for-real-use",
        "a_model": "planner", "b_model": "writer", "c_model": "reviewer",
    })


def create(db, mode="demo"):
    return db.create(NewJob(novel=NOVEL, panels_per_scene=2, mode=mode, text_only=False).model_dump())


def test_source_coverage_rejects_duplicates_and_omissions():
    for ids in ([0, 0], [1], [1, 0]):
        plan = Plan.model_validate({
            "characters": [],
            "scenes": [{"title": "站台", "summary": "等待", "paragraph_ids": ids, "characters": []}],
        })
        with pytest.raises(ValueError, match="遗漏、重复"):
            workflow.validate_plan(plan, [0, 1])


def test_huge_paragraph_is_bounded_without_dropping_content():
    text = ("长夜里的车站。" * 1500)
    parts = workflow.paragraphs(text)
    assert "".join(parts) == text
    assert max(map(len, parts)) <= 3000
    assert all(sum(len(parts[i]) for i in batch) <= 9000 for batch in workflow.batches(parts))


def test_demo_completes_and_can_resume_without_duplicate_panels(isolated):
    job = create(isolated)
    asyncio.run(workflow.prepare(job["id"]))
    initial = isolated.get(job["id"])
    assert initial["status"] == "completed"
    assert len(initial["panels"]) == 2
    assert {p["status"] for p in initial["panels"]} == {"demo"}
    assert len(initial["scenes"]) == 1
    asyncio.run(workflow.prepare(job["id"]))
    after = isolated.get(job["id"])
    assert len(after["panels"]) == 2
    assert all(p["attempts"] == 1 for p in after["panels"])
    files = images.export_pages(after)
    pdf = images.resolve_asset(job["id"], "exports/comic.pdf")
    assert pdf.read_bytes().startswith(b"%PDF")
    assert {f["name"] for f in files} >= {"comic.pdf", "comic.zip", "page-001.png"}


def test_reviewer_rejection_returns_to_b_with_feedback(isolated, monkeypatch):
    configured()
    calls = []
    review_count = 0

    async def fake_ask(self, role, system, content, schema, image=None):
        nonlocal review_count
        calls.append((role, content))
        if role == "a":
            return Plan.model_validate({
                "characters": [{"name": "阿禾", "appearance": "蓝色工作服、黑色短发、工具箱"}],
                "scenes": [{"title": "修灯", "summary": "阿禾帮助纸鹿修灯",
                            "paragraph_ids": [0, 1], "characters": ["阿禾"]}],
            })
        if role == "b":
            return Storyboard(panels=[
                PanelDraft(description=f"阿禾修灯{i}", shot="中景", prompt="黑色短发蓝工作服阿禾，站台修灯，无文字")
                for i in range(2)
            ])
        review_count += 1
        return Review(approved=review_count > 1, issues=["第二格补充工具箱"] if review_count == 1 else [])

    monkeypatch.setattr(workflow.ModelClient, "ask", fake_ask)
    job = create(isolated, "live")
    asyncio.run(workflow.prepare(job["id"]))
    result = isolated.get(job["id"])
    assert result["status"] == "ready"
    assert [role for role, _ in calls] == ["a", "b", "c", "b", "c"]
    assert "第二格补充工具箱" in calls[3][1]
    assert result["scenes"][0]["script_approved"]
    assert len(result["panels"]) == 2
    assert all(p["attempts"] == 0 for p in result["panels"])


def test_ambiguous_browser_failure_is_not_automatically_resubmitted(isolated, monkeypatch):
    configured()
    job = create(isolated)
    asyncio.run(workflow.prepare(job["id"]))
    isolated.update(job["id"], mode="live")
    for panel in isolated.get(job["id"])["panels"]:
        workflow.update_panel(job["id"], panel["id"], status="pending", attempts=0)
    calls = 0

    async def fail(*args):
        nonlocal calls
        calls += 1
        raise TimeoutError("submission possibly happened")

    monkeypatch.setattr(workflow.browser_manager, "generate", fail)
    with pytest.raises(workflow.Attention):
        asyncio.run(workflow.generate(job["id"]))
    panel = isolated.get(job["id"])["panels"][0]
    assert panel["status"] == "needs_attention"
    assert panel["attempts"] == 1
    # Only the remaining pending panel is attempted; the uncertain one is skipped.
    with pytest.raises(workflow.Attention):
        asyncio.run(workflow.generate(job["id"]))
    assert calls == 2
    assert isolated.get(job["id"])["panels"][0]["attempts"] == 1


def test_recovery_marks_generating_panel_uncertain(isolated):
    job = create(isolated)
    isolated.update(job["id"], status="generating", panels=[{"id": "p1", "status": "generating"}])
    isolated.recover()
    current = isolated.get(job["id"])
    assert current["status"] == "paused"
    assert current["panels"][0]["status"] == "needs_attention"


def test_pause_preserves_plan_and_can_continue(isolated):
    job = create(isolated)
    isolated.update(job["id"], pause_requested=True)
    with pytest.raises(workflow.Paused):
        asyncio.run(workflow.prepare(job["id"]))
    assert isolated.get(job["id"])["status"] == "paused"
    isolated.update(job["id"], pause_requested=False)
    asyncio.run(workflow.prepare(job["id"]))
    assert isolated.get(job["id"])["status"] == "completed"


def test_settings_secrets_do_not_roundtrip_or_appear_in_validation(isolated):
    with TestClient(api_module.app) as client:
        response = client.put("/api/settings", json={
            "api_base": "https://example.invalid/v1", "api_key": "SECRET-for-settings-test",
        })
        assert response.status_code == 200
        assert "SECRET" not in response.text
        result = client.get("/api/settings").json()
        assert result["api_key_configured"] is True
        assert "api_key" not in result
        client.put("/api/settings", json={"api_key": ""})
        assert settings.load_settings().api_key == "SECRET-for-settings-test"
        raw = (settings.DATA / "settings.json").read_text()
        assert "SECRET-for-settings-test" not in raw
        bad = client.put("/api/settings", json={"api_base": "SECRET://sensitive"})
        assert bad.status_code == 400
        assert "sensitive" not in bad.text


def test_cross_origin_writes_and_asset_traversal_are_rejected(isolated):
    with TestClient(api_module.app) as client:
        response = client.put("/api/settings", json={}, headers={"Origin": "https://evil.invalid"})
        assert response.status_code == 403
        job = create(isolated)
        with pytest.raises(ValueError, match="属于当前任务"):
            images.resolve_asset(job["id"], "../../settings.json")
        assert client.get("/assets/" + job["id"] + "/missing.png").status_code == 404


def test_http_demo_upload_manual_review_and_edit_reinvalidates_script(isolated):
    with TestClient(api_module.app) as client:
        created = client.post("/api/jobs", json={"title": "HTTP 演示", "novel": NOVEL, "mode": "demo",
                                                "panels_per_scene": 1, "text_only": False})
        assert created.status_code == 200
        job_id = created.json()["id"]
        for _ in range(200):
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in ("completed", "error"):
                break
            time.sleep(0.02)
        assert job["status"] == "completed", job
        exported = client.post(f"/api/jobs/{job_id}/export")
        assert exported.status_code == 200
        assert client.get(exported.json()["files"][0]["url"]).content.startswith(b"%PDF")
        panel_id = job["panels"][0]["id"]
        image = Image.new("RGB", (100, 100), "white")
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        path = f"/api/jobs/{job_id}/panels/{panel_id}"
        uploaded = client.post(path + "/image", files={"file": ("result.png", buffer.getvalue(), "image/png")})
        assert uploaded.status_code == 200
        assert uploaded.json()["panels"][0]["status"] == "downloaded"
        approved = client.post(path + "/approve")
        assert approved.status_code == 200
        assert approved.json()["panels"][0]["status"] == "approved"
        edited = client.put(path, json={"prompt": "新提示词：蓝色工作服的阿禾站在月台上"})
        assert edited.status_code == 200
        assert edited.json()["scenes"][0]["script_approved"] is False
        assert edited.json()["exports"] == []
        assert client.post(f"/api/jobs/{job_id}/generate").status_code == 400
        assert client.post(f"/api/jobs/{job_id}/export").status_code == 400


def test_invalid_image_and_foreign_reference_are_rejected(isolated):
    with TestClient(api_module.app) as client:
        job = create(isolated)
        asyncio.run(workflow.prepare(job["id"]))
        path = f"/api/jobs/{job['id']}"
        assert client.post(path + "/references", files={"file": ("x.png", b"not an image")}).status_code == 400
        assert client.put(path + f"/panels/{isolated.get(job['id'])['panels'][0]['id']}", json={
            "reference_images": ["C:/Windows/secret.png"],
        }).status_code == 400


def test_json_model_output_parser_handles_fenced_json():
    from studio.llm import parse_json

    assert parse_json('```json\n{"approved":true,"issues":[]}\n```')["approved"]
    with pytest.raises(ValueError):
        parse_json("I cannot return JSON")
    assert json.loads(json.dumps(Review(approved=False).model_dump()))["approved"] is False


def test_api_client_retries_malformed_json_and_sends_image(isolated, monkeypatch, tmp_path):
    import httpx
    from studio.llm import ModelClient

    configured()
    recorded = []
    client_class = httpx.AsyncClient

    def handle(request):
        body = json.loads(request.content)
        recorded.append(body)
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-secret-not-for-real-use"
        content = "not JSON" if len(recorded) == 1 else '{"approved":true,"issues":[]}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    def client(**kwargs):
        return client_class(**kwargs, transport=httpx.MockTransport(handle), trust_env=False)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    image = tmp_path / "review.png"
    Image.new("RGB", (200, 200), "white").save(image)
    result = asyncio.run(ModelClient(settings.load_settings()).ask("c", "审核", "检查画面", Review, image=image))
    assert result.approved
    assert len(recorded) == 2
    user = recorded[0]["messages"][1]["content"]
    assert user[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_proxy_environment_preserves_loopback_and_normalizes_ipv6_host(monkeypatch):
    import os
    from studio import normalize_proxy_environment

    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost,::1,::1/128")
    normalize_proxy_environment()
    assert os.environ["NO_PROXY"] == "127.0.0.1,localhost,::1"


def test_reviewer_round_limit_stops_without_generating(isolated, monkeypatch):
    configured()
    settings.save_settings({"max_review_rounds": 1})
    job = create(isolated)
    asyncio.run(workflow.prepare(job["id"]))
    current = isolated.get(job["id"])
    current["scenes"][0].update(script_approved=False, draft_ready=True)
    isolated.update(job["id"], mode="live", scenes=current["scenes"])

    async def reject(*args, **kwargs):
        return Review(approved=False, issues=["人物服装不一致"])

    monkeypatch.setattr(workflow.ModelClient, "ask", reject)
    with pytest.raises(workflow.Attention):
        asyncio.run(workflow.prepare(job["id"]))
    latest = isolated.get(job["id"])
    assert latest["status"] == "needs_attention"
    assert "次数上限" in latest["error"]


def test_mutating_active_job_is_rejected(isolated, monkeypatch):
    job = create(isolated)
    asyncio.run(workflow.prepare(job["id"]))
    monkeypatch.setattr(api_module.runner, "active", lambda _: True)
    panel_id = isolated.get(job["id"])["panels"][0]["id"]
    # No lifespan: recovery must not change this artificial active state.
    client = TestClient(api_module.app)
    response = client.put(f"/api/jobs/{job['id']}/panels/{panel_id}", json={"dialogue": "修改"})
    assert response.status_code == 400
    assert "正在执行" in response.json()["detail"]


def test_default_text_first_produces_documents_without_images_or_credentials(isolated):
    job = isolated.create(NewJob(title="文字先行", novel=NOVEL).model_dump())
    asyncio.run(workflow.prepare(job["id"]))
    result = isolated.get(job["id"])
    assert result["status"] == "ready"
    assert all(p["status"] == "pending" and p["attempts"] == 0 for p in result["panels"])
    assert not list(images.job_dir(job["id"]).rglob("*-demo.png"))
    assert result["qc"]["error_count"] == 0
    assert len(result["documents"]) == 12
    assert result["scenes"][0]["paragraph_ids"] == [0, 1]
    assert result["source_paragraphs"] == workflow.paragraphs(NOVEL)
    panel = result["panels"][0]
    for anchor in (result["style_bible"]["anchor"],
                   result["characters"][0]["visual_anchor"],
                   result["characters"][0]["outfit_anchor"],
                   result["locations"][0]["anchor"]):
        assert anchor in panel["prompt"]
    assert len(panel["prompt_slots"]) == 11
    project = isolated.project(result["project_id"])
    assert project["episodes"][0]["script_ready"]
    assert project["next_episode_number"] == 2
    asyncio.run(workflow.generate(job["id"]))
    assert isolated.get(job["id"])["status"] == "completed"


def test_series_reuses_confirmed_design_and_rejects_duplicate_or_unfinished_work(isolated):
    first = isolated.create(NewJob(novel=NOVEL, title="连载", medium="bw", reading_direction="rtl").model_dump())
    values = NewJob(project_id=first["project_id"], novel="下一话里阿禾打开工具箱，取出祖父留下的信。", episode_number=2)
    with pytest.raises(ValueError, match="尚未完成"):
        isolated.create(values.model_dump())
    asyncio.run(workflow.prepare(first["id"]))
    approved = isolated.get(first["id"])
    with pytest.raises(ValueError, match="已在该作品"):
        isolated.create(values.model_copy(update={"novel": NOVEL}).model_dump())
    with pytest.raises(ValueError, match="下一话编号"):
        isolated.create(values.model_copy(update={"episode_number": 3}).model_dump())
    second = isolated.create(values.model_dump())
    assert second["style_bible"] == approved["style_bible"]
    assert second["characters"] == approved["characters"]
    assert second["medium"] == "bw"
    assert second["reading_direction"] == "rtl"
    assert second["title"] == "连载"
    asyncio.run(workflow.prepare(second["id"]))
    assert len(isolated.get(second["id"])["characters"]) == len(approved["characters"])
    assert len(isolated.project(first["project_id"])["episodes"]) == 2


def test_documents_and_project_http_are_available_before_image_generation(isolated):
    job = isolated.create(NewJob(novel=NOVEL).model_dump())
    asyncio.run(workflow.prepare(job["id"]))
    with TestClient(api_module.app) as client:
        projects = client.get("/api/projects").json()["projects"]
        assert any(p["id"] == job["project_id"] for p in projects)
        assert client.get(f"/api/projects/{job['project_id']}").status_code == 200
        for method in ("get", "post"):
            exported = getattr(client, method)(f"/api/jobs/{job['id']}/documents")
            assert exported.status_code == 200
            assert exported.json()["qc"]["error_count"] == 0
            for record in exported.json()["files"]:
                response = client.get(record["url"])
                assert response.status_code == 200
                if record["name"].endswith(".zip"):
                    assert response.content.startswith(b"PK")
                elif record["name"].endswith(".md"):
                    assert response.headers["content-type"].startswith("text")
                assert "attachment" in response.headers["content-disposition"]
        assert client.post(f"/api/jobs/{job['id']}/qc").json()["qc"]["error_count"] == 0
        assert client.post(f"/api/jobs/{job['id']}/export").status_code == 400
        # JSON is permitted only for the production export directory.
        private = images.job_dir(job["id"]) / "private.json"
        private.write_text('{"private":"example"}')
        assert client.get(f"/assets/{job['id']}/private.json").status_code == 404


def test_local_bubble_errors_return_to_writer_before_calling_c(isolated, monkeypatch):
    configured()
    roles = []
    drafts = 0

    async def ask(self, role, system, content, schema, image=None):
        nonlocal drafts
        roles.append(role)
        if role == "a":
            return Plan.model_validate({
                "scenes": [{"title": "站台", "summary": "抬头看灯", "paragraph_ids": [0, 1]}],
            })
        if role == "b":
            drafts += 1
            if drafts == 2:
                assert "超过30字" in content
            return Storyboard(panels=[
                PanelDraft(description="旧灯下的工具箱", shot="特写",
                           prompt="旧灯下工具箱的铜线特写，不出现人物和文字",
                           dialogue="旁白：" + "长" * 31 if drafts == 1 else "")
            ])
        return Review(approved=True)

    monkeypatch.setattr(workflow.ModelClient, "ask", ask)
    job = isolated.create(NewJob(novel=NOVEL, panels_per_scene=1, mode="live").model_dump())
    asyncio.run(workflow.prepare(job["id"]))
    result = isolated.get(job["id"])
    assert roles == ["a", "b", "b", "c"]
    assert result["status"] == "ready"
    assert result["scenes"][0]["review_history"][0]["checker"] == "local"
    assert result["qc"]["error_count"] == 0


def test_valid_manual_prompt_survives_review_without_regenerated_template(isolated):
    job = isolated.create(NewJob(novel=NOVEL).model_dump())
    asyncio.run(workflow.prepare(job["id"]))
    panel = isolated.get(job["id"])["panels"][0]
    edited_prompt = panel["prompt"] + "\n特别要求：铜线置于画面下方。"
    with TestClient(api_module.app) as client:
        result = client.put(f"/api/jobs/{job['id']}/panels/{panel['id']}", json={"prompt": edited_prompt})
        assert result.status_code == 200
        assert not isolated.project(job["project_id"])["episodes"][0]["script_ready"]
    asyncio.run(workflow.prepare(job["id"]))
    result = isolated.get(job["id"])
    assert result["panels"][0]["prompt"] == edited_prompt
    assert result["status"] == "ready"
    assert isolated.project(job["project_id"])["episodes"][0]["script_ready"]


def test_plan_allows_existing_cast_without_redeclaring_them():
    plan = Plan.model_validate({
        "scenes": [{"title": "车站", "summary": "修灯", "paragraph_ids": [0], "characters": ["阿禾"]}],
    })
    workflow.validate_plan(plan, [0], [{"name": "阿禾"}])


def test_rejected_manual_edits_are_preserved_for_revision(isolated, monkeypatch):
    configured()
    job = isolated.create(NewJob(novel=NOVEL, panels_per_scene=1).model_dump())
    asyncio.run(workflow.prepare(job["id"]))
    panel = isolated.get(job["id"])["panels"][0]
    with TestClient(api_module.app) as client:
        response = client.put(f"/api/jobs/{job['id']}/panels/{panel['id']}", json={
            "dialogue": "阿禾：用户专门保留的台词。",
        })
        assert response.status_code == 200
    isolated.update(job["id"], mode="live")
    roles = []

    async def reject(self, role, *args, **kwargs):
        roles.append(role)
        return Review(approved=False, issues=["请补充台词的原文依据"])

    monkeypatch.setattr(workflow.ModelClient, "ask", reject)
    with pytest.raises(workflow.Attention):
        asyncio.run(workflow.prepare(job["id"]))
    result = isolated.get(job["id"])
    assert roles == ["c"]
    assert result["panels"][0]["dialogue"] == "阿禾：用户专门保留的台词。"
    assert result["scenes"][0]["draft_ready"]
    assert result["status"] == "needs_attention"
    assert "保留" in result["error"]


def test_conflicting_new_location_ids_remap_scene_and_prompt(isolated, monkeypatch):
    configured()
    job = isolated.create(NewJob(novel=NOVEL, mode="live", panels_per_scene=1).model_dump())
    isolated.update(job["id"], locations=[
        {"id": "S01", "name": "旧站台", "description": "旧站台", "anchor": "OLD-STATION"},
    ])

    async def ask(self, role, system, content, schema, image=None):
        if role == "a":
            return Plan.model_validate({
                "locations": [{"id": "S01", "name": "新修理室", "description": "铜线和长桌", "anchor": "NEW-WORKSHOP"}],
                "scenes": [{"title": "修理灯", "summary": "灯在桌上", "paragraph_ids": [0, 1], "location_id": "S01"}],
            })
        if role == "b":
            return Storyboard(panels=[
                PanelDraft(description="长桌上的铜线", shot="特写", prompt="长桌上铜线的特写镜头，不出现文字"),
            ])
        return Review(approved=True)

    monkeypatch.setattr(workflow.ModelClient, "ask", ask)
    asyncio.run(workflow.prepare(job["id"]))
    result = isolated.get(job["id"])
    assert result["scenes"][0]["location_id"] == "S02"
    assert result["panels"][0]["location_id"] == "S02"
    assert "NEW-WORKSHOP" in result["panels"][0]["prompt"]
    assert "OLD-STATION" not in result["panels"][0]["prompt"]


def test_approved_images_do_not_bypass_invalid_script(isolated):
    job = create(isolated)
    asyncio.run(workflow.prepare(job["id"]))
    current = isolated.get(job["id"])
    current["scenes"][0]["script_approved"] = False
    isolated.update(job["id"], scenes=current["scenes"])
    workflow.finish_generation(job["id"])
    assert isolated.get(job["id"])["status"] == "needs_attention"
