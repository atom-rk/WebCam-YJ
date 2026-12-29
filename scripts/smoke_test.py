#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description="WebCam-YJ quick smoke test")
    parser.add_argument("--web-base", default=os.getenv("WEBCAM_WEB_BASE", "http://127.0.0.1:3000"))
    parser.add_argument("--password", default=os.getenv("WEBCAM_ADMIN_PASSWORD", ""))
    args = parser.parse_args()
    if not args.password:
        print("password is required via --password or WEBCAM_ADMIN_PASSWORD", file=sys.stderr)
        return 2
    base = args.web_base.rstrip("/")
    try:
        with httpx.Client(timeout=10) as client:
            page = client.get(base + "/")
            if page.status_code != 200:
                raise RuntimeError("web page status " + str(page.status_code))
            config = client.get(base + "/app-config")
            if config.status_code != 200 or "streamToken" in config.text:
                raise RuntimeError("app-config invalid or leaks token")
            login = client.post(base + "/login", json={"password": args.password})
            if login.status_code != 200:
                raise RuntimeError("login status " + str(login.status_code))
            health = client.get(base + "/api/healthz")
            if health.status_code != 200:
                raise RuntimeError("healthz status " + str(health.status_code))
            meta = client.get(base + "/api/stream-meta")
            if meta.status_code != 200:
                raise RuntimeError("stream-meta status " + str(meta.status_code))
            body = health.json()
            print("SMOKE OK:", "status=" + str(body.get("status")), "device=" + str(meta.json().get("device_name")))
            return 0
    except Exception as exc:
        print("SMOKE FAIL:", type(exc).__name__, exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
