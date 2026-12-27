"""Use --project DIR once or register/list/use in the machine registry."""
import argparse
import os
from pathlib import Path
import subprocess

from .core import projects
from .core.assets import project_data
from .core.runtime import Operation, launch
from .core.store import home


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action")
    register = actions.add_parser("register", help="record a project and its explicit sources")
    register.add_argument("name")
    register.add_argument("directory", type=Path)
    actions.add_parser("list")
    actions.add_parser("use").add_argument("name")
    parser.add_argument("--project", type=Path, help="use this directory once")
    parser.add_argument("--assets", choices=["mount", "pull"])
    parser.add_argument("--build", choices=["local", "prebuilt"], default="local")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--editor", action="store_true", help="open STELLAVIUM_EDITOR with PIE")
    target.add_argument("--check", action="store_true", help="verify all assets and replay the scene headlessly")
    target.add_argument("--package", action="store_true", help="publish to a new STELLAVIUM_OUTPUT directory")
    args = parser.parse_args()
    if args.action and (args.project or args.editor or args.check or args.package):
        parser.error("choose a registry command or a launch target")
    path = Path(os.environ.get("STELLAVIUM_REGISTRY", home() / "projects.json")).resolve()
    expected = os.getenv("STELLAVIUM_PROJECT")
    overrides = {key: os.environ["STELLAVIUM_" + key] for key in ("COOKED", "SOURCE", "BUILDS")
                 if "STELLAVIUM_" + key in os.environ}
    if args.action == "list":
        data = projects.registry(path)
        for name, item in data["projects"].items():
            print("*" if name == data.get("current") else " ", name, item["project"], item["root"])
        return
    if args.action == "register":
        if args.assets:
            overrides["mode"] = args.assets
        item = projects.binding(args.directory.resolve(), overrides, expected)
        return projects.update(path, args.name, "register", item)
    if args.project is not None:
        item = dict(root=str(args.project.resolve()))
    else:
        item = projects.selected(path, args.name if args.action else None)
    if expected is not None:
        project_data(Path(item["root"]), expected)
        item["project"] = expected
    if args.action:
        return projects.update(path, args.name, "use", previous=item)
    if args.assets:
        overrides["mode"] = args.assets
    item.update(overrides)
    action = "editor" if args.editor else "check" if args.check else "export" if args.package else "preview"
    if action != "preview" and args.build == "prebuilt":
        parser.error("PIE, checking and packaging require --build local")
    if args.package:
        value = os.getenv("STELLAVIUM_OUTPUT")
        if value:
            item["OUTPUT"] = str(Path(value).resolve())
    if args.editor:
        item["EDITOR"] = os.environ.get("STELLAVIUM_EDITOR", projects.settings().get("editor"))

    def progress(event):
        if event.get("unit") == "bytes":
            print(f"pull: {event['done']} bytes", flush=True)

    op = Operation(item["root"], progress)
    result = op.execute(launch, item, op, action, args.build)
    if not args.package:
        return result


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode)
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise SystemExit(str(error))
