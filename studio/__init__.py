"""Local novel-to-comic workbench."""

import os


def normalize_proxy_environment():
    """httpx accepts IPv6 literals but not IPv6 /128 entries in NO_PROXY."""
    for key in ("NO_PROXY", "no_proxy"):
        value = os.environ.get(key)
        if value:
            hosts = value.split(",")
            cleaned = [host.strip().removesuffix("/128") if ":" in host else host.strip() for host in hosts]
            os.environ[key] = ",".join(dict.fromkeys(cleaned))


normalize_proxy_environment()
