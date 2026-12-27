import hashlib
import json
import shutil
from pathlib import Path

import pytest

from tools.launch import __main__ as launch
from tools.launch.core import assets, projects, runtime


SAMPLE = Path(__file__).resolve().parents[2] / "samples/sandbox"
IGNORE = shutil.ignore_patterns("target", ".jackdaw")


def test_project_selection_isolated(tmp_path, monkeypatch, capsys):
    def run(*args):
        monkeypatch.setattr("sys.argv", ["launch", *map(str, args)])
        return launch.main()

    second = tmp_path / "other game"
    shutil.copytree(SAMPLE, second, ignore=IGNORE)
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
    monkeypatch.setenv("STELLAVIUM_PROJECT", "Moved")
    with pytest.raises(ValueError, match="Other"):
        run()
    with pytest.raises(ValueError, match="Other"):
        run("use", "b")
    with pytest.raises(ValueError, match="COOKED"):
        run("--project", second)


def test_rejects_raw_escape(tmp_path):
    cooked = tmp_path / "cooked"
    cooked.mkdir()
    (cooked / "alias").symlink_to(tmp_path, target_is_directory=True)
    data = assets.project_data(SAMPLE)
    for name in ("../raw/body.glb", "alias/body.glb", "C:/body.glb", "https://example.invalid"):
        data["assets"][0]["path"] = name
        with pytest.raises(ValueError) as error:
            assets.manifest(data, cooked)
        assert name in str(error.value)


def test_rejects_corrupt_asset(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    path = source / "coat.glb"
    path.write_bytes(b"good")
    record = dict(id="coat", path=path.name, bytes=4, sha256=assets.sha256(path))

    def session():
        return dict(cooked_root=str(tmp_path / "cache"), assets=[record])

    first = session()
    assets.pull(first, str(source))
    path.write_bytes(b"oops")
    record["sha256"] = hashlib.sha256(b"next").hexdigest()
    with pytest.raises(ValueError) as error:
        assets.pull(session(), str(source))
    assert record["id"] in str(error.value)
    assert (Path(first["cooked_root"]) / path.name).read_bytes() == b"good"
    path.write_bytes(b"next")
    assets.pull(session(), str(source))
    path.unlink()
    assets.pull(session(), str(source))


def test_pull_cache_is_separate_from_source(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    alias = tmp_path / "mount"
    alias.symlink_to(source, target_is_directory=True)
    cache = alias / "cache"
    item = dict(mode="pull", SOURCE=str(source), COOKED=str(cache))
    for path in (cache, alias, tmp_path):
        with pytest.raises(ValueError, match="缓存"):
            projects.binding(SAMPLE, dict(item, COOKED=str(path)))
    for dropped in (None, [str(source / "coat.glb")]):
        with pytest.raises(ValueError, match="缓存"):
            assets.scan(dict(item, project="Sandbox", root=str(SAMPLE)), dropped)
    monkeypatch.setattr("sys.argv", ["launch", "--project", str(SAMPLE), "--assets", "pull"])
    monkeypatch.setenv("STELLAVIUM_SOURCE", str(source))
    monkeypatch.setenv("STELLAVIUM_COOKED", str(cache))
    with pytest.raises(ValueError, match="缓存"):
        launch.main()
    assert not cache.exists()


def test_rejects_wrong_build(tmp_path):
    build = runtime.identity(SAMPLE)
    folder = tmp_path / runtime.key(build)
    folder.mkdir()
    build["arch"] += "-other"
    (folder / "build.json").write_text(json.dumps(dict(build=build)))
    with pytest.raises(ValueError) as error:
        runtime.prebuilt(SAMPLE, str(tmp_path), tmp_path)
    assert build["arch"] in str(error.value)
    assert not (tmp_path / runtime.program(SAMPLE)).exists()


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


def test_prebuilt_rejects_invalid_sources_before_io(tmp_path, monkeypatch):
    monkeypatch.setattr(assets, "urlopen", lambda url, **kw: pytest.fail(f"Unexpected request: {url}"))
    monkeypatch.setattr("sys.argv", ["launch", "--project", str(SAMPLE), "--build", "prebuilt"])
    monkeypatch.setenv("STELLAVIUM_COOKED", str(tmp_path))
    for url in ("https://example.invalid/raw/builds", "http://example.invalid/builds"):
        monkeypatch.setenv("STELLAVIUM_BUILDS", url)
        with pytest.raises(ValueError) as error:
            launch.main()
        assert "HTTPS" in str(error.value)
        assert runtime.probe_prebuilt(SAMPLE, url)["status"] == "invalid"
        assert runtime.probe_prebuilt(SAMPLE, url, offline=True)["status"] == "invalid"


def test_probe_does_not_install(tmp_path):
    expected = runtime.identity(SAMPLE)
    directory = tmp_path / runtime.key(expected)
    directory.mkdir()
    record = directory / "build.json"
    record.write_text(json.dumps(dict(build=expected, sha256="f" * 64)))
    assert runtime.probe_prebuilt(SAMPLE, str(tmp_path))["status"] == "match"
    assert list(directory.iterdir()) == [record]
    record.write_text(json.dumps(dict(build=expected, sha256="x" * 64)))
    assert runtime.probe_prebuilt(SAMPLE, str(tmp_path))["status"] == "invalid"


def test_scan_preserves_manifest_on_conflict(tmp_path):
    root, folder = tmp_path / "repo", tmp_path / "source"
    shutil.copytree(SAMPLE, root, ignore=IGNORE)
    path = root / "project/manifest.json"
    item = dict(root=str(root), project="Sandbox", mode="pull", SOURCE=str(folder),
                COOKED=str(tmp_path / "cache"))
    (folder / "raw").mkdir(parents=True)
    (folder / "alias").symlink_to(folder / "raw")
    (folder / "raw/bad.glb").write_bytes(b"hidden")
    asset = folder / "new.glb"
    asset.write_bytes(b"new")
    scan = assets.scan(item)
    assert scan["blocked"] == ["alias", "raw"]
    assert len(scan["added"]) == 1
    original = path.read_bytes()
    asset.write_bytes(b"alt")
    with pytest.raises(ValueError, match="重新扫描"):
        assets.write_manifest(item, scan["token"], {})
    assert path.read_bytes() == original
    token = assets.scan(item)["token"]
    path.write_bytes(original + b" ")
    with pytest.raises(ValueError, match="重新扫描"):
        assets.write_manifest(item, token, {})
    assert path.read_bytes() == original + b" "
    (folder / "other.glb").write_bytes(b"other")
    token = assets.scan(item)["token"]
    with pytest.raises(ValueError) as error:
        assets.write_manifest(item, token, {"new.glb": "Kite.glb", "other.glb": "Kite.glb"})
    assert "只能用于一次改名" in str(error.value)
    assert path.read_bytes() == original + b" "
    assert assets.write_manifest(item, token, {"new.glb": "Kite.glb", "other.glb": "Blade.glb"})
    data = json.loads(path.read_text())
    assert len(data["assets"]) == 7
    assert [row["id"] for row in data["assets"][-2:]] == ["Kite", "Blade"]
    assert not assets.write_manifest(item, assets.scan(item)["token"], {})


def test_drop_from_linked_mount_respects_cooked_scope(tmp_path):
    folder, link = tmp_path / "cooked", tmp_path / "link"
    folder.mkdir()
    link.symlink_to(folder, target_is_directory=True)
    item = projects.binding(SAMPLE, {"COOKED": str(link)})
    (folder / "new.glb").write_bytes(b"new")
    (folder / "escape.glb").symlink_to(SAMPLE / "Cargo.lock")
    (folder / "raw").symlink_to(folder, target_is_directory=True)
    dropped = [str(link / name) for name in ("new.glb", "escape.glb", "raw/new.glb", "../cooked/new.glb")]
    diff = assets.scan(item, dropped)
    assert [row["path"] for row in diff["added"]] == ["new.glb"]
    assert diff["blocked"] == ["escape.glb", str(link / "raw/new.glb"), str(link / "../cooked/new.glb")]


def test_branch_push_preserves_worktree(tmp_path):
    from tools.launch.core.git import git, publish, status, sync, Conflict

    root, remote, peer = tmp_path / "game", tmp_path / "origin", tmp_path / "peer"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    git(tmp_path, "clone", str(remote), str(root))
    item = dict(root=str(root), project="Game")
    scene = "assets/Main.bsn"
    (root / "assets").mkdir()
    (root / scene).write_text("base")
    for key, value in (("user.name", "Tester"), ("user.email", "test@example.invalid")):
        git(root, "config", key, value)
    info = dict(status(root), target="main")
    first = publish(item, info, [scene], "initial")["commit"]
    git(tmp_path, "clone", str(remote), str(peer))
    (peer / scene).write_text("remote")
    git(peer, "-c", "user.name=Peer", "-c", "user.email=peer@example.invalid",
        "commit", "-am", "update")
    git(peer, "push")
    assert status(root, True)["n"] == 1
    sync(root)
    assert (root / scene).read_text() == "remote"
    git(peer, "push", "origin", f"{first}:refs/heads/hub/Game-changes")
    (root / scene).write_text("local")
    (root / "other").write_text("staged")
    git(root, "add", "other")
    (peer / scene).write_text("race")
    git(peer, "-c", "user.name=Peer", "-c", "user.email=peer@example.invalid",
        "commit", "-am", "race")
    git(peer, "push")
    with pytest.raises(Conflict):
        sync(root)
    before = status(root)
    index = (root / ".git/index").read_bytes()
    result = publish(item, before, [scene], "protect", separate=True)
    assert result["branch"] == "hub/Game-changes-2"
    assert git(remote, "show", result["branch"] + ":" + scene) == "local"
    assert git(remote, "rev-parse", "hub/Game-changes") == first
    assert "other" not in git(remote, "ls-tree", result["branch"])
    assert before == status(root)
    assert (root / ".git/index").read_bytes() == index
    assert (root / scene).read_text() == "local"


def test_template_lock_matches_game(tmp_path):
    import subprocess
    import sys

    template, root = tmp_path / "kit", tmp_path / "独立 game"
    subprocess.run([sys.executable, "-m", "tools.ci.bundle", str(template), "--template-only"],
                   check=True)
    path = tmp_path / "registry.json"
    projects.add(path, template, "new", str(root), "游戏", "", {})
    assert runtime.identity(root)["binary"] == "game"
    subprocess.run(["cargo", "tree", "--locked", "--offline", "--depth", "0"], cwd=root, check=True)
    shutil.copy(SAMPLE / "Cargo.lock", template / "game/Cargo.lock")
    with pytest.raises(ValueError, match="Cargo.lock"):
        projects.add(path, template, "new", str(tmp_path / "other"), "Other", "", {})
    assert projects.selected(path)["root"] == str(root)


def test_retry_after_disconnect_keeps_local_commit(tmp_path):
    from tools.launch.core.git import git, publish, status, sync, Offline

    root, remote = tmp_path / "game", tmp_path / "origin"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    git(tmp_path, "init", "-b", "main", str(root))
    git(root, "config", "user.name", "Tester")
    git(root, "config", "user.email", "test@example.invalid")
    item = dict(root=str(root), project="Game")
    file = root / "Cargo.toml"
    file.write_text("initial")
    info = dict(status(root), git=str(remote), target="main")
    publish(item, info, [file.name], "initial")
    file.write_text("second")
    other = root / "private"
    other.write_text("not selected")
    git(root, "add", other.name)
    remote.rename(tmp_path / "disconnected")
    with pytest.raises(Offline):
        sync(root)
    with pytest.raises(ValueError):
        publish(item, status(root), [file.name], "second")
    tip = git(root, "rev-parse", "HEAD")
    assert git(root, "show", "HEAD:Cargo.toml") == "second"
    assert git(root, "diff", "--cached", "--name-only") == "private"
    (tmp_path / "disconnected").rename(remote)
    info = status(root)
    publish(item, info, [], "retry")
    publish(item, info, [], "acknowledge")
    assert git(remote, "rev-parse", "main") == tip
    assert git(remote, "ls-tree", "--name-only", "main") == file.name


def test_prebuilt_offline_rechecks_program(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    build = runtime.identity(SAMPLE)
    source = tmp_path / "feed"
    folder = source / runtime.key(build)
    folder.mkdir(parents=True)
    program = folder / runtime.program(SAMPLE)
    program.write_bytes(b"program")
    digest = assets.sha256(program)
    (folder / "build.json").write_text(json.dumps(dict(build=build, sha256=digest)))
    for mode in ("online", "offline"):
        dest = tmp_path / mode
        dest.mkdir()
        feed = "~/feed" if mode == "online" else str(source)
        assert runtime.prebuilt(SAMPLE, feed, dest, mode == "offline").read_bytes() == b"program"
        if mode == "online":
            source.rename(tmp_path / "disconnected")
    (runtime.home() / "programs" / digest / program.name).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="离线缓存"):
        runtime.prebuilt(SAMPLE, str(source), tmp_path, offline=True)
