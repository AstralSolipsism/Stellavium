import hashlib
import json
from pathlib import Path

import pytest

from tools.launch import __main__ as launch


def test_rejects_raw_escape(tmp_path, monkeypatch):
    cooked = tmp_path / "cooked"
    cooked.mkdir()
    (cooked / "alias").symlink_to(tmp_path, target_is_directory=True)
    data = launch.manifest("Stellavium", cooked)
    monkeypatch.setattr(launch, "ROOT", tmp_path)
    (tmp_path / "project").mkdir()
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / data["entry"]).touch()
    for name in ("../raw/body.glb", "alias/body.glb", "C:/body.glb", "https://example.invalid"):
        data["assets"][0]["path"] = name
        (tmp_path / "project/manifest.json").write_text(json.dumps(data))
        with pytest.raises(ValueError) as error:
            launch.manifest(data["project"], cooked)
        assert name in str(error.value)


def test_rejects_corrupt_asset(tmp_path):
    path = tmp_path / "coat.glb"
    path.write_bytes(b"good")
    record = dict(id="coat", path=path.name, bytes=4, sha256=launch.sha256(path))

    def session():
        return dict(cooked_root=str(tmp_path / "cache"), assets=[record])

    first = session()
    launch.pull(first, str(tmp_path))
    path.write_bytes(b"oops")
    record["sha256"] = hashlib.sha256(b"next").hexdigest()
    with pytest.raises(ValueError) as error:
        launch.pull(session(), str(tmp_path))
    assert record["id"] in str(error.value)
    assert (Path(first["cooked_root"]) / path.name).read_bytes() == b"good"
    path.write_bytes(b"next")
    launch.pull(session(), str(tmp_path))
    path.unlink()
    launch.pull(session(), str(tmp_path))


def test_rejects_wrong_build(tmp_path):
    build = launch.identity()
    folder = tmp_path / launch.key(build)
    folder.mkdir()
    build["arch"] += "-other"
    (folder / "build.json").write_text(json.dumps(dict(build=build)))
    with pytest.raises(ValueError) as error:
        launch.prebuilt(str(tmp_path), tmp_path)
    assert build["arch"] in str(error.value)
    assert not (tmp_path / launch.PROGRAM).exists()


@pytest.mark.parametrize(("option", "missing"), [
    ([], "COOKED"), (["--assets", "pull"], "SOURCE"), (["--build", "prebuilt"], "BUILDS")
])
def test_missing_source_aborts_before_cache(monkeypatch, tmp_path, option, missing):
    monkeypatch.setattr("sys.argv", ["launch", *option])
    monkeypatch.setenv("STELLAVIUM_PROJECT", "test")
    monkeypatch.setenv("STELLAVIUM_COOKED", str(tmp_path))
    monkeypatch.delenv("STELLAVIUM_" + missing, raising=False)
    with pytest.raises(ValueError) as error:
        launch.main()
    assert "STELLAVIUM_" + missing in str(error.value)
