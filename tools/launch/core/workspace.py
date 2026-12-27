"""Desktop operations over the same registry, sessions, Git and assets as launch."""
from pathlib import Path
import shutil

from . import assets, git, projects, runtime
from .store import locked


def tools():
    editor = projects.settings().get("editor")
    return dict(rust=bool(shutil.which("cargo") and shutil.which("rustc")),
                git=bool(shutil.which("git")), editor=editor if editor and shutil.which(editor) else None)


def inspect(item, refresh=False):
    root = Path(item["root"])
    info = dict(br="", git="", changes=[], dirty=0, n=0, ahead=0, sync="unknown")
    try:
        info.update(git.status(root, refresh))
    except git.Offline as error:
        info.update(git.status(root), offline=str(error))
    except (OSError, ValueError) as error:
        info.update(error=str(error))
    probe = runtime.probe_prebuilt(root, item.get("BUILDS"))
    info.update(prebuilt=probe["status"], program=probe["message"])
    if probe["status"] in ("missing", "unreadable"):
        info["cached"] = runtime.probe_prebuilt(root, item["BUILDS"], offline=True)["status"] == "match"
    try:
        data = assets.project_data(root, item["project"])
        info["manifest"] = len(data["assets"])
        if not item.get("COOKED"):
            info["cloud"] = "未绑定"
        elif item.get("SOURCE", "").startswith("https://"):
            info["cloud"] = "按清单拉取"
        else:
            info["cloud"] = "待扫描"
    except (OSError, ValueError, KeyError, TypeError) as error:
        info.update(cloud="清单无效", error=str(error))
    return info


def perform(op, path, name, item, action, options):
    root = Path(item["root"])
    if action == "use":
        return projects.update(path, name, "use", previous=item)
    if action in ("remove", "bind"):
        new = projects.binding(root, options["sources"], item["project"]) if action == "bind" else None
        return projects.update(path, name, action, new, item)
    if action == "scan":
        with op.stage("扫描成品"):
            return assets.scan(item, options.get("dropped"))
    if action == "write":
        with op.stage("复核并写入清单"):
            return assets.write_manifest(item, options["token"], options["renames"], options.get("dropped"))
    if action in ("pull", "publish", "branch"):
        with locked(root):
            assets.project_data(root, item["project"])
            if action == "pull":
                with op.stage("检查远端并快进"):
                    git.sync(root)
                    assets.project_data(root, item["project"])
                    return
            with op.stage("另存并推送" if action == "branch" else "提交并推送"):
                return git.publish(item, options["confirmed"], options["files"], options["message"],
                                   separate=action == "branch")
    if action not in ("preview", "editor", "export"):
        raise ValueError("未知操作")
    available = tools()
    if action != "preview" and not available["rust"]:
        raise ValueError("请先安装 Rust 工具链")
    if action == "editor":
        if not available["editor"]:
            raise ValueError("请在工具链中选择 Jackdaw")
        item["EDITOR"] = available["editor"]
    if action == "export":
        if not options.get("directory"):
            raise ValueError("请选择输出位置")
        output = Path(options["directory"]).resolve() / runtime.program(root).removesuffix(".exe")
        if output.is_relative_to(root):
            raise ValueError("请选择工程外的输出目录")
        item["OUTPUT"] = str(output)
    return runtime.launch(item, op, action, "auto" if action == "preview" else "local",
                          desktop=True, offline=options.get("offline", False))
