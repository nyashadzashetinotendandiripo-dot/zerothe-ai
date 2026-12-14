"""Skill-pack installation: a staged plugin pack becomes real active skills."""
from __future__ import annotations

import json

from core import paths
from core.skillpacks import install, install_all, is_staged
from core.skills import Skills


class _Engine:
    def __init__(self):
        self.skills = Skills()


def _stage(home, plugin: str, skill_dir: str, name: str, description: str) -> None:
    pack = paths.data_dir() / "plugin-packs" / plugin / "skills" / skill_dir
    pack.mkdir(parents=True)
    (pack / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n# Steps\n\n1. Do the thing.\n",
        encoding="utf-8")
    (pack / "run.py").write_text("print('helper')\n", encoding="utf-8")


def test_install_registers_skill_and_copies_files(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEROTHEBOT_HOME", str(tmp_path))
    _stage(tmp_path, "demo", "demo-pack", "demo-pack", "Demo instructions for a vendor action.")
    engine = _Engine()

    assert is_staged("demo")
    assert install(engine, "demo")["ok"] is True

    skill = engine.skills.get("demo-pack")
    assert skill is not None
    assert skill["status"] == "active"
    assert skill["source"] == "plugin:demo"
    assert "Do the thing" in skill["body"]

    copied = paths.skills_dir() / "_plugin_files" / "demo" / "demo-pack" / "run.py"
    assert copied.is_file()

    # Idempotent: running again does not duplicate or fail.
    again = install(engine, "demo")
    assert again["ok"] and len(again["installed"]) == 1
    from_demo = [s for s in engine.skills.list(status="active") if s.get("source") == "plugin:demo"]
    assert len(from_demo) == 1


def test_install_reports_missing_pack(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEROTHEBOT_HOME", str(tmp_path))
    res = install(_Engine(), "nope")
    assert res["ok"] is False
    assert "no skill pack" in res["error"]


def test_install_all_counts_plugins_and_skills(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEROTHEBOT_HOME", str(tmp_path))
    _stage(tmp_path, "one", "a", "skill-a", "First.")
    _stage(tmp_path, "one", "b", "skill-b", "Second.")
    _stage(tmp_path, "two", "c", "skill-c", "Third.")
    out = install_all(_Engine())
    assert out["plugins"] == 2
    assert out["skills"] == 3
    assert out["failed"] == []


def test_pack_metadata_in_catalogue_is_consistent():
    cat = json.loads((paths.resource_root() / "rn-app" / "src" / "connectorCatalog.json")
                     .read_text(encoding="utf-8"))
    rows = [p for p in cat.get("plugins") or [] if p.get("skillCount")]
    assert rows, "expected plugins with skill packs"
    for p in rows:
        assert p["skillCount"] == len(p.get("skills") or [])
        assert all(s.get("name") for s in p["skills"])
