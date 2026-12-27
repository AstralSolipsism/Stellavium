import hashlib
import json
from pathlib import Path, PureWindowsPath
import shutil
import tempfile

from urllib.parse import quote, unquote, urlsplit
from urllib.request import urlopen

from tools.ci.build import binary, key, sha256
from .store import locked, replace


def raw(path):
    return any(Path(part) == Path("raw") for part in path.parts)


def location(value):
    if not value:
        raise ValueError("缺少目录或来源")
    if "://" in value:
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or raw(Path(unquote(url.path))):
            raise ValueError("请指定 HTTPS 基址或成品目录，不能使用 raw 路径")
        return value
    path = Path(value).expanduser()
    if raw(path) or raw(path.resolve()):
        raise ValueError(f"禁止使用 raw 目录 {value}")
    return str(path.resolve())


def asset_locations(cooked, source=None):
    cache = location(cooked) if cooked else None
    source = location(source) if source else None
    if cache and cache.startswith("https://"):
        raise ValueError("请选择本地挂载点或缓存目录")
    if cache and source and not source.startswith("https://"):
        if Path(cache).is_relative_to(source) or Path(source).is_relative_to(cache):
            raise ValueError("拉取源和本地缓存目录不能相同或互相包含")
    return cache, source


def inside(root, name):
    path = Path(name)
    if (not path.parts or path.as_posix() != name or path.is_absolute() or PureWindowsPath(name).drive
            or any(c in name for c in "\\:#?") or ".." in path.parts or raw(path)):
        raise ValueError(f"Invalid relative path {name!r}")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or raw(resolved):
        raise ValueError(f"Path leaves cooked scope: {name}")
    return resolved


def project_data(root, *identities):
    binary(root)
    if not (root / "Cargo.lock").is_file():
        raise ValueError(f"{root}: missing Cargo.lock")
    data = json.loads(inside(root, "project/manifest.json").read_text("utf-8"))
    project = data["project"]
    if not isinstance(project, str) or not project:
        raise ValueError(f"{root}: invalid project")
    for expected in identities:
        if expected is not None and project != expected:
            raise ValueError(f"{root}: expected project {expected}, got {project}")
    if type(data["schema"]) is not int or data["schema"] != 1:
        raise ValueError(f"{project}: unsupported schema")
    scenes = (root / "assets").resolve()
    entry = inside(scenes, data["entry"])
    if entry.suffix != ".bsn" or not entry.is_file():
        raise ValueError(f"{project}: invalid entry {entry}")
    if not isinstance(data["assets"], list):
        raise ValueError(f"{project}: expected assets list")
    return dict(data, assets_root=str(scenes))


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
    if source is None:
        raise ValueError(f"{name}: 离线缓存缺失或摘要不符")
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


def pull(session, source, offline=False):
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
            transferred += fetch(None if offline else source, asset["path"], blob, digest, asset["bytes"])
        except (OSError, ValueError) as error:
            raise ValueError(f'{asset["id"]}: {error}') from error
        dest = inside(view, asset["path"])
        if not dest.exists() or not dest.samefile(blob):
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
                link = Path(staging) / "asset"
                link.hardlink_to(blob)
                link.replace(dest)
    session["cooked_root"] = str(view)
    return transferred


def source_dir(item):
    pulling = item.get("mode") == "pull"
    cache, source = asset_locations(item.get("COOKED"), item.get("SOURCE") if pulling else None)
    value = source if pulling else cache
    if not value or value.startswith("https://"):
        raise ValueError("请先绑定可枚举的成品目录，HTTPS 源仅按清单拉取")
    return Path(value)


def scan(item, dropped=None):
    root, folder = Path(item["root"]), source_dir(item)
    file = inside(root, "project/manifest.json")
    before = sha256(file)
    data = project_data(root, item["project"])
    manifest(data, folder)
    previous = {row["path"]: row for row in data["assets"]}
    found = {}
    diff = dict(added=[], changed=[], missing=[], ignored=[], blocked=[])

    def visit(file):
        name = file.relative_to(folder).as_posix()
        try:
            path = inside(folder, name)
        except (OSError, ValueError, RuntimeError):
            diff["blocked"].append(name)
            return
        if path.is_dir():
            if file.is_symlink():
                diff["blocked"].append(name)
            else:
                for child in sorted(path.iterdir()):
                    visit(child)
        elif path.suffix.lower() not in (".glb", ".png") or not path.is_file():
            diff["ignored"].append(name)
        else:
            old = previous.get(name)
            record = dict(old or {}, path=name, bytes=path.stat().st_size, sha256=sha256(path),
                          kind="glb" if path.suffix.lower() == ".glb" else "texture")
            found[name] = record
            if not old:
                diff["added"].append(record)
            elif old != record:
                diff["changed"].append(record)

    if dropped is None:
        for path in sorted(folder.iterdir()):
            visit(path)
        diff["missing"] = sorted(previous.keys() - found.keys())
    else:
        for name in dropped:
            file = Path(name)
            if file.is_absolute() and ".." not in file.parts and not raw(file):
                # Resolve the mount alias but leave the selected link for visit to check.
                file = file.parent.resolve() / file.name
                if file.is_relative_to(folder):
                    visit(file)
                    continue
            diff["blocked"].append(name)
    diff["token"] = key([item, before, diff, found])
    return diff


def write_manifest(item, token, renames, dropped=None):
    root = Path(item["root"])
    with locked(root):
        path = inside(root, "project/manifest.json")
        original = path.read_bytes()
        diff = scan(item, dropped)
        if token != diff["token"]:
            raise ValueError("清单、绑定或成品已变化，请重新扫描")
        data = json.loads(original)
        rows = {row["path"]: row for row in data["assets"]}
        ids = {row["id"] for row in rows.values()}
        for row in diff["changed"] + diff["added"]:
            name = row["path"]
            if old := renames.get(name):
                if (old not in diff["missing"] or old not in rows or name in rows
                        or rows[old]["kind"] != row["kind"]):
                    raise ValueError("请选择同类型的缺失项，每项只能用于一次改名")
                row = dict(rows.pop(old), **row)
            elif name not in rows:
                stem = Path(name).stem
                identifier = stem
                number = 1
                while identifier in ids:
                    number += 1
                    identifier = f"{stem}-{number}"
                row["id"] = identifier
                ids.add(identifier)
            rows[name] = row
        if data["assets"] == list(rows.values()):
            return False
        data["assets"] = list(rows.values())
        manifest(data, source_dir(item))
        if path.read_bytes() != original:
            raise ValueError("清单已变化，请重新扫描")
        replace(path, data)
        return True
