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


def _socks5_serve(bind: str, port: int, token: str) -> int:
    """Minimal SOCKS5 (CONNECT only, username/password auth) server.

    Lets the ZerotheBot server route Bot browser traffic out through THIS
    machine's home connection: bind it to your Tailscale/WireGuard interface
    only (e.g. --bind 100.x.x.x), then set the Bot proxy in ZerotheBot to
    socks5://{any-user}:{token}@{bind}:{port}. The token is your credential —
    keep it secret and rotate it by restarting with a new one.
    """
    import select
    import socket
    import socketserver
    import threading

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            try:
                self._handle()
            except Exception:
                pass

        def _recv_exact(self, n):
            data = b""
            while len(data) < n:
                chunk = self.request.recv(n - len(data))
                if not chunk:
                    raise ConnectionError("closed")
                data += chunk
            return data

        def _relay(self, left, right):
            socks = [left, right]
            while True:
                readable, _, _ = select.select(socks, [], [], 120)
                if not readable:
                    return
                for s in readable:
                    data = s.recv(65536)
                    if not data:
                        return
                    (right if s is left else left).sendall(data)

        def _handle(self):
            ver = self._recv_exact(1)[0]
            if ver != 5:
                return
            nmethods = self._recv_exact(1)[0]
            methods = self._recv_exact(nmethods)
            if 2 not in methods:
                self.request.sendall(b"\x05\xff")
                return
            self.request.sendall(b"\x05\x02")
            auth = self._recv_exact(1)[0]
            if auth != 1:
                return
            ulen = self._recv_exact(1)[0]
            user = self._recv_exact(ulen).decode("utf-8", "replace")
            plen = self._recv_exact(1)[0]
            pw = self._recv_exact(plen).decode("utf-8", "replace")
            if pw != token:
                self.request.sendall(b"\x01\x01")
                return
            self.request.sendall(b"\x01\x00")
            head = self._recv_exact(4)
            if head[0] != 5 or head[1] != 1:  # CONNECT only
                self.request.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            atyp = head[3]
            if atyp == 1:
                host = socket.inet_ntoa(self._recv_exact(4))
            elif atyp == 3:
                host = self._recv_exact(self._recv_exact(1)[0]).decode("utf-8", "replace")
            elif atyp == 4:
                host = socket.inet_ntop(socket.AF_INET6, self._recv_exact(16))
            else:
                self.request.sendall(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            port = int.from_bytes(self._recv_exact(2), "big")
            try:
                upstream = socket.create_connection((host, port), timeout=30)
            except Exception:
                self.request.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            self.request.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            try:
                self._relay(self.request, upstream)
            finally:
                try:
                    upstream.close()
                except Exception:
                    pass

    class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = Server((bind, port), Handler)
    print(f"SOCKS5 home proxy listening on {bind}:{port} (token auth).")
    print("In ZerotheBot set the Bot proxy to: socks5://home:" + token[:8] + "...@" + f"{bind}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="ZerotheBot local computer companion")
    ap.add_argument("--server", help="Backend base URL, e.g. https://host (saved after first run)")
    ap.add_argument("--api-token", help="ZerotheBot service/API token (or ZEROTHEBOT_TOKEN)")
    ap.add_argument("--pair", help="One-time pairing code from Settings > Local computers")
    ap.add_argument("--name", help="Display name for this computer")
    ap.add_argument("--token", help="Existing local computer token (saved by a previous pairing)")
    ap.add_argument("--once", action="store_true", help="Poll once and exit (for tests)")
    ap.add_argument("--socks", type=int, help="Serve a home SOCKS5 proxy on this port instead of polling (Bot egress via your home connection)")
    ap.add_argument("--socks-token", help="Token clients must present (or ZT_SOCKS_TOKEN)")
    ap.add_argument("--bind", default="0.0.0.0", help="Bind address for --socks (default 0.0.0.0; prefer your Tailscale 100.x IP)")
    args = ap.parse_args()

    if args.socks:
        token = (args.socks_token or os.environ.get("ZT_SOCKS_TOKEN") or "").strip()
        if not token:
            print("--socks needs --socks-token (choose a long random secret).", file=sys.stderr)
            return 2
        return _socks5_serve(args.bind, int(args.socks), token)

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
