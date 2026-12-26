"""Launch a project with an explicitly bound, read-only cooked directory."""
import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def required(name):
    value = os.environ.get("STELLAVIUM_" + name)
    if not value:
        raise ValueError(f"Missing STELLAVIUM_{name}")
    return value


def inside(root, name):
    path = Path(name)
    if (not path.parts or path.is_absolute() or PureWindowsPath(name).drive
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
                or type(item["bytes"]) is not int or item["bytes"] < 0
                or not isinstance(digest, str) or len(digest) != 64
                or set(digest) - set("0123456789abcdef")):
            raise ValueError(f"{project}: duplicate or invalid asset {key} ({path.name})")
        ids.add(key)
        paths.add(path)
    return dict(data, assets_root=str(scenes), cooked_root=str(cooked))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--editor", action="store_true", help="open STELLAVIUM_EDITOR with PIE")
    args = parser.parse_args()
    project = required("PROJECT")
    cooked = Path(required("COOKED")).resolve(strict=True)
    session = manifest(project, cooked)
    command = [required("EDITOR")] if args.editor else ["cargo", "run", "--locked"]
    with tempfile.TemporaryDirectory() as directory:
        file = Path(directory) / "session.json"
        file.write_text(json.dumps(session), encoding="utf-8")
        file.chmod(0o400)
        env = dict(os.environ, STELLAVIUM_SESSION=str(file), JACKDAW_OPEN_PROJECT=str(ROOT))
        return subprocess.run(command, cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(f"{os.environ.get('STELLAVIUM_PROJECT', '')}: {error}")
