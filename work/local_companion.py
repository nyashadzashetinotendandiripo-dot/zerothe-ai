#!/usr/bin/env python3
"""ZerotheBot local computer companion.

Runs on the user's own computer (not the hosted desktop). It pairs once with a
short code from Settings > Local computers, then polls the backend for approved
commands and returns their output.

Usage:
  python work/local_companion.py --server https://<backend> --api-token <service token> --pair CODE
  python work/local_companion.py --server https://<backend> --api-token <service token>

The pairing token is stored in ~/.zerothebot-local.json (mode 0600 where the
platform supports it). Commands are always executed locally; the backend only
queues them. A computer set to "never" in the app rejects new commands before
they reach this process.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".zerothebot-local.json"


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(data: dict) -> None:
    CONFIG.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG, 0o600)
    except OSError:
        pass


def request(server: str, api_token: str, path: str, body: dict | None = None,
            computer_token: str = "", timeout: float = 60) -> dict:
    url = server.rstrip("/") + path
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    req.add_header("Authorization", "Bearer " + api_token)
    req.add_header("Content-Type", "application/json")
    if computer_token:
        req.add_header("X-Computer-Token", computer_token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def run_command(command: str, cwd: str, timeout_s: int) -> dict:
    # Structured file operations ride the same queued-command channel with a
    # ZT_FILE_ prefix so the server-side permission/approval flow still applies.
    if command.startswith("ZT_FILE_READ:"):
        import base64 as _b64
        rel = command[len("ZT_FILE_READ:"):]
        try:
            target = (Path(cwd) / rel) if cwd and not os.path.isabs(rel) else Path(rel)
            data = target.read_bytes()[:200_000]
            return {"exit_code": 0, "stdout": _b64.b64encode(data).decode(), "stderr": ""}
        except Exception as exc:  # noqa: BLE001
            return {"exit_code": -1, "stdout": "", "stderr": str(exc)}
    if command.startswith("ZT_FILE_WRITE:"):
        import base64 as _b64
        rest = command[len("ZT_FILE_WRITE:"):]
        rel, _, payload = rest.partition(":")
        try:
            target = (Path(cwd) / rel) if cwd and not os.path.isabs(rel) else Path(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            data = _b64.b64decode(payload)
            target.write_bytes(data)
            return {"exit_code": 0, "stdout": f"wrote {len(data)} bytes to {target}", "stderr": ""}
        except Exception as exc:  # noqa: BLE001
            return {"exit_code": -1, "stdout": "", "stderr": str(exc)}
    cmd = command if os.name == "nt" else ["/bin/sh", "-c", command]
    try:
        proc = subprocess.run(cmd, shell=(os.name == "nt"), cwd=cwd or None,
                              capture_output=True, timeout=max(1, timeout_s))
        return {"exit_code": proc.returncode,
                "stdout": proc.stdout.decode("utf-8", "replace")[-200_000:],
                "stderr": proc.stderr.decode("utf-8", "replace")[-50_000:]}
    except subprocess.TimeoutExpired:
        return {"exit_code": -1, "stdout": "", "stderr": f"Command timed out after {timeout_s}s."}
    except Exception as exc:  # noqa: BLE001 - report any launch failure to the app
        return {"exit_code": -1, "stdout": "", "stderr": str(exc)}


def main() -> int:
    ap = argparse.ArgumentParser(description="ZerotheBot local computer companion")
    ap.add_argument("--server", help="Backend base URL, e.g. https://host (saved after first run)")
    ap.add_argument("--api-token", help="ZerotheBot service/API token (or ZEROTHEBOT_TOKEN)")
    ap.add_argument("--pair", help="One-time pairing code from Settings > Local computers")
    ap.add_argument("--name", help="Display name for this computer")
    ap.add_argument("--token", help="Existing local computer token (saved by a previous pairing)")
    ap.add_argument("--once", action="store_true", help="Poll once and exit (for tests)")
    args = ap.parse_args()

    cfg = load_config()
    server = (args.server or cfg.get("server") or "").strip()
    api_token = (args.api_token or os.environ.get("ZEROTHEBOT_TOKEN") or cfg.get("api_token") or "").strip()
    if not server or not api_token:
        print("A server URL and API token are required (--server / --api-token or ZEROTHEBOT_TOKEN).", file=sys.stderr)
        return 2

    computer_token = (args.token or cfg.get("computer_token") or "").strip()
    if args.pair:
        info = request(server, api_token, "/api/local-computers/register",
                       {"code": args.pair, "name": args.name or platform.node() or "My computer",
                        "platform": f"{platform.system()} {platform.release()}"})
        computer_token = info["token"]
        print(f"Paired as {info.get('name')} ({info.get('computer_id')}).")
    if not computer_token:
        print("No computer token. Run once with --pair <code> from Settings > Local computers.", file=sys.stderr)
        return 2

    cfg.update({"server": server, "api_token": api_token, "computer_token": computer_token})
    save_config(cfg)

    print(f"Connected to {server}. Waiting for approved commands (Ctrl+C to stop)...")
    while True:
        try:
            pulled = request(server, api_token, "/api/local-computer/pull", computer_token=computer_token)
        except Exception as exc:  # noqa: BLE001 - keep the companion alive through transient outages
            print(f"poll failed: {exc}", file=sys.stderr)
            time.sleep(5)
            continue
        job = pulled.get("job")
        if not job:
            if args.once:
                print("No queued commands.")
                return 0
            time.sleep(2)
            continue
        result = run_command(job.get("command") or "", job.get("cwd") or "",
                             int(job.get("timeout_seconds") or 60))
        try:
            request(server, api_token, "/api/local-computer/done", {"id": job["id"], **result},
                    computer_token=computer_token)
            print(f"ran {job['id']} -> exit {result['exit_code']}")
        except Exception as exc:  # noqa: BLE001
            print(f"could not report {job['id']}: {exc}", file=sys.stderr)
        if args.once:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
