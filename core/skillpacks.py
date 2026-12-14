"""Install OpenAI plugin skill packs as local ZerotheBot skills.

A plugin folder in ``openai/plugins`` may ship ``skills/<name>/SKILL.md`` plus
helper scripts and assets.  Those packs need no account and no network: once
installed they are ordinary skills the agent can read and follow.

The pack trees are staged server-side in ``data/plugin-packs/<plugin>/skills``;
installing registers each ``SKILL.md`` in the skills store and copies the
supporting files next to it so relative references keep working.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from . import paths
from .skills import parse, slug


def packs_root() -> Path:
    return paths.data_dir() / "plugin-packs"


def pack_dir(plugin_id: str) -> Path:
    return packs_root() / str(plugin_id) / "skills"


def is_staged(plugin_id: str) -> bool:
    return pack_dir(plugin_id).is_dir()


def files_dir(plugin_id: str) -> Path:
    return paths.skills_dir() / "_plugin_files" / slug(plugin_id)


def installed(engine, plugin_id: str) -> list[dict]:
    source = f"plugin:{plugin_id}"
    return [{"name": s["name"], "description": s.get("description", "")}
            for s in engine.skills.list(status="active")
            if str(s.get("source") or "") == source]


def install(engine, plugin_id: str) -> dict:
    """Register every SKILL.md in a staged pack. Idempotent."""
    root = pack_dir(plugin_id)
    if not root.is_dir():
        return {"ok": False, "plugin": plugin_id,
                "error": "This plugin has no skill pack, or it is not staged on the server."}

    added: list[dict] = []
    for sdir in sorted(p for p in root.iterdir() if p.is_dir()):
        manifest = sdir / "SKILL.md"
        if not manifest.is_file():
            continue
        raw = manifest.read_text(encoding="utf-8", errors="replace")
        meta, body = parse(raw)
        name = str(meta.get("name") or sdir.name).strip()
        description = " ".join(str(meta.get("description") or "").split())[:400]
        skill = engine.skills.save(
            name,
            description=description,
            body=body,
            status="active",
            source=f"plugin:{plugin_id}",
        )
        # Keep scripts/assets so the instructions can reference them locally.
        dest = files_dir(plugin_id) / sdir.name
        try:
            shutil.copytree(sdir, dest, dirs_exist_ok=True)
        except OSError:
            pass
        added.append({"name": skill["name"], "description": description, "files": str(dest)})

    if not added:
        return {"ok": False, "plugin": plugin_id, "error": "The pack contains no SKILL.md files."}
    return {"ok": True, "plugin": plugin_id, "installed": added}


def install_all(engine, plugin_ids: list[str] | None = None) -> dict:
    ids = plugin_ids if plugin_ids is not None else sorted(
        p.name for p in packs_root().iterdir() if p.is_dir()
    ) if packs_root().is_dir() else []
    results, failed = [], []
    for pid in ids:
        res = install(engine, pid)
        (results if res.get("ok") else failed).append(res)
    return {
        "plugins": len(results),
        "skills": sum(len(r.get("installed") or []) for r in results),
        "failed": failed,
    }
