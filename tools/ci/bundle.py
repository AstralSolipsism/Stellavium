"""Prepare a relocatable game template and freeze Hub on the target OS."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from tools.ci.build import cargo, fingerprint
from tools.ci.gate import release_graph

ROOT = Path(__file__).resolve().parents[2]


def prepare(sdk, destination):
    game = destination / "game"
    library = game / "vendor/stellavium"
    for part in (Path("."), Path("crates/core")):
        shutil.copytree(sdk / part / "src", library / part / "src")
        shutil.copyfile(sdk / part / "Cargo.toml", library / part / "Cargo.toml")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=sdk, text=True).strip()
    snapshot = dict(revision=revision, sha256=fingerprint(library))
    (game / "vendor/sdk.json").write_text(json.dumps(snapshot), encoding="utf-8")

    sample = sdk / "samples/sandbox"
    (game / "src").mkdir()
    shutil.copyfile(sample / "src/main.rs", game / "src/main.rs")
    manifest = (sample / "Cargo.toml").read_text("utf-8")
    version = cargo(library)["package"]["version"]
    manifest = manifest.replace('name = "sandbox"', 'name = "game"').replace(
        'path = "../.."', f'path = "vendor/stellavium", version = "={version}"')
    (game / "Cargo.toml").write_text('[workspace]\nexclude = ["vendor/stellavium"]\n\n' + manifest,
                                      encoding="utf-8")
    editor = (sample / "jackdaw.toml").read_text("utf-8").replace('"sandbox"', '"game"')
    (game / "jackdaw.toml").write_text(editor, encoding="utf-8")
    (game / ".gitignore").write_text("target/\n.jackdaw/\n.stellavium/\n", encoding="utf-8")
    (game / "assets").mkdir()
    (game / "assets/Main.bsn").write_text("""// jackdaw 0.20.2 | bevy 0.20
bevy_ecs::hierarchy::Children [
    #Camera
    stellavium_core::ViewRig {
        target: glam::Vec3 { y: 1.0 },
        offset: glam::Vec3 { y: 1.5, z: 8.0 },
        fov: 0.65,
    }
    jackdaw_scene_types::node_id::SceneNodeId(1)
]
""", encoding="utf-8")
    subprocess.run(["cargo", "generate-lockfile"], cwd=game, check=True)
    for feature in ("dev", "import"):
        subprocess.run(["cargo", "tree", "--locked", "--no-default-features", "--features", feature],
                       cwd=game, check=True, stdout=subprocess.DEVNULL)
    release_graph(game)
    (destination / "template.json").write_text(
        json.dumps(dict(snapshot, template=fingerprint(game))), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sdk", type=Path, default=ROOT)
    parser.add_argument("--template-only", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        parser.error("choose a new output directory outside the repository")
    output.mkdir(parents=True)
    if args.template_only:
        prepare(args.sdk.resolve(), output)
        return
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        resources = Path(temp) / "resources"
        prepare(args.sdk.resolve(), resources)
        shutil.copyfile(ROOT / "tools/hub/index.html", resources / "index.html")
        name = "Stellavium Hub"
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onedir", "--windowed", "--name", name,
            "--distpath", output, "--workpath", temp, "--specpath", temp, "--paths", ROOT,
            "--add-data", f"{resources}:resources", ROOT / "tools/hub/__main__.py"
        ], cwd=ROOT, check=True)
        if sys.platform == "win32":
            shutil.make_archive(str(output / name), "zip", output, name)
        else:
            shutil.make_archive(str(output / name), "gztar", output, name)


if __name__ == "__main__":
    main()
