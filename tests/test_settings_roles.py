import asyncio
import json
import os

import httpx
import pytest
from pydantic import BaseModel

from studio import llm
from studio import settings as config
from studio.settings import SECRET_FIELDS, Settings


def configured():
    return Settings(**{
        f"{role}_{field}": value
        for role in ("a", "b", "c")
        for field, value in (("api_base", f"https://{role}.example/v1"),
                             ("api_key", f"secret-{role}"), ("model", f"model-{role}"))
    })


def test_legacy_migration_preserves_explicit_empty_role():
    settings = Settings(api_base="https://legacy.example/v1", api_key="legacy",
                        a_model="one", b_api_key="")
    assert settings.agent_config("a") == ("https://legacy.example/v1", "legacy", "one")
    assert settings.b_api_key == ""
    with pytest.raises(ValueError, match="智能体 B.*API Key"):
        settings.require_agents(("b",))
    with pytest.raises(ValueError, match="角色"):
        settings.agent_config("browser")


def test_missing_b_key_never_uses_legacy_or_a():
    settings = configured().model_copy(update={"b_api_key": "", "api_key": "legacy"})
    with pytest.raises(ValueError, match="智能体 B.*API Key"):
        asyncio.run(llm.ModelClient(settings).ask("b", "", "", Reply))


class Reply(BaseModel):
    approved: bool


def test_each_role_routes_host_key_and_model(monkeypatch):
    seen = []

    def respond(request):
        seen.append((request.url.host, request.headers["authorization"],
                     json.loads(request.content)["model"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"approved":true}'}}]})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=httpx.MockTransport(respond), **kwargs))

    async def run():
        client = llm.ModelClient(configured())
        for role in ("a", "b", "c"):
            assert (await client.ask(role, "system", "content", Reply)).approved
            assert role.upper() in await client.test(role)

    asyncio.run(run())
    assert seen == [entry for role in ("a", "b", "c")
                    for entry in [(f"{role}.example", f"Bearer secret-{role}", f"model-{role}")] * 2]


def test_storage_privacy_blank_retention_and_targeted_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    values = configured().model_dump()
    values.update(api_key="legacy-secret", browser_api_key="browser-secret")
    saved = config.save_settings(values)
    public = saved.public()
    assert all(key not in public for key in SECRET_FIELDS)
    assert all(public[key + "_configured"] for key in SECRET_FIELDS)
    assert all(public[role + "_configured"] for role in ("a", "b", "c"))
    disk = (tmp_path / "settings.json").read_text(encoding="utf-8")
    if os.name == "nt":
        assert all(secret not in disk for secret in (values[key] for key in SECRET_FIELDS))
        assert all(key + "_protected" in json.loads(disk) for key in SECRET_FIELDS)
    assert config.load_settings().model_dump() == saved.model_dump()
    kept = config.save_settings({key: "" for key in SECRET_FIELDS})
    assert all(getattr(kept, key) == values[key] for key in SECRET_FIELDS)
    cleared = config.save_settings({"clear_b_api_key": True})
    assert cleared.b_api_key == ""
    assert cleared.a_api_key == "secret-a"
    assert cleared.c_api_key == "secret-c"
    assert not cleared.public()["b_configured"]
    assert config.load_settings().b_api_key == ""


def test_legacy_save_backfills_only_empty_unmodified_roles(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    saved = config.save_settings({"api_base": "https://old.example/v1", "api_key": "old",
                                  "b_api_key": "", "c_api_base": ""})
    assert saved.a_api_key == "old"
    assert saved.b_api_key == ""
    assert saved.c_api_base == ""
    config.save_settings({"api_key": "new", "a_api_key": "explicit", "clear_c_api_key": True})
    loaded = config.load_settings()
    assert loaded.a_api_key == "explicit"
    assert loaded.b_api_key == "new"
    assert loaded.c_api_key == ""


def test_load_legacy_file_migrates_missing_role_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    (tmp_path / "settings.json").write_text(json.dumps({
        "api_base": "https://legacy.example/v1", "api_key": "legacy", "b_api_key": "",
    }), encoding="utf-8")
    loaded = config.load_settings()
    assert loaded.a_api_key == loaded.c_api_key == "legacy"
    assert loaded.b_api_key == ""


@pytest.mark.parametrize("target", SECRET_FIELDS)
def test_clear_affects_exactly_one_secret(tmp_path, monkeypatch, target):
    monkeypatch.setattr(config, "DATA", tmp_path)
    values = configured().model_dump()
    values.update(api_key="legacy", browser_api_key="browser")
    config.save_settings(values)
    config.save_settings({"clear_" + target: True})
    loaded = config.load_settings()
    for key in SECRET_FIELDS:
        assert getattr(loaded, key) == ("" if key == target else values[key])


def test_browser_credentials_stay_with_their_provider():
    settings = configured()
    assert settings.browser_config() == settings.agent_config("a")
    own_key = settings.model_copy(update={"browser_api_key": "browser"})
    assert own_key.browser_config() == ("https://a.example/v1", "browser", "model-a")
    other = settings.model_copy(update={"browser_api_base": "https://browser.example/v1"})
    with pytest.raises(ValueError, match="独立 API Key"):
        other.browser_config()
    assert not other.public()["browser_configured"]
    complete = other.model_copy(update={"browser_api_key": "browser", "browser_model": "browser-model"})
    assert complete.browser_config() == ("https://browser.example/v1", "browser", "browser-model")
    assert complete.public()["browser_configured"]
    with pytest.raises(ValueError, match="浏览器模型.*API 地址"):
        Settings().browser_config()
