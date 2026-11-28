"""Check browser-use's local browser daemon without sending any model requests."""

import asyncio
import json
import os

from studio.settings import DATA

os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")


async def main():
    from browser_use import Browser

    browser = Browser(
        "chromium", headless=True, user_data_dir=DATA / "browser-smoke-profile",
        executable_path="C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
        allowed_domains=["127.0.0.1", "localhost"],
    )
    try:
        await asyncio.wait_for(browser.start(), timeout=90)
        result = {"ok": True, "message": "browser-use 本地浏览器启动及连接成功；未调用模型"}
        (DATA / "browser-probe.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
    finally:
        await browser.stop()


if __name__ == "__main__":
    asyncio.run(main())
