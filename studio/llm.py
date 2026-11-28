import asyncio
import base64
import json
from pathlib import Path
from typing import TypeVar

import httpx
from pydantic import BaseModel

from .settings import Settings

T = TypeVar("T", bound=BaseModel)


def endpoint(base: str) -> str:
    if not base.strip():
        raise ValueError("请先在设置中填写模型 API 地址")
    base = base.rstrip("/")
    return base if base.endswith("/chat/completions") else base + "/chat/completions"


def parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char == "{":
            try:
                obj, _ = decoder.raw_decode(text[index:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    raise ValueError("模型未返回有效 JSON")


class ModelClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def ask(self, role: str, system: str, content: str, schema: type[T], image: Path | None = None) -> T:
        settings = self.settings
        settings.require_agents((role,))
        base, key, model = settings.agent_config(role)
        user: str | list = content
        if image:
            # Resize only the review copy; original artwork remains untouched.
            from io import BytesIO
            from PIL import Image
            with Image.open(image) as source:
                source.thumbnail((1536, 1536))
                out = BytesIO()
                source.convert("RGB").save(out, format="JPEG", quality=88)
            encoded = base64.b64encode(out.getvalue()).decode()
            user = [{"type": "text", "text": content},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}}]
        schema_text = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        messages = [
            {"role": "system", "content": system + "\n只返回符合下列schema的JSON，不要Markdown。\n" + schema_text},
            {"role": "user", "content": user},
        ]
        last_error = ""
        async with httpx.AsyncClient(timeout=180) as client:
            for attempt in range(3):
                response = await client.post(
                    endpoint(base),
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "messages": messages, "max_tokens": 6000},
                )
                if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    await asyncio.sleep(2 ** (attempt + 1))
                    continue
                if response.status_code >= 400:
                    # Do not echo upstream bodies, which may contain credentials or private prompts.
                    raise ValueError(f"模型 API 返回 HTTP {response.status_code}，请检查地址、模型名及额度")
                try:
                    raw = response.json()["choices"][0]["message"]["content"]
                    if isinstance(raw, list):
                        raw = "".join(item.get("text", "") for item in raw)
                    return schema.model_validate(parse_json(raw))
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    last_error = str(exc)[:500]
                    messages.append({"role": "user", "content": "上次输出结构错误，请重新输出完整合法JSON。"})
            raise ValueError("模型输出未通过结构校验：" + last_error)

    async def test(self, role: str = "a") -> str:
        response = await self.ask(
            role, "你是连接测试助手。", '请返回 {"approved":true,"issues":[]}', __import__(
                "studio.models", fromlist=["Review"]
            ).Review,
        )
        return (f"智能体 {role.upper()} 文字模型连接成功" if response.approved
                else f"智能体 {role.upper()} 连接成功，返回结构可读取")
