"""Registry transactions and independent project creation."""
import json
import os
from pathlib import Path
import shutil
import tempfile

from tools.ci.build import fingerprint
from .assets import location, manifest, project_data
from .git import git, remote_url
from .store import home, load, locked, replace


def settings(editor=None):
    path = home() / "settings.json"
    with locked(path):
        data = load(path, {})
        if editor is not None:
            selected = shutil.which(editor or "jackdaw")
            if not selected:
                raise ValueError("未找到可执行的 Jackdaw，请选择编辑器程序")
            data["editor"] = str(Path(selected).absolute())
            replace(path, data)
        return data


def registry(path):
    return load(path, {"projects": {}})


def selected(path, name=None):
    data = registry(path)
    name = name if name is not None else data.get("current")
    if name not in data["projects"]:
        raise ValueError(f"Unknown or unselected project {name!r}: use NAME or --project DIR")
    return data["projects"][name]


def binding(root, sources, expected=None):
    data = project_data(root, expected)
    item = dict(root=str(root), project=data["project"])
    for name in ("SOURCE", "COOKED", "BUILDS"):
        if value := sources.get(name):
            item[name] = location(value)
    if item.get("COOKED", "").startswith("https://"):
        raise ValueError("请选择本地挂载点或缓存目录")
    if "mode" in sources:
        item["mode"] = sources["mode"]
        if item["mode"] == "pull" and item.get("SOURCE") == item.get("COOKED"):
            raise ValueError("拉取源和本地缓存目录不能相同")
    manifest(data, Path(item.get("COOKED", root)))
    return item


def update(path, name, action, item=None, previous=None):
    with locked(path):
        data = registry(path)
        projects = data["projects"]
        if action == "use":
            target = selected(path, name)
            if previous is not None and target != previous:
                raise ValueError("登记已变化，请刷新后重试")
            project_data(Path(target["root"]), target["project"])
        elif action == "register":
            projects[name] = item
        else:
            if projects.get(name) != previous:
                raise ValueError("登记已变化，请刷新后重试")
            if action == "remove":
                del projects[name]
                if data.get("current") == name:
                    del data["current"]
            else:
                projects[name] = item
        if action in ("use", "add"):
            data["current"] = name
        replace(path, data)


def create(template, root, project, url):
    record = json.loads((template / "template.json").read_text("utf-8"))
    shutil.copytree(template / "game", root, dirs_exist_ok=True)
    if fingerprint(root) != record["template"]:
        raise ValueError("模板或 Cargo.lock 不匹配，请重新下载完整目录包")
    replace(root / "project/manifest.json",
            dict(schema=1, project=project, assets=[], entry="Main.bsn"))
    git(root, "init", "-b", "main")
    if url:
        git(root, "remote", "add", "origin", remote_url(url))


def add(path, template, mode, directory, name, url, sources):
    if not directory or mode == "new" and not name:
        raise ValueError("请填写项目名称和目录")
    root = Path(directory).resolve()
    with locked(root):
        if mode == "local":
            item = binding(root, sources)
        else:
            if root.exists() and any(root.iterdir()):
                raise ValueError("请指定空目录")
            root.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=root.parent) as temp:
                stage = Path(temp) / "project"
                if mode == "git":
                    git(root.parent, "clone", "--", remote_url(url), str(stage))
                elif mode == "new":
                    create(template, stage, name, url)
                else:
                    raise ValueError("未知添加方式")
                item = binding(stage, sources)
                if os.name == "nt" and root.exists():
                    root.rmdir()  # Windows cannot rename onto an empty directory.
                stage.rename(root)
                item["root"] = str(root)
        alias = name or item["project"]
        names = registry(path)["projects"]
        if alias in names:
            short = f"{alias} ({root.name})"
            alias = short if short not in names else f"{alias} ({root})"
        update(path, alias, "add", item)
        return alias
