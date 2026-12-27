import json
import os
from pathlib import Path
import shutil

from tools.hub.bridge import Bridge
from tools.launch.core import projects
from tools.launch.core.git import git


def test_editor_exit_is_the_operation_result(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = tmp_path / "game"
    shutil.copytree(Path(__file__).resolve().parents[2] / "samples/sandbox", root,
                    ignore=shutil.ignore_patterns("target", ".jackdaw"))
    git(root, "init", "-b", "main")
    editor = tmp_path / ("editor.cmd" if os.name == "nt" else "editor")
    editor.write_text("exit /b 1" if os.name == "nt" else "#!/bin/sh\nexit 1\n")
    editor.chmod(0o700)
    projects.settings(str(editor))
    events = []
    bridge = Bridge(tmp_path, events.append)
    bridge.add("local", str(root), "test", "", {"COOKED": str(tmp_path)})
    result = bridge.run("test", str(root), "editor", {})
    assert result["state"] == "failed" and "退出码 1" in result["message"]
    assert events[-1]["pid"] and events[-1]["operation_id"] == result["operation_id"]
    assert events[-1]["state"] == "running" and not any(e.get("terminal") for e in events)


def test_desktop_ignores_cli_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("STELLAVIUM_REGISTRY", str(tmp_path / "other.json"))
    monkeypatch.setenv("STELLAVIUM_COOKED", str(tmp_path / "other"))
    monkeypatch.setenv("STELLAVIUM_PROJECT", "other")
    root = tmp_path / "game"
    shutil.copytree(Path(__file__).resolve().parents[2] / "samples/sandbox", root,
                    ignore=shutil.ignore_patterns("target"))
    source = tmp_path / "cooked"
    source.mkdir()
    (source / "scene.glb").write_bytes(b"asset")
    bridge = Bridge(tmp_path)
    bridge.add("local", str(root), "local", "", {"COOKED": str(source)})
    assert projects.selected(tmp_path / "Stellavium/projects.json")["root"] == str(root)
    scan = bridge.run("local", str(root), "scan", {})["result"]
    result = bridge.run("local", str(root), "write", dict(token=scan["token"], renames={}))
    assert result["result"] is True
    data = json.loads((root / "project/manifest.json").read_text())
    assert data["assets"][-1]["path"] == "scene.glb"
    assert not (tmp_path / "other.json").exists()


def test_late_event_keeps_its_target(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    sample = Path(__file__).resolve().parents[2] / "samples/sandbox"
    other = tmp_path / "other"
    shutil.copytree(sample, other, ignore=shutil.ignore_patterns("target"))
    events = []

    def switch(event):
        events.append(event)
        if len(events) == 1:
            events.append(bridge.run("b", str(other), "use", {}))

    bridge = Bridge(tmp_path, switch)
    bridge.add("local", str(other), "b", "", {})
    bridge.add("local", str(sample), "a", "", {})
    late = bridge.run("a", str(sample), "scan", {})
    assert bridge.snapshot()["cur"] == "b"
    assert late["state"] == "failed" and late["target"] == str(sample)
    assert late["operation_id"] == events[0]["operation_id"] != events[1]["operation_id"]
    assert events[1]["target"] == str(other) and events[1]["state"] == "succeeded"
