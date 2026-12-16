"""Per-Bot X11/noVNC desktop lifecycle for the hosted computer.

Each visible Bot gets its own X display, Chromium CDP port, VNC socket and
websockify/noVNC endpoint.  The InstaBox port publisher exposes only the
websockify HTTP port; the VNC socket stays loopback-only.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class DisplayRuntime:
    bot_id: str
    display: int
    cdp_port: int
    vnc_port: int
    web_port: int
    token: str
    viewer_url: str
    processes: list[subprocess.Popen]
    token_file: Path


class DisplayError(RuntimeError):
    pass


class DisplayManager:
    def __init__(self, data_dir: Path, host_module=None):
        self.data_dir = Path(data_dir)
        self.host = host_module
        self.root = self.data_dir / "computer" / "bot-displays"
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._runs: dict[str, DisplayRuntime] = {}

    def _available(self) -> None:
        missing = [x for x in ("Xvfb", "openbox", "x11vnc", "websockify") if not shutil.which(x)]
        if not Path("/usr/share/novnc").is_dir():
            missing.append("/usr/share/novnc")
        if missing:
            raise DisplayError("Per-Bot desktop dependencies missing: " + ", ".join(missing))

    @staticmethod
    def _number(bot_id: str, base: int, span: int) -> int:
        return base + (int(hashlib.sha256(str(bot_id).encode()).hexdigest()[:8], 16) % span)

    def _ports(self, bot_id: str) -> tuple[int, int, int, int]:
        display = self._number(bot_id, 10, 80)
        # Keep the three port ranges aligned to the display number.
        return display, 9222 + display, 5900 + display, 6080 + display

    @staticmethod
    def _port_open(port: int, timeout: float = 0.25) -> bool:
        sock = socket.socket()
        sock.settimeout(timeout)
        try:
            sock.connect(("127.0.0.1", int(port)))
            return True
        except OSError:
            return False
        finally:
            sock.close()

    @classmethod
    def _runtime_healthy(cls, runtime: DisplayRuntime) -> bool:
        # Ports are the ground truth: after a service restart this process's
        # Popen handles are gone (or belong to a dead incarnation) while the
        # Xvfb/x11vnc/websockify processes from the previous incarnation may
        # still be serving perfectly well. Trusting poll() alone reported
        # healthy desktops as unreachable and made ensure() spawn duplicate
        # stacks that then failed on the already-bound display/ports.
        return cls._port_open(runtime.vnc_port) and cls._port_open(runtime.web_port)

    def display_for(self, bot_id: str) -> int:
        """X display number for a Bot's desktop (running runtime or hash-derived)."""
        with self._lock:
            run = self._runs.get(str(bot_id or ""))
            if run:
                return run.display
        return self._ports(str(bot_id or ""))[0]

    def ensure(self, bot_id: str, public_base: str = "") -> DisplayRuntime:
        bot_id = str(bot_id or "").strip()
        if not bot_id:
            raise DisplayError("A Bot id is required for a desktop.")
        with self._lock:
            old = self._runs.get(bot_id)
            if old and self._runtime_healthy(old):
                return old
            if old:
                self.stop(bot_id)
            self._available()
            display, cdp, vnc, web = self._ports(bot_id)
            # A previous server incarnation may have orphaned Xvfb/websockify
            # on these exact ports; a fresh spawn would die on the bound
            # display/ports and leave a black takeover screen. Clear any
            # stale listeners on OUR computed ports before spawning.
            for _port in (vnc, web):
                if self._port_open(_port) and shutil.which("fuser"):
                    try:
                        subprocess.run(["fuser", "-k", f"{_port}/tcp"], capture_output=True, timeout=10)
                    except Exception:
                        pass
            time.sleep(0.3)
            # Avoid colliding with another active Bot after a hash collision.
            used = {r.display for r in self._runs.values()}
            for _ in range(80):
                if display not in used:
                    break
                display += 1; cdp += 1; vnc += 1; web += 1
            work = self.root / hashlib.sha256(bot_id.encode()).hexdigest()[:24]
            work.mkdir(parents=True, exist_ok=True)
            token = secrets.token_urlsafe(24)
            token_file = work / "tokens"
            # websockify's TokenFile parser splits on r":\s" (colon + whitespace):
            # "token:localhost:5981" is a syntax error there and the token is
            # never registered, so every VNC connect was closed -> black
            # takeover screen. Format must be "token: host:port".
            token_file.write_text(f"{token}: localhost:{vnc}\n", encoding="utf-8")
            os.chmod(token_file, 0o600)
            env = dict(os.environ)
            env["DISPLAY"] = f":{display}"
            procs: list[subprocess.Popen] = []
            try:
                procs.append(subprocess.Popen(["Xvfb", f":{display}", "-screen", "0", "1280x800x24", "-nolisten", "tcp", "-ac"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                procs.append(subprocess.Popen(["openbox"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                procs.append(subprocess.Popen(["x11vnc", "-display", f":{display}", "-rfbport", str(vnc), "-localhost", "-forever", "-shared", "-nopw", "-noxdamage"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                # With TokenFile the token map supplies the VNC target; passing
                # a second positional target makes websockify exit with
                # "Too many arguments" on current Debian releases.
                procs.append(subprocess.Popen(["websockify", "--web=/usr/share/novnc", "--token-plugin=TokenFile", f"--token-source={token_file}", str(web)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if any(p.poll() is not None for p in procs):
                        failed = next((p for p in procs if p.poll() is not None), None)
                        raise DisplayError(f"A desktop service exited during startup (exit {failed.returncode if failed else 'unknown'}).")
                    if self._port_open(vnc) and self._port_open(web):
                        break
                    time.sleep(0.1)
                if not (self._port_open(vnc) and self._port_open(web)):
                    raise DisplayError("Desktop services did not open their local VNC and viewer ports within 5 seconds.")
            except Exception as exc:
                self.stop_processes(procs)
                raise DisplayError(f"Could not start Bot desktop: {exc}") from exc
            viewer = (public_base.rstrip("/") + f"/vnc.html?autoconnect=1&resize=scale&path=websockify?token={token}") if public_base else f"http://127.0.0.1:{web}/vnc.html?autoconnect=1&resize=scale&path=websockify?token={token}"
            if self.host is not None:
                try:
                    published = self.host.port_publish(web, f"zerothebot-{hashlib.sha256(bot_id.encode()).hexdigest()[:10]}", "public")
                    viewer = str(published.get("url") or viewer).rstrip("/") + f"/vnc.html?autoconnect=1&resize=scale&path=websockify?token={token}"
                except Exception as exc:
                    self.stop_processes(procs)
                    raise DisplayError(f"Could not publish the Bot desktop stream: {exc}") from exc
            run = DisplayRuntime(bot_id, display, cdp, vnc, web, token, viewer, procs, token_file)
            self._runs[bot_id] = run
            return run

    @staticmethod
    def stop_processes(procs: list[subprocess.Popen]) -> None:
        for p in reversed(procs):
            try:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait(timeout=2)
            except Exception:
                try: p.kill()
                except Exception: pass

    def stop(self, bot_id: str) -> None:
        with self._lock:
            run = self._runs.pop(str(bot_id), None)
            if not run:
                return
            if self.host is not None:
                try: self.host.port_unpublish(run.web_port)
                except Exception: pass
            self.stop_processes(run.processes)

    def runtime(self, bot_id: str) -> DisplayRuntime | None:
        with self._lock:
            return self._runs.get(str(bot_id))

    def stop_all(self) -> None:
        for bot_id in list(self._runs):
            self.stop(bot_id)
