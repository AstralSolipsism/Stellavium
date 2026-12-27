"""Select a game with --project DIR or register/list/use via STELLAVIUM_REGISTRY.
STELLAVIUM_PROJECT, if provided, checks the manifest ID.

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

from tools.ci.build import binary, compile_program, identity, key, program, sha256
from tools.ci.gate import release_graph


def required(name, config=None):
    value = os.environ.get("STELLAVIUM_" + name, (config or {}).get(name))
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


def project_data(root, expected=None):
    binary(root)
    if not (root / "Cargo.lock").is_file():
        raise ValueError(f"{root}: missing Cargo.lock")
    data = json.loads((root / "project/manifest.json").read_text("utf-8"))
    project = data["project"]
    if not isinstance(project, str) or not project:
        raise ValueError(f"{root}: invalid project")
    for declared in (expected, os.environ.get("STELLAVIUM_PROJECT")):
        if declared is not None and project != declared:
            raise ValueError(f"{root}: expected project {declared}, got {project}")
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise ValueError(f"{project}: unsupported schema")
    scenes = (root / "assets").resolve()
    entry = inside(scenes, data["entry"])
    if entry.suffix != ".bsn" or not entry.is_file():
        raise ValueError(f"{project}: invalid entry {entry}")
    if not isinstance(data["assets"], list):
        raise ValueError(f"{project}: expected assets list")
    return dict(data, assets_root=str(scenes))


def select(args):
    if args.project is not None:
        root = args.project.resolve()
        return root, project_data(root), {}

    path = Path(required("REGISTRY")).resolve()
    registry = json.loads(path.read_text("utf-8")) if path.exists() else {"projects": {}}
    projects = registry["projects"]
    current = registry.get("current")
    if args.action == "list":
        for name, item in projects.items():
            print("*" if name == current else " ", name, item["project"], item["root"])
        return
    if args.action == "register":
        root = args.directory.resolve()
        item = {"root": str(root), "project": project_data(root)["project"]}
        for name in ("COOKED", "SOURCE", "BUILDS"):
            value = os.environ.get("STELLAVIUM_" + name)
            if value:
                item[name] = value if value.startswith("https://") else str(Path(value).resolve())
        projects[args.name] = item
    else:
        name = args.name if args.action == "use" else current
        if name not in projects:
            raise ValueError(f"Unknown or unselected project {name!r}: use NAME or --project DIR")
        item = projects[name]
        root = Path(item["root"])
        data = project_data(root, item["project"])
        if not args.action:
            return root, data, item
        registry["current"] = name
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        new = Path(directory) / "registry.json"
        new.write_text(json.dumps(registry, indent=2), encoding="utf-8")
        new.replace(path)


def manifest(data, cooked):
    project = data["project"]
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
    return dict(data, cooked_root=str(cooked))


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


def prebuilt(root, source, directory):
    expected = identity(root)
    prefix = key(expected) + "/"
    try:
        with read(source, prefix + "build.json") as stream:
            record = json.load(stream)
        if record["build"] != expected:
            raise ValueError(f'expected {expected}, got {record["build"]}')
        path = directory / program(root)
        fetch(source, prefix + path.name, path, record["sha256"])
        path.chmod(0o500)
        print(f"prebuilt: {prefix}{path.name} sha256={record['sha256']}", flush=True)
        return path
    except (OSError, KeyError, ValueError) as error:
        raise ValueError(f"Prebuilt {prefix}: {error}. Use --build local with Rust.") from error


def check(root, session, file, *output):
    subprocess.run([compile_program(root, "import"), file, session["assets_root"],
                    session["cooked_root"], *output], cwd=root, check=True)


def package(root, session, file, output):
    release_graph(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        stage = Path(directory)
        data = {k: session[k] for k in ("schema", "project", "assets")}
        data["entry"] = "scene.scn.ron"
        check(root, session, file, stage / data["entry"])
        cooked = stage / "cooked"
        cooked.mkdir()
        for asset in data["assets"]:
            fetch(session["cooked_root"], asset["path"], cooked / asset["path"],
                  asset["sha256"], asset["bytes"])
        (stage / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
        shutil.copy2(compile_program(root, "desktop"), stage / program(root))
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action")
    register = actions.add_parser("register", help="record a project and its explicit sources")
    register.add_argument("name")
    register.add_argument("directory", type=Path)
    actions.add_parser("list")
    actions.add_parser("use").add_argument("name")
    parser.add_argument("--project", type=Path, help="use this directory once")
    parser.add_argument("--assets", choices=["mount", "pull"], default="mount")
    parser.add_argument("--build", choices=["local", "prebuilt"], default="local")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--editor", action="store_true", help="open STELLAVIUM_EDITOR with PIE")
    target.add_argument("--check", action="store_true", help="verify all assets and replay the scene headlessly")
    target.add_argument("--package", action="store_true", help="publish to a new STELLAVIUM_OUTPUT directory")
    args = parser.parse_args()
    if args.action and (args.project or args.editor or args.check or args.package):
        parser.error("choose a registry command or a launch target")
    selected = select(args)
    if not selected:
        return
    root, data, config = selected
    cooked = Path(required("COOKED", config)).resolve()
    source = required("SOURCE", config) if args.assets == "pull" else None
    builds = required("BUILDS", config) if args.build == "prebuilt" else None
    if (args.editor or args.package or args.check) and builds:
        parser.error("PIE, checking and packaging require --build local")
    output = Path(required("OUTPUT")).resolve() if args.package else None
    editor = required("EDITOR") if args.editor else None
    if not source and not cooked.is_dir():
        raise ValueError(f"STELLAVIUM_COOKED: missing directory {cooked}")
    session = manifest(data, cooked)
    if source:
        pull(session, source)
    with tempfile.TemporaryDirectory() as directory:
        file = Path(directory) / "session.json"
        file.write_text(json.dumps(session), encoding="utf-8")
        file.chmod(0o400)
        if args.check:
            return check(root, session, file)
        if output:
            return package(root, session, file, output)
        if builds:
            command = [prebuilt(root, builds, file.parent)]
        elif editor:
            command = [editor]
        else:
            command = [compile_program(root, "dev")]
        env = dict(os.environ, STELLAVIUM_SESSION=str(file), JACKDAW_OPEN_PROJECT=str(root))
        return subprocess.run(command, cwd=root, env=env).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"{os.environ.get('STELLAVIUM_PROJECT', '')}: {error}")
