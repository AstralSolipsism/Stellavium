import json
from pathlib import Path
import shutil

from tools.hub.bridge import Bridge
from tools.launch.core import projects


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
