"""Run python3 -m tools.launch with STELLAVIUM_PROJECT and STELLAVIUM_COOKED.

Mount reads an existing folder. Pull uses the folder as a cache of STELLAVIUM_SOURCE.
STELLAVIUM_BUILDS selects a trusted development build feed. Sources are directories
or HTTPS base URLs. All authentication and mounting happen outside this process.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import tempfile

from urllib.parse import quote
from urllib.request import urlopen

from tools.ci.build import ROOT, PROGRAM, compile_program, identity, key, sha256
from tools.ci.gate import release_graph


def required(name):
    value = os.environ.get("STELLAVIUM_" + name)
    if not value:
        raise ValueError(f"Missing STELLAVIUM_{name}")
    return value


def inside(root, name):
    path = Path(name)
    if (not path.parts or path.as_posix() != name or path.is_absolute() or PureWindowsPath(name).drive
            or any(c in name for c in "\\:#?") or ".." in path.parts or "raw" in path.parts):
        raise ValueError(f"Invalid relative path {name!r}")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or "raw" in resolved.relative_to(root).parts:
        raise ValueError(f"Path leaves cooked scope: {name}")
    return resolved


def manifest(project, cooked):
    data = json.loads((ROOT / "project/manifest.json").read_text("utf-8"))
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise ValueError(f"{project}: unsupported schema")
    if data["project"] != project:
        raise ValueError(f"Expected project {project}")
    scenes = (ROOT / "assets").resolve()
    entry = inside(scenes, data["entry"])
    if entry.suffix != ".bsn" or not entry.is_file():
        raise ValueError(f"{project}: invalid entry {entry}")
    if not isinstance(data["assets"], list):
        raise ValueError(f"{project}: expected assets list")
    ids, paths = set(), set()
    for item in data["assets"]:
        key = item["id"]
        path = inside(cooked, item["path"])
        digest = item["sha256"]
        if (not isinstance(key, str) or not key or key in ids or path in paths
                or item["kind"] not in ("glb", "texture")
                or item["kind"] == "glb" and path.suffix.lower() != ".glb"
                or type(item["bytes"]) is not int or item["bytes"] < 0
                or not isinstance(digest, str) or len(digest) != 64
                or set(digest) - set("0123456789abcdef")):
            raise ValueError(f"{project}: duplicate or invalid asset {key} ({path.name})")
        ids.add(key)
        paths.add(path)
    return dict(data, assets_root=str(scenes), cooked_root=str(cooked))


def read(source, name):
    if source.startswith("https://"):
        return urlopen(source.rstrip("/") + "/" + quote(name), timeout=60)
    return inside(Path(source).resolve(), name).open("rb")


def fetch(source, name, target, digest, size=None):
    if target.is_file() and sha256(target) == digest:
        if size is not None and target.stat().st_size != size:
            raise ValueError(f"{name}: wrong bytes")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        copy = Path(directory) / "download"
        with read(source, name) as src, copy.open("wb") as dest:
            shutil.copyfileobj(src, dest)
        count = copy.stat().st_size
        if (size is not None and count != size) or sha256(copy) != digest:
            raise ValueError(f"{name}: bytes or sha256 mismatch")
        copy.replace(target)
    return count


def pull(session, source):
    cache = Path(session["cooked_root"])
    assets = session["assets"]
    version = hashlib.sha256(json.dumps(assets, sort_keys=True).encode()).hexdigest()
    view = inside(cache, version)
    view.mkdir(parents=True, exist_ok=True)
    transferred = 0
    for asset in assets:
        digest = asset["sha256"]
        blob = inside(cache, "objects/" + digest)
        try:
            transferred += fetch(source, asset["path"], blob, digest, asset["bytes"])
        except (OSError, ValueError) as error:
            raise ValueError(f'{asset["id"]}: {error}') from error
        dest = inside(view, asset["path"])
        if not dest.exists() or not dest.samefile(blob):
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
                link = Path(staging) / "asset"
                link.hardlink_to(blob)
                link.replace(dest)
    print(f"pull: {transferred} bytes", flush=True)
    session["cooked_root"] = str(view)


def prebuilt(source, directory):
    expected = identity()
    prefix = key(expected) + "/"
    try:
        with read(source, prefix + "build.json") as stream:
            record = json.load(stream)
        if record["build"] != expected:
            raise ValueError(f'expected {expected}, got {record["build"]}')
        program = directory / PROGRAM
        fetch(source, prefix + PROGRAM, program, record["sha256"])
        program.chmod(0o500)
        return program
    except (OSError, KeyError, ValueError) as error:
        raise ValueError(f"Prebuilt {prefix}: {error}. Use --build local with Rust.") from error


def package(session, output):
    release_graph()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        stage = Path(directory)
        data = {k: session[k] for k in ("schema", "project", "assets")}
        data["entry"] = "scene.scn.ron"
        subprocess.run(["cargo", "run", "--locked", "--no-default-features", "--features", "import",
                        "--", "project/manifest.json", "assets", stage / data["entry"]],
                       cwd=ROOT, check=True)
        cooked = stage / "cooked"
        cooked.mkdir()
        for asset in data["assets"]:
            fetch(session["cooked_root"], asset["path"], cooked / asset["path"],
                  asset["sha256"], asset["bytes"])
        (stage / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
        shutil.copy2(compile_program("--release", "--no-default-features", "--features", "desktop"),
                     stage / PROGRAM)
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", choices=["mount", "pull"], default="mount")
    parser.add_argument("--build", choices=["local", "prebuilt"], default="local")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--editor", action="store_true", help="open STELLAVIUM_EDITOR with PIE")
    target.add_argument("--package", action="store_true", help="publish to a new STELLAVIUM_OUTPUT directory")
    args = parser.parse_args()
    project = required("PROJECT")
    cooked = Path(required("COOKED")).resolve()
    source = required("SOURCE") if args.assets == "pull" else None
    builds = required("BUILDS") if args.build == "prebuilt" else None
    if (args.editor or args.package) and builds:
        parser.error("PIE and packaging require --build local")
    output = Path(required("OUTPUT")).resolve() if args.package else None
    editor = required("EDITOR") if args.editor else None
    if not source and not cooked.is_dir():
        raise ValueError(f"STELLAVIUM_COOKED: missing directory {cooked}")
    session = manifest(project, cooked)
    if source:
        pull(session, source)
    if output:
        return package(session, output)
    with tempfile.TemporaryDirectory() as directory:
        file = Path(directory) / "session.json"
        file.write_text(json.dumps(session), encoding="utf-8")
        file.chmod(0o400)
        if builds:
            command = [prebuilt(builds, file.parent)]
        elif editor:
            command = [editor]
        else:
            command = ["cargo", "run", "--locked"]
        env = dict(os.environ, STELLAVIUM_SESSION=str(file), JACKDAW_OPEN_PROJECT=str(ROOT))
        return subprocess.run(command, cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"{os.environ.get('STELLAVIUM_PROJECT', '')}: {error}")
