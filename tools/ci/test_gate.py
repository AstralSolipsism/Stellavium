import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from tools.ci.build import compile_program, identity
from tools.ci.gate import findings, release_graph


def test_incomplete_scan_fails(tmp_path):
    artifact = b'{"reason":"compiler-artifact"}\n'
    finished = b'{"reason":"build-finished","success":true}'
    tool = subprocess.CompletedProcess([], 0, b'{}')
    for partial in (artifact, finished):
        with pytest.raises(ValueError):
            findings(tmp_path, subprocess.CompletedProcess([], 0, partial), tool)
    build = subprocess.CompletedProcess([], 0, artifact + finished)
    for tool.returncode, tool.stdout in ((2, b'{}'), (0, b'{"crates":')):
        with pytest.raises(ValueError):
            findings(tmp_path, build, tool)
    tool.returncode = 1
    tool.stdout = b'{"crates":[{"manifest_path":"Cargo.toml","unused":["no_use"]}]}'
    assert findings(tmp_path, build, tool) == {("cargo-machete", "Cargo.toml", "no_use")}


def test_project_release_graph(tmp_path):
    sdk = Path(__file__).resolve().parents[2]
    sample = sdk / "samples/sandbox"
    release_graph(sample)
    with pytest.raises(ValueError):
        release_graph(sdk)
    shutil.copytree(sample / "src", tmp_path / "src")
    shutil.copy(sample / "Cargo.lock", tmp_path)
    cargo = (sample / "Cargo.toml").read_text().replace("../..", sdk.as_posix())
    (tmp_path / "Cargo.toml").write_text(cargo.replace("stellavium/desktop", "stellavium/dev"))
    with pytest.raises(ValueError) as error:
        release_graph(tmp_path)
    assert "jackdaw" in str(error.value)


def test_identity_tracks_game_and_local_sdk(tmp_path):
    sdk = Path(__file__).resolve().parents[2]
    game = tmp_path / "samples/sandbox"
    shutil.copy(sdk / "Cargo.toml", tmp_path)
    for directory in ("src", "crates", "samples/sandbox"):
        shutil.copytree(sdk / directory, tmp_path / directory,
                        ignore=shutil.ignore_patterns("target", ".jackdaw"))
    build = identity(sdk / "samples/sandbox")
    (game / "assets/Sandbox.bsn").write_text("#Changed")
    assert identity(game) == build
    for path in (game / "src/main.rs", game / "Cargo.toml", game / "Cargo.lock",
                 tmp_path / "src/lib.rs", tmp_path / "crates/core/src/lib.rs"):
        original = path.read_text()
        path.write_text(original + " ")
        assert identity(game) != build
        path.write_text(original)


def test_build_keeps_session_binary(tmp_path, monkeypatch):
    monkeypatch.setenv("CARGO_TARGET_DIR", str(tmp_path / "shared"))
    game, other = tmp_path / "one", tmp_path / "two"
    (game / "src").mkdir(parents=True)
    (game / "Cargo.toml").write_text("""[package]
name="game"
version="0.1.0"
edition="2024"
[features]
dev=[]
import=[]
""")
    (game / "src/main.rs").write_text('fn main() { println!("{}", cfg!(feature = "dev")); }')
    subprocess.run(["cargo", "generate-lockfile", "--offline"], cwd=game, check=True)
    shutil.copytree(game, other)
    (other / "src/main.rs").write_text('fn main() { println!("other"); }')
    with patch.object(subprocess, "check_output", wraps=subprocess.check_output) as cargo:
        dev = compile_program(game, "dev", tmp_path / "a")
    assert isinstance(cargo.call_args.kwargs["env"]["CARGO_BUILD_BUILD_DIR"], str)
    headless = compile_program(game, "import", tmp_path / "b")
    second = compile_program(other, "dev", tmp_path / "c")
    assert subprocess.check_output([headless]).strip() == b"false"
    assert subprocess.check_output([dev]).strip() == b"true"
    assert subprocess.check_output([second]).strip() == b"other"
