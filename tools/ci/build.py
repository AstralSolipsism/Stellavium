"""Build a game on a trusted machine with python3 -m tools.ci.build PROJECT."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import tomllib


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def key(build):
    return hashlib.sha256(json.dumps(build, sort_keys=True).encode()).hexdigest()


def fingerprint(folder):
    return key({file.relative_to(folder).as_posix(): sha256(file)
                for file in folder.rglob("*") if file.is_file()})


def cargo(root):
    with (root / "Cargo.toml").open("rb") as stream:
        return tomllib.load(stream)


def binary(root):
    manifest = cargo(root)
    package = manifest["package"]
    targets = [b["name"] for b in manifest.get("bin", [])]
    if (root / "src/main.rs").is_file() and not targets:
        targets.append(package["name"])
    if "default-run" in package:
        targets = [package["default-run"]]
    if len(targets) != 1 or Path(targets[0]).name != targets[0]:
        raise ValueError(f"{root}: expected one game binary or package.default-run")
    return targets[0]


def sources(root, seen):
    # Follow path dependencies offline, without embedding machine paths in the key.
    if root in seen:
        return
    seen.add(root)
    manifest = cargo(root)
    package = manifest["package"]
    build = package.get("build", "build.rs")
    files = {root / name for name in ("Cargo.toml", ".cargo/config", ".cargo/config.toml")}
    if build:
        files.add(root / (build if isinstance(build, str) else "build.rs"))
    files.update((root / "src").rglob("*"))
    for target in [manifest.get("lib", {}), *manifest.get("bin", [])]:
        if "path" in target:
            files.add(root / target["path"])
    yield package["name"], key({p.relative_to(root).as_posix(): sha256(p)
                                for p in files if p.is_file()})

    tables = [manifest, *manifest.get("target", {}).values()]
    dependencies = [table.get(group, {}) for table in tables
                    for group in ("dependencies", "build-dependencies")]
    dependencies.extend(manifest.get("patch", {}).values())
    for group in dependencies:
        for name, spec in group.items():
            base = root
            if isinstance(spec, dict) and spec.get("workspace"):
                for base in (root, *root.parents):
                    if (base / "Cargo.toml").is_file() and "workspace" in (owner := cargo(base)):
                        spec = owner["workspace"]["dependencies"][name]
                        break
                else:
                    raise ValueError(f"{root}: missing workspace for {name}")
            if isinstance(spec, dict) and "path" in spec:
                yield from sources((base / spec["path"]).resolve(), seen)


def identity(root):
    project = json.loads((root / "project/manifest.json").read_text("utf-8"))["project"]
    lock = root / "Cargo.lock"
    sdk = [p for p in tomllib.loads(lock.read_text("utf-8"))["package"]
           if p["name"] == "stellavium"]
    if not project or len(sdk) != 1:
        raise ValueError(f"{root}: missing project or ambiguous SDK in Cargo.lock")
    return dict(project=project, binary=binary(root), sdk=sdk[0]["version"],
                lock=sha256(lock), source=key(sorted(sources(root, set()))),
                system=platform.system(), arch=platform.machine(), features=["dev"], scene=1)


def program(root):
    return binary(root) + (".exe" if os.name == "nt" else "")


def compile_program(root, feature, target):
    # Same-name games can share a target directory. Cache per workspace and
    # publish per session so concurrent feature builds cannot replace the program.
    options = dict(cwd=root, text=True, encoding="utf-8", errors="replace")
    if getattr(sys, "frozen", False):
        options.update(stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    metadata = subprocess.check_output(
        ["cargo", "metadata", "--locked", "--no-deps", "--format-version=1"], **options)
    cache = Path(json.loads(metadata)["build_directory"])
    env = dict(os.environ, CARGO_BUILD_BUILD_DIR=str(cache / "{workspace-path-hash}"))
    name = binary(root)
    command = ["cargo", "build", "--locked", "--message-format=json-render-diagnostics",
               "--bin", name, "--no-default-features", "--features", feature, "--target-dir", target]
    if feature == "desktop":
        command.append("--release")
    output = subprocess.check_output(command, env=env, **options)
    return next(Path(m["executable"]) for m in map(json.loads, output.splitlines())
                if m["reason"] == "compiler-artifact" and m["executable"]
                and m["target"]["name"] == name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    root = parser.parse_args().project.resolve()
    if not os.environ.get("STELLAVIUM_OUTPUT"):
        raise SystemExit("Missing STELLAVIUM_OUTPUT")
    out = Path(os.environ["STELLAVIUM_OUTPUT"])
    out.mkdir(parents=True, exist_ok=True)
    build = identity(root)
    with tempfile.TemporaryDirectory(dir=out) as staging:
        path = Path(staging) / program(root)
        with tempfile.TemporaryDirectory(dir=staging) as target:
            shutil.copy2(compile_program(root, "dev", target), path)
        if build != identity(root):
            raise SystemExit("Build inputs changed during compilation")
        record = dict(build=build, sha256=sha256(path))
        (path.parent / "build.json").write_text(json.dumps(record), encoding="utf-8")
        path.parent.rename(out / key(build))
    print(key(build), record)
