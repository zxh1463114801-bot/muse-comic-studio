import base64
import ctypes
import json
import os
import threading
from pathlib import Path

from pydantic import BaseModel, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("MUSE_STUDIO_DATA", str(ROOT / "data"))).resolve()
DATA.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("BH_HOME", str(DATA / "browser-harness"))
os.environ.setdefault("BROWSER_USE_CONFIG_DIR", str(DATA / "browser-use"))
LOCK = threading.RLock()
SECRET_FIELDS = ("api_key", "a_api_key", "b_api_key", "c_api_key", "browser_api_key")


class Settings(BaseModel):
    api_base: str = ""
    api_key: str = ""
    a_api_base: str = ""
    a_api_key: str = ""
    b_api_base: str = ""
    b_api_key: str = ""
    c_api_base: str = ""
    c_api_key: str = ""
    a_model: str = ""
    b_model: str = ""
    c_model: str = ""
    browser_model: str = ""
    browser_api_base: str = ""
    browser_api_key: str = ""
    muse_url: str = "https://muse.ai/"
    vision_enabled: bool = False
    max_review_rounds: int = Field(default=3, ge=1, le=5)
    browser_max_steps: int = Field(default=40, ge=5, le=100)
    browser_timeout: int = Field(default=600, ge=60, le=1800)
    automanga_url: str = "http://127.0.0.1:5180"

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy(cls, value):
        if isinstance(value, dict):
            value = dict(value)
            for role in ("a", "b", "c"):
                for field in ("api_base", "api_key"):
                    value.setdefault(f"{role}_{field}", value.get(field, ""))
        return value

    @field_validator("api_base", "a_api_base", "b_api_base", "c_api_base",
                     "browser_api_base", "muse_url", "automanga_url")
    @classmethod
    def valid_url(cls, value: str) -> str:
        from urllib.parse import urlparse

        value = value.strip().rstrip("/")
        if value:
            parsed = urlparse(value)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username:
                raise ValueError("请填写完整的 http:// 或 https:// 地址")
        return value

    def public(self) -> dict:
        result = self.model_dump(exclude=set(SECRET_FIELDS))
        for key in SECRET_FIELDS:
            result[key + "_configured"] = bool(getattr(self, key))
        for role in ("a", "b", "c"):
            result[role + "_configured"] = all(value.strip() for value in self.agent_config(role))
        try:
            self.browser_config()
            result["browser_configured"] = True
        except ValueError:
            result["browser_configured"] = False
        return result

    def agent_config(self, role: str) -> tuple[str, str, str]:
        if role not in ("a", "b", "c"):
            raise ValueError("智能体角色必须为 a、b 或 c")
        return (getattr(self, role + "_api_base"), getattr(self, role + "_api_key"),
                getattr(self, role + "_model"))

    def require_agents(self, roles: tuple[str, ...] = ("a", "b", "c")) -> None:
        for role in roles:
            values = self.agent_config(role)
            missing = [label for label, value in zip(("API 地址", "API Key", "模型名"), values)
                       if not value.strip()]
            if missing:
                raise ValueError(f"请先在设置中配置智能体 {role.upper()} 的" + "、".join(missing))

    def browser_config(self) -> tuple[str, str, str]:
        base = self.browser_api_base or self.a_api_base
        key = self.browser_api_key if self.browser_api_base else (self.browser_api_key or self.a_api_key)
        model = self.browser_model or self.a_model
        missing = [label for label, value in zip(("API 地址", "API Key", "模型名"), (base, key, model))
                   if not value.strip()]
        if missing:
            raise ValueError("请先在设置中配置浏览器模型的" + "、".join(missing)
                             + ("（独立 API 地址需要独立 API Key）" if self.browser_api_base and not key else ""))
        return base, key, model


def _crypt(value: bytes, decrypt: bool = False) -> bytes:
    """Windows DPAPI binds stored secrets to the current Windows account."""
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(value)
    source = Blob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    target = Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    function = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(target.pbData)


def load_settings() -> Settings:
    with LOCK:
        path = DATA / "settings.json"
        if not path.exists():
            return Settings()
        raw = json.loads(path.read_text(encoding="utf-8"))
        for key in SECRET_FIELDS:
            if key + "_protected" in raw:
                value = raw.pop(key + "_protected")
                raw[key] = _crypt(base64.b64decode(value), decrypt=True).decode("utf-8") if value else ""
        return Settings.model_validate(raw)


def save_settings(updates: dict) -> Settings:
    with LOCK:
        current = load_settings().model_dump()
        for key, value in updates.items():
            if key in Settings.model_fields:
                if key in SECRET_FIELDS and not value:
                    continue
                current[key] = value
        # Older clients can initialize independent credentials through common fields.
        # An explicit role update or clear always takes precedence.
        for role in ("a", "b", "c"):
            for field in ("api_base", "api_key"):
                role_field = f"{role}_{field}"
                if (field in updates and updates[field] and not current[role_field]
                        and role_field not in updates and not updates.get("clear_" + role_field)):
                    current[role_field] = updates[field]
        for key in SECRET_FIELDS:
            if updates.get("clear_" + key):
                current[key] = ""
        settings = Settings.model_validate(current)
        stored = settings.model_dump()
        if os.name == "nt":
            for key in SECRET_FIELDS:
                secret = stored.pop(key)
                stored[key + "_protected"] = base64.b64encode(_crypt(secret.encode())).decode() if secret else ""
        temp = DATA / "settings.tmp"
        temp.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
        if os.name != "nt":
            temp.chmod(0o600)
        os.replace(temp, DATA / "settings.json")
        return settings
