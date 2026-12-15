"""Admin-only Engineering Bot tools and isolated source workspaces.

The bot edits a private project copy. Checks run in bubblewrap (Linux) or the
existing scrubbed WSL runner (Windows); it never receives a general host shell.
"""
from __future__ import annotations

import difflib
import base64
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import auth, paths
from .db import new_id, now
from .tooling import Risk, ToolContext, ToolResult, ToolSpec, i, obj, s

_OMIT = {".git", ".venv", "venv", "node_modules", "android", ".expo", "build", "dist", "work",
         "data", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "coverage", ".next"}
_GENERATED = _OMIT | {".engineering-venv", ".engineering-export"}
_SECRET_NAMES = re.compile(r"(^|[._-])(\.env($|[._-])|secrets?|credentials?|.*\.pem$|.*\.key$|.*\.p12$|.*\.pfx$)", re.I)
_CHECKS = {
    "python_compile": ("Compile Python modules", "python3 -m compileall -q core service plugins"),
    "backend_tests": ("Backend test suite", "python3 -m venv .engineering-venv && .engineering-venv/bin/pip install -q -r requirements-service.txt pytest && .engineering-venv/bin/python -m pytest -q tests"),
    "android_bundle": ("Android JavaScript bundle", "cd rn-app && npm ci --no-audit --no-fund && npx expo export --platform android --output-dir ../.engineering-export"),
}


class EngineeringError(RuntimeError):
    pass


def source_root() -> Path:
    """Resolve the checked-out application source, never the shared user files."""
    raw = os.environ.get("ZEROTHEBOT_SOURCE_ROOT")
    root = Path(raw).expanduser().resolve() if raw else Path(__file__).resolve().parent.parent
    if not (root / "main.py").is_file() or not (root / "service" / "server.py").is_file():
        raise EngineeringError("The source checkout is unavailable. Set ZEROTHEBOT_SOURCE_ROOT to the ZerotheBot repository.")
    if not (root / ".git").exists():
        raise EngineeringError("The configured ZerotheBot source folder is not a Git checkout.")
    return root


class Engineering:
    def __init__(self, engine):
        self.engine = engine
        self.db = engine.db

    def is_bot(self, bot_id: str, owner: str) -> bool:
        return bool(owner and auth.is_admin(owner) and self.db.one(
            "SELECT bot_id FROM engineering_bots WHERE bot_id=? AND owner=?", (bot_id, owner)))

    def bot_for(self, owner: str) -> dict | None:
        row = self.db.one("SELECT bot_id FROM engineering_bots WHERE owner=?", (owner,))
        if not row:
            return None
        bot = self.engine.bots.get(row["bot_id"], owner=owner)
        return bot

    def machine_id(self) -> str:
        configured = str(self.engine.settings.get("engineering.machine_id", "") or os.environ.get("ZEROTHEBOT_ENGINEERING_MACHINE_ID", "")).strip()
        if configured:
            return configured
        # Existing ZerotheBot deployments already name their backend host in
        # the Android build config. Reuse that identifier so the admin does not
        # have to paste a machine id on this single-machine installation.
        try:
            text = (source_root() / "rn-app" / "build.sh").read_text(encoding="utf-8")
            match = re.search(r"https://8765-([a-z0-9]{12,48})\.instabox\.tech", text)
            if match:
                return "m_" + match.group(1)
        except (EngineeringError, OSError):
            pass
        return ""

    def ensure_bot(self, owner: str) -> dict:
        if not auth.is_admin(owner):
            raise EngineeringError("Admin access required.")
        existing = self.bot_for(owner)
        if existing:
            return self.refresh_bot_instructions(owner) or existing
        bot = self.engine.bots.create(
            "Admin Engineer", emoji="🛠️", owner=owner, label="Admin engineering",
            job="Diagnose, implement, and verify ZerotheBot application fixes for its administrator.",
            instructions=(
                "You are the administrator's software engineering agent for the ZerotheBot application. "
                "When asked to fix a feature, reproduce the issue from source, inspect the smallest relevant area, "
                "create an isolated engineering task, edit only its project copy, use engineering_run_command for "
                "focused reproduction and regression commands, run the relevant fixed checks, inspect the diff, "
                "and report evidence and remaining limitations. Never claim a test passed unless its tool returned "
                "success. Use engineering tools for source code, not the shared user workspace. "
                "Do not access secrets or the live service directory. Deployment is a separate approval-gated operation. "
                "Do not add voice features unless the administrator explicitly asks."
            ), approval_mode="ask", step_limit=80,
        )
        self.db.insert("engineering_bots", {"bot_id": bot["id"], "owner": owner, "created_at": now()})
        return bot

    def refresh_bot_instructions(self, owner: str) -> dict | None:
        """Keep the registered engineer's workflow guidance current without changing its user settings."""
        if not auth.is_admin(owner):
            raise EngineeringError("Admin access required.")
        bot = self.bot_for(owner)
        if not bot:
            return None
        instructions = (
            "You are the administrator's software engineering agent for the ZerotheBot application. "
            "For each coding request, reproduce and diagnose the issue, create a private engineering task, "
            "edit only that task's source copy, run engineering_run_command for focused reproduction and "
            "regression commands, run the relevant fixed project checks, inspect engineering_diff, then report "
            "what changed and the exact verification results. Never claim a check passed unless its tool returned "
            "success. Use only engineering tools for project source. Never access secrets or the live service "
            "directory. The release operation remains separate and approval-gated. Do not add voice features "
            "unless the administrator explicitly asks."
        )
        return self.engine.bots.update(bot["id"], owner=owner, instructions=instructions)
        return bot

    def dashboard(self, owner: str) -> dict:
        bot = self.bot_for(owner)
        tasks = self.db.query("SELECT id,title,status,created_at,updated_at,last_check,last_check_status FROM engineering_tasks WHERE owner=? ORDER BY updated_at DESC LIMIT 20", (owner,))
        releases = self.db.query("SELECT id,task_id,machine_id,status,files,check_id,check_status,apk_sha256,apk_url,backend_restart,bundle_path,created_at,details FROM engineering_releases WHERE owner=? ORDER BY created_at DESC LIMIT 10", (owner,))
        for release in releases:
            release["bundle_url"] = f"/api/admin/engineering/releases/{release['id']}/bundle" if release.get("bundle_path") else ""
            release.pop("bundle_path", None)
            try:
                release["files"] = json.loads(release.get("files") or "[]")
                release["details"] = json.loads(release.get("details") or "{}")
            except (ValueError, TypeError):
                release["files"], release["details"] = [], {}
        try:
            root = source_root()
            available, why = self._sandbox_status()
            source = {"available": True, "root_name": root.name, "sandbox_available": available, "sandbox_reason": why}
        except EngineeringError as exc:
            source = {"available": False, "reason": str(exc), "sandbox_available": False}
        machine_id = self.machine_id()
        try:
            from . import sandbox_cloud
            key_set = bool(sandbox_cloud.api_key())
        except Exception:
            key_set = False
        return {"bot": bot, "tasks": tasks, "releases": releases, "source": source,
                "deployment": {"configured": bool(machine_id and key_set), "machine_id": machine_id,
                               "remote_root": "/data/home/zerothebot",
                               "message": "Ready after a successful sandbox check; every release requires admin approval." if machine_id and key_set else "Set the InstaBox machine ID and connect the InstaBox API key to enable deployment."}}

    def set_machine_id(self, machine_id: str) -> str:
        value = str(machine_id or "").strip()
        if value and not re.fullmatch(r"m_[a-z0-9]{12,48}", value):
            raise EngineeringError("Enter an InstaBox machine ID such as m_ followed by its lowercase letters and numbers.")
        self.engine.settings.set("engineering.machine_id", value)
        return value

    @staticmethod
    def _sandbox_status() -> tuple[bool, str]:
        if os.name == "nt":
            from . import sandbox_linux
            return sandbox_linux.available()
        from . import sandbox_bwrap
        return sandbox_bwrap.available()

    def _task(self, task_id: str, owner: str, thread_id: str | None = None) -> tuple[dict, Path]:
        row = self.db.one("SELECT * FROM engineering_tasks WHERE id=? AND owner=?", (task_id, owner))
        if not row:
            raise EngineeringError("No engineering task with that id belongs to this admin.")
        if thread_id is not None and row.get("thread_id", "") != thread_id:
            raise EngineeringError("That task belongs to a different engineering chat. Create a task in this chat first.")
        root = Path(row["workspace"]).resolve()
        base = (paths.data_dir() / "engineering" / hashlib.sha256(owner.encode()).hexdigest()[:16]).resolve()
        if not root.is_relative_to(base) or not root.is_dir():
            raise EngineeringError("The task workspace is missing or outside its private project folder.")
        return row, root

    def create_task(self, owner: str, bot_id: str, title: str, thread_id: str = "") -> dict:
        if not self.engine.admin.cloud_agent_enabled():
            raise EngineeringError("Cloud Agent delegation is disabled by the administrator.")
        if not self.is_bot(bot_id, owner):
            raise EngineeringError("Engineering workspaces are available only to the registered admin engineering bot.")
        root = source_root()
        active = int(self.db.scalar("SELECT COUNT(*) FROM engineering_tasks WHERE owner=? AND thread_id=? AND status='active'",
                                    (owner, str(thread_id or "")), 0))
        if active >= 3:
            raise EngineeringError("This admin already has three active engineering workspaces. Close one before starting another.")
        task_id = new_id(12)
        base = paths.data_dir() / "engineering" / hashlib.sha256(owner.encode()).hexdigest()[:16]
        base.mkdir(parents=True, exist_ok=True)
        dest = (base / task_id).resolve()
        ignore = shutil.ignore_patterns(*_OMIT, ".env", ".env.*", "*.pem", "*.p12", "*.pfx", "*.key", "*.sqlite3", "*.db")
        shutil.copytree(root, dest, ignore=ignore, symlinks=False)
        # The private copy gets its own local history so a review diff has a
        # clear baseline, without adding files or refs to the live checkout.
        self._git(["init", "-q"], dest)
        self._git(["config", "user.name", "ZerotheBot Engineering"], dest)
        self._git(["config", "user.email", "engineering@zerothebot.invalid"], dest)
        self._git(["add", "-A"], dest)
        self._git(["commit", "-q", "-m", "Engineering task baseline"], dest)
        stamp = now()
        row = {"id": task_id, "owner": owner, "bot_id": bot_id, "thread_id": str(thread_id or ""), "title": str(title or "Application fix").strip()[:160],
               "workspace": str(dest), "status": "active", "created_at": stamp, "updated_at": stamp,
               "last_check": "", "last_check_status": ""}
        self.db.insert("engineering_tasks", row)
        return {k: row[k] for k in ("id", "title", "status", "created_at", "updated_at")}

    @staticmethod
    def _git(args: list[str], cwd: Path) -> str:
        # Drop externally injected GIT_CONFIG_* overrides. A Bot's task should
        # get a clean baseline regardless of settings on the service process.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
        p = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=60, env=env)
        if p.returncode:
            raise EngineeringError((p.stderr or p.stdout or "Git operation failed.")[-2000:])
        return p.stdout

    def _safe_file(self, root: Path, rel: str) -> Path:
        raw = str(rel or "").replace("\\", "/").strip()
        if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw) or "\x00" in raw:
            raise EngineeringError("Use a project-relative file path.")
        parts = Path(raw).parts
        if any(p in ("..", ".git") for p in parts) or any(_SECRET_NAMES.search(p) for p in parts):
            raise EngineeringError("That path is protected from engineering tools.")
        target = (root / Path(*parts)).resolve()
        if not target.is_relative_to(root):
            raise EngineeringError("The path escapes this engineering workspace.")
        return target

    def list_files(self, task_id: str, owner: str, query: str = "", limit: int = 200,
                   thread_id: str | None = None) -> list[str]:
        _, root = self._task(task_id, owner, thread_id)
        found = []
        needle = str(query or "").lower()
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in _GENERATED and d != ".git"]
            for name in files:
                p = Path(base) / name
                rel = p.relative_to(root).as_posix()
                if _SECRET_NAMES.search(name) or (needle and needle not in rel.lower()):
                    continue
                found.append(rel)
                if len(found) >= max(1, min(int(limit or 200), 400)):
                    return sorted(found)
        return sorted(found)

    def read_file(self, task_id: str, owner: str, rel: str, max_bytes: int = 100_000,
                  start_line: int = 1, line_count: int = 0, thread_id: str | None = None) -> str:
        _, root = self._task(task_id, owner, thread_id)
        path = self._safe_file(root, rel)
        if not path.is_file():
            raise EngineeringError("That project file does not exist.")
        data = path.read_bytes()
        if b"\0" in data[:4096]:
            raise EngineeringError("That file is binary; text reading is disabled.")
        text = data[:max(1, min(int(max_bytes or 100_000), 120_000))].decode("utf-8", errors="replace")
        if line_count:
            lines = text.splitlines()
            start = max(1, int(start_line or 1)) - 1
            count = max(1, min(int(line_count), 500))
            header = f"[Lines {start + 1}-{min(start + count, len(lines))} of {len(lines)} in returned text]\\n"
            return header + "\\n".join(lines[start:start + count])
        return text

    def write_file(self, task_id: str, owner: str, rel: str, content: str,
                   thread_id: str | None = None) -> str:
        _, root = self._task(task_id, owner, thread_id)
        path = self._safe_file(root, rel)
        if len(str(content).encode("utf-8")) > 200_000:
            raise EngineeringError("Each write is limited to 200 KB. Split the change into smaller files.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(content), encoding="utf-8", newline="")
        self.db.execute("UPDATE engineering_tasks SET updated_at=?,last_check_status='',last_check_output='' WHERE id=?", (now(), task_id))
        return path.relative_to(root).as_posix()

    def diff(self, task_id: str, owner: str, max_chars: int = 18_000,
             thread_id: str | None = None) -> str:
        _, root = self._task(task_id, owner, thread_id)
        diff = self._git(["diff", "--no-ext-diff", "--binary", "HEAD"], root)
        status = self._git(["status", "--short", "--untracked-files=all"], root)
        if status.strip():
            # Include newly created files in review output; secrets and git state
            # are excluded by the same path policy as file writes.
            for line in status.splitlines():
                rel = line[3:].strip()
                if any(part in _GENERATED for part in Path(rel).parts):
                    continue
                try:
                    p = self._safe_file(root, rel)
                except EngineeringError:
                    continue
                if p.is_file() and rel not in diff:
                    try:
                        text = p.read_text(encoding="utf-8")
                    except (UnicodeError, OSError):
                        continue
                    diff += "\n" + "\n".join(difflib.unified_diff([], text.splitlines(), fromfile="/dev/null", tofile=rel, lineterm="")) + "\n"
        return diff[:max(1, min(int(max_chars or 18_000), 20_000))] or "No project changes yet."

    def close_task(self, task_id: str, owner: str, thread_id: str | None = None) -> None:
        self._task(task_id, owner, thread_id)
        self.db.execute("UPDATE engineering_tasks SET status='completed',updated_at=? WHERE id=? AND owner=?",
                        (now(), task_id, owner))

    def _changed_files(self, task_id: str, owner: str, thread_id: str | None = None) -> tuple[Path, list[tuple[str, str]]]:
        row, root = self._task(task_id, owner, thread_id)
        if row.get("last_check_status") != "passed":
            raise EngineeringError("Run a sandbox check successfully after your last edit before requesting deployment.")
        status = self._git(["status", "--short", "--untracked-files=all"], root)
        changed: list[tuple[str, str]] = []
        omitted = _OMIT | {".engineering-venv", ".engineering-export"}
        for line in status.splitlines():
            if len(line) < 4:
                continue
            mark, raw = line[:2], line[3:].strip()
            if " -> " in raw:
                raw = raw.split(" -> ", 1)[1]
            try:
                path = self._safe_file(root, raw)
            except EngineeringError:
                continue
            rel = path.relative_to(root).as_posix()
            if any(part in omitted for part in Path(rel).parts):
                continue
            if rel.startswith(".engineering-") or rel.startswith(".git/"):
                continue
            if path.is_file():
                size = path.stat().st_size
                if size > 12_000_000:
                    raise EngineeringError(f"{rel} is too large for the release uploader (12 MB per file).")
                changed.append((rel, "upload"))
            elif "D" in mark:
                changed.append((rel, "delete"))
        if not changed:
            raise EngineeringError("There are no source changes to deploy.")
        if len(changed) > 80:
            raise EngineeringError("A release is limited to 80 changed files. Split this into smaller tasks.")
        total = sum((root / rel).stat().st_size for rel, action in changed if action == "upload")
        if total > 35_000_000:
            raise EngineeringError("A release is limited to 35 MB of changed files.")
        return root, changed

    @staticmethod
    def _remote_exec(client, machine_id: str, command: str, timeout: int = 90) -> dict:
        result = client.call("POST", f"/v1/machines/{machine_id}/exec",
                             {"cmd": command, "timeoutSeconds": max(10, min(timeout, 600))})
        if result.get("exitCode") != 0 or result.get("timedOut") or result.get("oomKilled"):
            msg = (result.get("stderr") or result.get("stdout") or "Remote command failed.")[-3000:]
            raise EngineeringError(msg)
        return result

    def deploy(self, task_id: str, owner: str, thread_id: str | None = None) -> dict:
        """Upload only reviewed changed files, build and publish on the configured InstaBox VM."""
        root, changed = self._changed_files(task_id, owner, thread_id)
        machine_id = self.machine_id()
        if not machine_id:
            raise EngineeringError("Set the InstaBox machine ID in Admin → Engineering before deploying.")
        from . import sandbox_cloud
        key = sandbox_cloud.api_key()
        if not key:
            raise EngineeringError("InstaBox is not connected. Save its API key in Admin → Integrations first.")
        client = sandbox_cloud.Client(key, timeout=690)
        remote_root = "/data/home/zerothebot"
        backup = f"/tmp/zerothebot-engineering-backups/{task_id}-{int(time.time())}"
        rels = [rel for rel, _ in changed]
        actions = {rel: action for rel, action in changed}
        manifest = base64.b64encode(json.dumps({"root": remote_root, "backup": backup, "paths": rels}).encode()).decode()
        backup_code = (
            "import os,shutil,base64,json; d=json.loads(base64.b64decode('" + manifest + "')); "
            "root=os.path.realpath(d['root']); b=d['backup']; os.makedirs(b,exist_ok=True); "
            "[(os.makedirs(os.path.dirname(os.path.join(b,p)),exist_ok=True),shutil.copy2(os.path.join(root,p),os.path.join(b,p))) "
            "for p in d['paths'] if os.path.isfile(os.path.join(root,p))]; "
            "open(os.path.join(b,'manifest.json'),'w').write(json.dumps(d)); print('backup ready')"
        )
        self._remote_exec(client, machine_id, "python3 -c " + shlex.quote(backup_code))
        api_base = client.base
        try:
            for rel, action in changed:
                encoded_path = urllib.parse.urlencode({"path": f"{remote_root}/{rel}", "parents": "true"})
                url = f"{api_base}/v1/machines/{machine_id}/files?{encoded_path}"
                if action == "delete":
                    script = (
                        "import os,base64; root=os.path.realpath('" + remote_root + "'); "
                        "p=os.path.realpath(os.path.join(root,base64.b64decode('" + base64.b64encode(rel.encode()).decode() + "').decode())); "
                        "assert p.startswith(root+os.sep); os.remove(p) if os.path.isfile(p) else None"
                    )
                    self._remote_exec(client, machine_id, "python3 -c " + shlex.quote(script))
                    continue
                request = urllib.request.Request(url, data=(root / rel).read_bytes(), method="PUT",
                                                 headers=client._headers({"Content-Type": "application/octet-stream"}))
                with urllib.request.urlopen(request, timeout=180) as response:
                    if response.status not in (200, 201, 204):
                        raise EngineeringError(f"InstaBox file upload failed for {rel} (HTTP {response.status}).")
        except Exception as exc:
            self._restore_remote(client, machine_id, backup, rels, remote_root)
            raise EngineeringError(f"Upload failed; the original source files were restored. {str(exc)[:1200]}") from exc
        try:
            build_cmd = f"cd {shlex.quote(remote_root)} && bash rn-app/build.sh && bash rn-app/publish.sh && sha256sum /tmp/apkserve/ZerotheBot.apk"
            build = self._remote_exec(client, machine_id, build_cmd, timeout=600)
        except Exception as exc:
            self._restore_remote(client, machine_id, backup, rels, remote_root)
            raise EngineeringError(f"Release build failed; the changed source files were restored. {str(exc)[:1800]}") from exc
        output = (build.get("stdout") or "").strip()
        restart_code = '''import glob, os, signal, subprocess, sys, time, urllib.request
root = "/data/home/zerothebot"
pid = None
for filename in glob.glob("/proc/[0-9]*/cmdline"):
    try:
        candidate = int(filename.split("/")[2])
        cmdline = open(filename, "rb").read().replace(b"\\0", b" ")
        if b"main.py" in cmdline and b"--service" in cmdline and candidate != os.getpid():
            pid = candidate
            break
    except Exception:
        pass
if pid is None:
    raise SystemExit("No running ZerotheBot service process found")
env = {}
for item in open(f"/proc/{pid}/environ", "rb").read().split(b"\\0"):
    if b"=" in item:
        key, value = item.split(b"=", 1)
        env[key.decode(errors="ignore")] = value.decode(errors="ignore")
time.sleep(40)
os.kill(pid, signal.SIGTERM)
for _ in range(30):
    if not os.path.exists(f"/proc/{pid}"):
        break
    time.sleep(0.5)
log = open(root + "/service.log", "ab", buffering=0)
child = subprocess.Popen([root + "/.venv/bin/python", "main.py", "--service"], cwd=root, env=env,
                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
for _ in range(40):
    if child.poll() is not None:
        raise SystemExit(f"service exited with {child.returncode}")
    try:
        urllib.request.urlopen("http://127.0.0.1:8765/api/health", timeout=2)
        print("SERVICE_HEALTHY")
        break
    except Exception:
        time.sleep(1)
else:
    raise SystemExit("service health check failed")
'''
        encoded_restart = base64.b64encode(restart_code.encode()).decode()
        launcher = "import base64;exec(base64.b64decode('" + encoded_restart + "'))"
        restart_cmd = "setsid nohup python3 -c " + shlex.quote(launcher) + " >/tmp/zerothebot-engineering-restart.log 2>&1 </dev/null & echo BACKEND_RESTART_QUEUED"
        restart_status = "queued"
        try:
            self._remote_exec(client, machine_id, restart_cmd, timeout=20)
        except Exception as exc:
            restart_status = "not_queued"
            self.engine.log.exception("APK published but backend restart could not be scheduled: %s", exc)
        apk_sha256 = output.splitlines()[-1].split()[0] if output else ""
        apk_url = f"https://8888-{machine_id[2:]}.instabox.tech/ZerotheBot.apk"
        task_row = self.db.one("SELECT last_check,last_check_status,last_check_output FROM engineering_tasks WHERE id=? AND owner=?", (task_id, owner)) or {}
        release_id = new_id(16)
        bundle_path = ""
        try:
            bundle = io.BytesIO()
            report = {"release_id": release_id, "task_id": task_id, "changed_files": [rel for rel, _ in changed],
                      "deleted_files": [rel for rel, action in changed if action == "delete"],
                      "check": {"name": task_row.get("last_check", ""), "status": task_row.get("last_check_status", ""),
                                "output": str(task_row.get("last_check_output") or "")[-18000:]},
                      "apk_sha256": apk_sha256, "apk_url": apk_url, "machine_id": machine_id, "created_at": now()}
            with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("release-report.json", json.dumps(report, ensure_ascii=False, indent=2))
                archive.writestr("review.diff", self.diff(task_id, owner, thread_id=thread_id))
                for rel, action in changed:
                    archive.writestr("source/" + rel, (root / rel).read_bytes() if action == "upload" else b"")
            bundle_dir = paths.data_dir() / "engineering-releases" / hashlib.sha256(owner.encode()).hexdigest()[:24]
            bundle_dir.mkdir(parents=True, exist_ok=True)
            bundle_file = bundle_dir / (release_id + ".zip")
            bundle_file.write_bytes(bundle.getvalue())
            try:
                os.chmod(bundle_file, 0o600)
            except OSError:
                pass
            bundle_path = str(bundle_file)
        except Exception as exc:
            self.engine.log.exception("Release %s published, but its review bundle could not be stored: %s", release_id, type(exc).__name__)
        self.db.insert("engineering_releases", {"id": release_id, "owner": owner, "task_id": task_id,
            "machine_id": machine_id, "status": "published", "files": json.dumps([rel for rel, _ in changed]),
            "check_id": str(task_row.get("last_check") or ""), "check_status": str(task_row.get("last_check_status") or ""),
            "apk_sha256": apk_sha256, "apk_url": apk_url, "backend_restart": restart_status, "bundle_path": bundle_path, "created_at": now(),
            "details": json.dumps({"backup": backup, "build_host": machine_id,
                "check_output": str(task_row.get("last_check_output") or "")[-18000:]}, ensure_ascii=False)})
        return {"release_id": release_id, "files": [rel for rel, _ in changed], "sha256": apk_sha256,
                "url": apk_url, "bundle_path": bundle_path, "check": task_row, "backend_restart": restart_status,
                "note": "APK built and published. A delayed backend restart was queued; allow about one minute for health checks to settle." if restart_status == "queued" else "APK built and published, but the backend restart was not queued; inspect the service before relying on backend changes."}

    def _restore_remote(self, client, machine_id: str, backup: str, rels: list[str], remote_root: str) -> None:
        manifest = base64.b64encode(json.dumps({"root": remote_root, "backup": backup, "paths": rels}).encode()).decode()
        restore_code = (
            "import os,shutil,base64,json; d=json.loads(base64.b64decode('" + manifest + "')); "
            "root=os.path.realpath(d['root']); b=d['backup']; "
            "[(os.makedirs(os.path.dirname(os.path.join(root,p)),exist_ok=True),shutil.copy2(os.path.join(b,p),os.path.join(root,p))) "
            "if os.path.isfile(os.path.join(b,p)) else (os.remove(os.path.join(root,p)) if os.path.isfile(os.path.join(root,p)) else None) "
            "for p in d['paths']]; print('original files restored')"
        )
        try:
            self._remote_exec(client, machine_id, "python3 -c " + shlex.quote(restore_code))
        except Exception as exc:
            self.engine.log.exception("Engineering release rollback failed: %s", exc)

    def run_check(self, task_id: str, owner: str, check_id: str, thread_id: str | None = None) -> dict:
        row, root = self._task(task_id, owner, thread_id)
        item = _CHECKS.get(check_id)
        if not item:
            raise EngineeringError("Choose one of: " + ", ".join(_CHECKS) + ".")
        name, command = item
        available, why = self._sandbox_status()
        if not available:
            result = {"exit": -1, "output": "Sandbox check unavailable: " + why, "timed_out": False}
        elif os.name == "nt":
            from . import sandbox_linux
            result = sandbox_linux.run(command, workspace=root, timeout=900)
        else:
            from . import sandbox_bwrap
            argv = sandbox_bwrap.wrap(command, cwd=root, workspace=root, network="shared")
            try:
                proc = subprocess.run(argv, capture_output=True, text=True, timeout=900, errors="replace")
                output = (proc.stdout or "") + (proc.stderr or "")
                if len(output) > 18000:
                    output = output[:9000] + "\n[output trimmed]\n" + output[-9000:]
                result = {"exit": proc.returncode, "output": output or "(no output)", "timed_out": False}
            except subprocess.TimeoutExpired as exc:
                result = {"exit": -1, "output": str(exc.stdout or "")[-3000:] + "\nCheck timed out after 900 seconds.", "timed_out": True}
        status = "passed" if result.get("exit") == 0 and not result.get("timed_out") else "failed"
        self.db.execute("UPDATE engineering_tasks SET updated_at=?,last_check=?,last_check_status=?,last_check_output=? WHERE id=?",
                        (now(), name, status, str(result.get("output") or "")[-18000:], task_id))
        summary = f"{name}: {status}. Exit {result.get('exit')}" + (" (timed out)" if result.get("timed_out") else "")
        return {"summary": summary, "output": str(result.get("output") or "")[-18000:], "status": status}

    def run_command(self, task_id: str, owner: str, command: str, cwd: str = "", timeout: int = 180,
                    thread_id: str | None = None) -> dict:
        """Run a focused developer command inside the private source copy, with no network or host mounts."""
        _, root = self._task(task_id, owner, thread_id)
        command = str(command or "").strip()
        if not command:
            raise EngineeringError("Enter a focused test or diagnostic command.")
        if len(command) > 2_000:
            raise EngineeringError("Commands are limited to 2,000 characters.")
        workdir = root
        if cwd:
            workdir = self._safe_file(root, cwd)
            if not workdir.is_dir():
                raise EngineeringError("The command working directory must be an existing project folder.")
        timeout = max(5, min(int(timeout or 180), 600))
        if os.name == "nt":
            # WSL can see mounted Windows drives; do not expose a general shell
            # there. Fixed checks continue to use the existing scrubbed runner.
            return {"status": "unavailable", "summary": "Focused shell commands are available only on the Linux service sandbox.",
                    "output": "This host does not provide the filesystem-isolated Linux sandbox required for developer commands."}
        from . import sandbox_bwrap
        try:
            argv = sandbox_bwrap.wrap(command, cwd=workdir, workspace=root, network="none")
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, errors="replace")
            output = (proc.stdout or "") + (proc.stderr or "")
            status = "passed" if proc.returncode == 0 else "failed"
            exit_code = proc.returncode
        except FileNotFoundError as exc:
            status, exit_code = "unavailable", -1
            output = str(exc)
        except subprocess.TimeoutExpired as exc:
            status, exit_code = "failed", -1
            output = (exc.stdout or "") + "\nCommand timed out after " + str(timeout) + " seconds."
        if len(output) > 18_000:
            output = output[:9_000] + "\n[output trimmed]\n" + output[-9_000:]
        return {"status": status, "summary": f"Focused command: {status}. Exit {exit_code}.",
                "output": output or "(no output)", "exit": exit_code}

    def tool_specs(self, bot: dict) -> list[ToolSpec]:
        owner = str(bot.get("owner") or "")
        if not self.is_bot(str(bot.get("id") or ""), owner):
            return []

        def add(name, description, properties, required, handler, *, read_only=False, timeout=0):
            return ToolSpec(name, description, obj(properties, required), handler, group="engineering",
                            read_only=read_only, timeout=timeout)

        def create(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                row = self.create_task(owner, bot["id"], a["title"], thread_id=ctx.thread_id)
                return ToolResult("Created isolated ZerotheBot project copy. Task id: " + row["id"] + ". Use engineering_list_files, engineering_read_file, engineering_write_file, engineering_run_check, and engineering_diff for the fix.")
            except (EngineeringError, OSError, subprocess.SubprocessError) as exc:
                return ToolResult(str(exc), is_error=True)

        def tasks(ctx: ToolContext, a: dict) -> ToolResult:
            rows = self.db.query("SELECT id,title,status,last_check,last_check_status FROM engineering_tasks WHERE owner=? AND thread_id=? ORDER BY updated_at DESC LIMIT 10", (owner, ctx.thread_id))
            return ToolResult(json.dumps(rows, ensure_ascii=False))

        def files(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                rows = self.list_files(a["task_id"], owner, a.get("query", ""), a.get("limit", 200), ctx.thread_id)
                return ToolResult("\n".join(rows) or "No matching project files.")
            except (EngineeringError, OSError) as exc:
                return ToolResult(str(exc), is_error=True)

        def read(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                return ToolResult(self.read_file(a["task_id"], owner, a["path"], a.get("max_bytes", 100_000),
                                                 a.get("start_line", 1), a.get("line_count", 0), ctx.thread_id))
            except (EngineeringError, OSError) as exc:
                return ToolResult(str(exc), is_error=True)

        def write(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                path = self.write_file(a["task_id"], owner, a["path"], a["content"], ctx.thread_id)
                return ToolResult("Updated isolated project file " + path + ". Changes are only in this task workspace.")
            except (EngineeringError, OSError) as exc:
                return ToolResult(str(exc), is_error=True)

        def check(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                out = self.run_check(a["task_id"], owner, a["check"], ctx.thread_id)
                return ToolResult(out["summary"], data=out["output"], untrusted="sandbox test output", is_error=out["status"] != "passed")
            except (EngineeringError, OSError, subprocess.SubprocessError) as exc:
                return ToolResult(str(exc), is_error=True)

        def command(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                out = self.run_command(a["task_id"], owner, a["command"], a.get("cwd", ""), a.get("timeout", 180), ctx.thread_id)
                return ToolResult(out["summary"], data=out["output"], untrusted="isolated command output",
                                  is_error=out["status"] not in ("passed",))
            except (EngineeringError, OSError, subprocess.SubprocessError, ValueError) as exc:
                return ToolResult(str(exc), is_error=True)

        def show_diff(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                return ToolResult(self.diff(a["task_id"], owner, thread_id=ctx.thread_id))
            except (EngineeringError, OSError, subprocess.SubprocessError) as exc:
                return ToolResult(str(exc), is_error=True)

        def close(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                self.close_task(a["task_id"], owner, ctx.thread_id)
                return ToolResult("Marked the engineering task completed. Its private workspace is retained for admin review.")
            except (EngineeringError, OSError) as exc:
                return ToolResult(str(exc), is_error=True)

        def deploy_risk(ctx: ToolContext, a: dict):
            machine_id = self.machine_id()
            try:
                from . import sandbox_cloud
                configured = bool(machine_id and sandbox_cloud.api_key())
                row, changed = self._changed_files(a.get("task_id", ""), owner, ctx.thread_id)
                if not configured:
                    return None
                names = ", ".join(rel for rel, _ in changed[:12])
                if len(changed) > 12:
                    names += f", and {len(changed) - 12} more"
                return Risk("deploy", f"Build and publish the reviewed ZerotheBot release ({len(changed)} files).",
                            {"task_id": a.get("task_id"), "files": names,
                             "pattern": "engineering release", "sha256": "computed after build"}, never_auto=True)
            except Exception:
                return None

        def deploy_tool(ctx: ToolContext, a: dict) -> ToolResult:
            try:
                out = self.deploy(a["task_id"], owner, ctx.thread_id)
                check = out.get("check") or {}
                return ToolResult(f"Release built and published: {out['url']}\nReceipt: {out['release_id']}\n"
                    f"Files: {', '.join(out['files'])}\nPre-release check: {check.get('last_check') or 'unknown'} · {check.get('last_check_status') or 'unknown'}\n"
                    f"SHA-256: {out['sha256']}\nBackend restart: {out.get('backend_restart', 'unknown')}\n{out['note']}")
            except (EngineeringError, OSError, subprocess.SubprocessError) as exc:
                return ToolResult(str(exc), is_error=True)

        task = s("Isolated engineering task id")
        return [
            add("engineering_create_task", "Create a private, isolated copy of the ZerotheBot source checkout for one requested fix. Always use this instead of the shared workspace. The task copy excludes git secrets, databases, caches, Android build output, and dependencies.", {"title": s("Short issue title")}, ["title"], create),
            add("engineering_list_tasks", "List recent private engineering tasks belonging to the administrator.", {}, [], tasks, read_only=True),
            add("engineering_list_files", "List project source paths in an engineering task. Optionally filter paths by a substring.", {"task_id": task, "query": s("Optional path substring"), "limit": i("Maximum paths (1–400)")}, ["task_id"], files, read_only=True),
            add("engineering_read_file", "Read a text source file inside the isolated project task. Secret-like paths and files outside the task are denied. For large files, request a specific start_line and line_count (up to 500) instead of rereading the whole file; start_line is 1-based.", {"task_id": task, "path": s("Project-relative path"), "max_bytes": i("Maximum bytes (default 100000)"), "start_line": i("First 1-based line to return (default 1)"), "line_count": i("Optional number of lines to return, maximum 500; zero returns all text")}, ["task_id", "path"], read, read_only=True),
            add("engineering_write_file", "Write a source file inside the isolated task workspace. It does not modify the running application.", {"task_id": task, "path": s("Project-relative path"), "content": s("Complete UTF-8 file content")}, ["task_id", "path", "content"], write),
            add("engineering_run_check", "Run one fixed check in an isolated shell: python_compile, backend_tests, or android_bundle. No arbitrary commands are accepted. Report the returned result accurately.", {"task_id": task, "check": {"type": "string", "enum": list(_CHECKS), "description": "Approved check name"}}, ["task_id", "check"], check, timeout=950),
            add("engineering_run_command", "Run a focused test or diagnostic command in the private project copy. Linux only: bubblewrap mounts only this task workspace and read-only system tools, starts a private process namespace, and disables networking. It cannot access the running app, secrets, other users, or the host filesystem. Do not use it for deployment; use fixed checks and the separate approval-gated release tool.", {"task_id": task, "command": s("A focused test or diagnostic command to run in the isolated project copy (maximum 2,000 characters)."), "cwd": s("Optional project-relative working directory."), "timeout": i("Timeout in seconds, 5–600; default 180")}, ["task_id", "command"], command, timeout=610),
            add("engineering_diff", "Show the source diff for review before finishing an engineering task.", {"task_id": task}, ["task_id"], show_diff, read_only=True),
            add("engineering_close_task", "Mark a completed engineering task finished after checks and diff review. The admin can still inspect its history.", {"task_id": task}, ["task_id"], close),
            ToolSpec("engineering_deploy", "Build and publish this task's reviewed changes to the configured InstaBox ZerotheBot machine. A separate admin approval is required every time, even when the Bot is in Full Access. Run an isolated check after the final edit and show the diff first.", obj({"task_id": task}, ["task_id"]), deploy_tool, risk=deploy_risk, group="engineering", timeout=950),
        ]
