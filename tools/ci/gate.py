"""Linux PR checks. A failed scan never emits a delta."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def git(*args, cwd="."):
    return subprocess.check_output(["git", *args], cwd=cwd).decode()


def needs_code(base):
    names = git("diff", "--name-only", "--no-renames", "-z", base, "HEAD").split("\0")[:-1]
    return not names or any(not (n == "README.md" or
                                n.startswith("docs/") and n.endswith(".md")) for n in names)


def findings(root, build, machete):
    messages = [json.loads(line) for line in build.stdout.splitlines()]
    if (build.returncode or not messages or messages[-1] != {"reason": "build-finished", "success": True}
            or not any(m["reason"] == "compiler-artifact" for m in messages)):
        raise ValueError(f"{root}: incomplete rustc scan")
    result = set()
    for m in messages:
        if m["reason"] != "compiler-message":
            continue
        diag = m["message"]
        rule = (diag["code"] or {}).get("code", "")
        if rule == "dead_code" or rule.startswith("unused_"):
            for span in diag["spans"]:
                if span["is_primary"]:
                    symbol = "".join(t["text"][t["highlight_start"]-1:t["highlight_end"]-1]
                                     for t in span["text"])
                    result.add((rule, str(Path(span["file_name"])), symbol))
    report = json.loads(machete.stdout)
    # cargo-machete 0.10.1 emits {} on a clean scan, exit 1 for findings.
    if not (machete.returncode == 0 and report == {}):
        if machete.returncode != 1 or not report["crates"]:
            raise ValueError(f"{root}: incomplete cargo-machete scan")
        for crate in report["crates"]:
            path = (root / crate["manifest_path"]).relative_to(root)
            if not isinstance(crate["unused"], list) or not crate["unused"]:
                raise ValueError(f"{root}: missing unused dependencies")
            for dep in crate["unused"]:
                result.add(("cargo-machete", str(path), dep))
    return result


def scan(root):
    print(f"Scanning {root}", flush=True)
    if not (root / "Cargo.toml").is_file():
        files = git("ls-files", "-z", cwd=root).split("\0")
        if root == Path.cwd() or any(f.endswith((".rs", "Cargo.toml", "Cargo.lock")) for f in files):
            raise ValueError("Missing Cargo.toml")
        print("baseline: no Rust project")
        return set()
    build = subprocess.run(["cargo", "check", "--workspace", "--all-targets", "--locked",
                            "--message-format=json"], cwd=root, stdout=subprocess.PIPE)
    machete = subprocess.run(["cargo", "machete", "--json", "--skip-target-dir"],
                             cwd=root, stdout=subprocess.PIPE)
    found = findings(root, build, machete)
    print(f"{root}: complete ({len(found)} findings)")
    return found


def shadow(base):
    names = iter(git("diff", "--name-status", "-z", "-M", base, "HEAD").split("\0")[:-1])
    renames = {}
    for status in names:
        old = next(names)
        if status.startswith("R"):
            renames[old] = next(names)
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        tree = Path(tmp) / "base"
        git("worktree", "add", "--detach", tree, base)
        try:
            before = scan(tree)
        finally:
            git("worktree", "remove", "--force", tree)
    after = scan(Path.cwd())
    delta = after - {(rule, renames.get(path, path), symbol) for rule, path, symbol in before}
    print(json.dumps({"base": base, "sample": git("rev-parse", "HEAD").strip(), "added": sorted(delta)}))


def release_graph():
    tree = subprocess.check_output(["cargo", "tree", "--locked", "--no-default-features",
        "--features", "desktop", "--edges", "normal,build", "--prefix", "none",
        "--format", "{p}|{f}"], text=True)
    packages, flags = set(), set()
    for row in tree.splitlines():
        package, features = row.removesuffix(" (*)").split("|")
        packages.add(package.split()[0])
        flags.update(features.split(","))
    forbidden = {p for p in packages if p.startswith(("jackdaw", "bevy_gizmos", "bevy_remote",
                  "bevy_dev_tools", "notify", "ipc-channel"))}
    forbidden.update(flags.intersection({"file_watcher", "pie", "bevy_remote", "bevy_gizmos"}))
    missing = {"bevy_gltf", "bevy_animation", "bevy_pbr", "stellavium_core"} - packages
    if forbidden or missing:
        raise ValueError(f"desktop: forbidden={forbidden}, missing={missing}")
    print(f"desktop: {len(packages)} packages, glTF + animation + PBR, no developer tools")


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "release":
        release_graph()
    else:
        base = git("merge-base", "origin/" + os.environ["BASE_REF"], "HEAD").strip()
        if mode == "scope":
            print("code=" + str(needs_code(base)).lower())
        elif mode == "shadow":
            shadow(base)
        else:
            raise SystemExit("expected scope, shadow or release")
