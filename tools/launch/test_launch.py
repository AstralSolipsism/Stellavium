import hashlib
import json
import shutil
from pathlib import Path

import pytest

from tools.launch import __main__ as launch


SAMPLE = Path(__file__).resolve().parents[2] / "samples/sandbox"


def test_project_selection_isolated(tmp_path, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr("sys.argv", ["launch", *map(str, args)])
        return launch.main()

    second = tmp_path / "other game"
    shutil.copytree(SAMPLE, second, ignore=shutil.ignore_patterns("target", ".jackdaw"))
    path = second / "project/manifest.json"
    data = json.loads(path.read_text())
    data["project"] = "Other"
    path.write_text(json.dumps(data))
    monkeypatch.setenv("STELLAVIUM_REGISTRY", str(tmp_path / "local.json"))
    monkeypatch.delenv("STELLAVIUM_PROJECT", raising=False)
    monkeypatch.setenv("STELLAVIUM_COOKED", str(tmp_path))
    run("register", "a", SAMPLE)
    monkeypatch.delenv("STELLAVIUM_COOKED")
    run("register", "b", second)
    with pytest.raises(ValueError):
        run()
    run("use", "a")
    with pytest.raises(ValueError) as error:
        run("--project", second)
    assert "COOKED" in str(error.value)
    with pytest.raises(ValueError):
        run("use", "unknown")
    run("list")
    assert "* a Sandbox" in capsys.readouterr().out
    run("use", "b")
    with pytest.raises(ValueError) as error:
        run()
    assert "COOKED" in str(error.value)
    path.write_text(json.dumps(dict(data, project="Moved")))
    with pytest.raises(ValueError) as error:
        run("use", "b")
    assert "Other" in str(error.value)


def test_rejects_raw_escape(tmp_path):
    cooked = tmp_path / "cooked"
    cooked.mkdir()
    (cooked / "alias").symlink_to(tmp_path, target_is_directory=True)
    data = launch.project_data(SAMPLE)
    for name in ("../raw/body.glb", "alias/body.glb", "C:/body.glb", "https://example.invalid"):
        data["assets"][0]["path"] = name
        with pytest.raises(ValueError) as error:
            launch.manifest(data, cooked)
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
    build = launch.identity(SAMPLE)
    folder = tmp_path / launch.key(build)
    folder.mkdir()
    build["arch"] += "-other"
    (folder / "build.json").write_text(json.dumps(dict(build=build)))
    with pytest.raises(ValueError) as error:
        launch.prebuilt(SAMPLE, str(tmp_path), tmp_path)
    assert build["arch"] in str(error.value)
    assert not (tmp_path / launch.program(SAMPLE)).exists()


@pytest.mark.parametrize(("option", "missing"), [
    ([], "COOKED"), (["--assets", "pull"], "SOURCE"), (["--build", "prebuilt"], "BUILDS")
])
def test_missing_source_aborts_before_cache(monkeypatch, tmp_path, option, missing):
    monkeypatch.setattr("sys.argv", ["launch", "--project", str(SAMPLE), *option])
    monkeypatch.setenv("STELLAVIUM_PROJECT", "Sandbox")
    monkeypatch.setenv("STELLAVIUM_COOKED", str(tmp_path))
    monkeypatch.delenv("STELLAVIUM_" + missing, raising=False)
    with pytest.raises(ValueError) as error:
        launch.main()
    assert "STELLAVIUM_" + missing in str(error.value)
