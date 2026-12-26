"""On a trusted native builder, run python3 -m tools.ci.build to populate STELLAVIUM_OUTPUT."""
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PROGRAM = "stellavium.exe" if os.name == "nt" else "stellavium"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identity():
    inputs = [ROOT / "Cargo.lock"]
    for package in (ROOT, ROOT / "crates/core"):
        inputs.extend(p for p in (package / "Cargo.toml", package / "build.rs",
                                  package / ".cargo/config.toml") if p.exists())
    for directory in ("src", "crates/core/src"):
        inputs.extend((ROOT / directory).rglob("*.rs"))
    sources = [(p.relative_to(ROOT).as_posix(), sha256(p)) for p in sorted(inputs)]
    return dict(source=hashlib.sha256(json.dumps(sources).encode()).hexdigest(),
                system=platform.system(), arch=platform.machine(), features=["dev"], scene=1)


def key(build):
    return hashlib.sha256(json.dumps(build, sort_keys=True).encode()).hexdigest()


def compile_program(*flags):
    output = subprocess.check_output(
        ["cargo", "build", "--locked", "--message-format=json-render-diagnostics", *flags],
        cwd=ROOT, text=True)
    return next(Path(m["executable"]) for m in map(json.loads, output.splitlines())
                if m["reason"] == "compiler-artifact" and m["executable"]
                and m["target"]["name"] == "stellavium")


if __name__ == "__main__":
    if not os.environ.get("STELLAVIUM_OUTPUT"):
        raise SystemExit("Missing STELLAVIUM_OUTPUT")
    out = Path(os.environ["STELLAVIUM_OUTPUT"])
    out.mkdir(parents=True, exist_ok=True)
    build = identity()
    with tempfile.TemporaryDirectory(dir=out) as staging:
        path = Path(staging) / PROGRAM
        shutil.copy2(compile_program(), path)
        record = dict(build=build, sha256=sha256(path))
        (path.parent / "build.json").write_text(json.dumps(record), encoding="utf-8")
        path.parent.rename(out / key(build))
    print(key(build), record)
