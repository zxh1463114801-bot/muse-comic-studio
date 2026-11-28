import asyncio
import importlib
import time

import pytest
from fastapi.testclient import TestClient

from studio import images, settings, workflow
from studio.models import NewJob
from studio.store import Store

api_module = importlib.import_module("studio.app")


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


def separate_settings():
    return settings.save_settings({
        f"{role}_{field}": value
        for role in ("a", "b", "c")
        for field, value in (
            ("api_base", f"https://{role}.example.invalid/v1"),
            ("api_key", f"{role}-test-key"),
            ("model", f"{role}-model"),
        )
    })


def test_live_job_accepts_three_independent_providers(isolated, monkeypatch):
    separate_settings()
    started = []
    monkeypatch.setattr(api_module.runner, "start", lambda *args: started.append(args))
    with TestClient(api_module.app) as client:
        response = client.post("/api/jobs", json={
            "novel": "雨后的旧车站，一只纸鹿静静等候。", "mode": "live",
        })
    assert response.status_code == 200
    assert started == [(response.json()["id"], "prepare")]
    assert not settings.load_settings().api_key


def test_live_job_reports_incomplete_role_before_queueing(isolated, monkeypatch):
    separate_settings()
    settings.save_settings({"clear_b_api_key": True})
    started = []
    monkeypatch.setattr(api_module.runner, "start", lambda *args: started.append(args))
    with TestClient(api_module.app) as client:
        response = client.post("/api/jobs", json={
            "novel": "雨后的旧车站，一只纸鹿静静等候。", "mode": "live",
        })
    assert response.status_code == 400
    assert "B" in response.json()["detail"]
    assert not started
    assert not isolated.list()


def test_saved_connection_tests_report_each_role_and_allow_single(isolated, monkeypatch):
    separate_settings()
    called = []

    async def fake_test(self, role="a"):
        called.append(role)
        if role == "b":
            raise ValueError("B 的测试配置不完整")
        return f"智能体 {role.upper()} 连接成功"

    monkeypatch.setattr(api_module.ModelClient, "test", fake_test)
    with TestClient(api_module.app) as client:
        response = client.post("/api/settings/test")
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is False
        assert [(r["role"], r["ok"]) for r in body["results"]] == [
            ("a", True), ("b", False), ("c", True),
        ]
        called.clear()
        single = client.post("/api/settings/test?role=c").json()
        assert single["ok"] is True
        assert called == ["c"]
        called.clear()
        assert client.post("/api/settings/test?role=browser").status_code == 422
        assert not called


def test_connection_errors_do_not_expose_remote_keys(isolated, monkeypatch):
    import httpx

    separate_settings()

    async def fail(self, role="a"):
        raise httpx.ConnectError(f"https://example.invalid?key={role}-test-key")

    monkeypatch.setattr(api_module.ModelClient, "test", fail)
    with TestClient(api_module.app) as client:
        response = client.post("/api/settings/test")
        assert response.status_code == 200
        assert response.json()["ok"] is False
        assert "test-key" not in response.text
        assert len(response.json()["results"]) == 3


def test_generation_uses_independent_browser_without_common_credentials(isolated, monkeypatch):
    separate_settings()
    settings.save_settings({
        "browser_api_base": "https://browser.example.invalid/v1",
        "browser_api_key": "browser-test-key", "browser_model": "browser-model",
    })
    job = isolated.create(NewJob(
        novel="雨后的旧车站，一只纸鹿静静等候。", mode="demo", text_only=True, panels_per_scene=1,
    ).model_dump())
    asyncio.run(workflow.prepare(job["id"]))
    isolated.update(job["id"], mode="live")
    called = []

    async def fake_generate(config, current, panel):
        called.append(config.browser_config())
        return workflow.demo_panel(current["id"], panel)

    monkeypatch.setattr(workflow.browser_manager, "generate", fake_generate)
    asyncio.run(workflow.generate(job["id"]))
    assert called == [(
        "https://browser.example.invalid/v1", "browser-test-key", "browser-model",
    )]
    assert isolated.get(job["id"])["panels"][0]["status"] == "downloaded"


def test_browser_missing_key_is_rejected_before_submission(isolated, monkeypatch):
    separate_settings()
    settings.save_settings({"browser_api_base": "https://browser.example.invalid/v1"})
    with TestClient(api_module.app) as client:
        created = client.post("/api/jobs", json={
            "novel": "雨后的旧车站，一只纸鹿静静等候。", "mode": "demo", "panels_per_scene": 1,
        }).json()
        for _ in range(200):
            if not workflow.runner.active(created["id"]):
                break
            time.sleep(0.02)
        isolated.update(created["id"], mode="live")
        response = client.post(f"/api/jobs/{created['id']}/generate")
        assert response.status_code == 400
        assert "浏览器" in response.json()["detail"]
        current = isolated.get(created["id"])
        assert current["panels"][0]["attempts"] == 0
        assert current["panels"][0]["status"] == "pending"
