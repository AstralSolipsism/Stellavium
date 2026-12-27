"""One target per operation, shared by CLI and desktop."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from uuid import uuid4

from tools.ci.build import compile_program, identity, key, program, sha256
from tools.ci.gate import release_graph
from .assets import asset_locations, fetch, location, manifest, project_data, pull, read
from .git import Conflict, Offline, sync
from .store import home, locked, replace


class Operation:
    def __init__(self, target, notify=None):
        self.operation_id = uuid4().hex
        self.target = target
        self.notify = notify
        self.step = "准备"

    def event(self, state, **details):
        if self.notify:
            self.notify(dict(operation_id=self.operation_id, target=self.target,
                             step=self.step, state=state, **details))

    @contextmanager
    def stage(self, name, **details):
        self.step = name
        self.event("running", **details)
        yield
        self.event("succeeded")

    def execute(self, function, *args, **kwargs):
        try:
            result = function(*args, **kwargs)
        except Exception as error:
            actions = ["retry"]
            if isinstance(error, Offline):
                actions.append("offline")
            if isinstance(error, Conflict):
                actions = ["conflict"]
            message = str(error)
            if isinstance(error, subprocess.CalledProcessError):
                message = "请核对工具链、Cargo.lock 与项目依赖。" + (error.stderr or message)[-1500:]
            self.event("failed", terminal=True, code=type(error).__name__,
                       message=message, actions=actions)
            raise
        self.event("succeeded", terminal=True, result=result)
        return result


def probe_prebuilt(root, builds, offline=False):
    if not builds:
        return dict(status="none", message="未配置预编译底座源")
    try:
        builds = location(builds)
        expected = identity(root)
        prefix = key(expected) + "/"
        metadata = str(home() / "programs" / key(builds)) if offline else builds
        with read(metadata, prefix + "build.json") as stream:
            record = json.load(stream)
        if record["build"] != expected:
            return dict(status="mismatch", message=f'expected {expected}, got {record["build"]}')
        digest = record["sha256"]
        if not isinstance(digest, str) or len(digest) != 64 or set(digest) - set("0123456789abcdef"):
            raise ValueError("sha256")
        return dict(status="match", message="身份匹配，可免编译预览", source=builds, prefix=prefix, sha256=digest)
    except OSError as error:
        if isinstance(error, FileNotFoundError) or getattr(error, "code", None) == 404:
            return dict(status="missing", message="未找到匹配记录")
        return dict(status="unreadable", message=f"无法读取底座源 {error}")
    except (KeyError, ValueError, TypeError) as error:
        return dict(status="invalid", message=f"构建记录或工程身份无效 {error}")


def prebuilt(root, source, directory, offline=False, record=None):
    record = record or probe_prebuilt(root, source, offline)
    if record["status"] != "match":
        raise ValueError(f"Prebuilt: {record['message']}. Use --build local with Rust.")
    source = record["source"]
    name = program(root)
    cached = home() / "programs" / record["sha256"] / name
    fetch(None if offline else source, record["prefix"] + name, cached, record["sha256"])
    current = identity(root)
    if key(current) + "/" != record["prefix"]:
        raise ValueError("同步期间构建身份已变更，请重试")
    if not offline:
        replace(home() / "programs" / key(source) / record["prefix"] / "build.json",
                dict(build=current, sha256=record["sha256"]))
    path = directory / name
    shutil.copyfile(cached, path)
    path.chmod(0o500)
    return path


def check(root, session, file, *output):
    subprocess.run([compile_program(root, "import", file.parent), file, session["assets_root"],
                    session["cooked_root"], *output], cwd=root, check=True)


def package(root, session, file, output, op):
    with op.stage("校验正式依赖图"):
        if output.exists():
            raise ValueError(f"输出已存在，请选择新目录 {output}")
        release_graph(root)
        output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        stage = Path(directory)
        data = {k: session[k] for k in ("schema", "project", "assets")}
        data["entry"] = "scene.scn.ron"
        with op.stage("构建导入程序并回放", done=0, total=2, unit="构建步骤"):
            check(root, session, file, stage / data["entry"])
        with op.stage("核验并复制成品"):
            cooked = stage / "cooked"
            cooked.mkdir()
            for asset in data["assets"]:
                fetch(session["cooked_root"], asset["path"], cooked / asset["path"],
                      asset["sha256"], asset["bytes"])
            (stage / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
        with op.stage("构建正式程序", done=1, total=2, unit="构建步骤"):
            shutil.copy2(compile_program(root, "desktop", file.parent), stage / program(root))
            op.event("running", done=2, total=2, unit="构建步骤")
        with op.stage("交付正式包"):
            stage.rename(output)
    return dict(output=str(output))


def required(name, item):
    if not item.get(name):
        raise ValueError(f"Missing STELLAVIUM_{name}")
    return item[name]


def cleanup(directory):
    if os.name == "nt":
        for path in directory.iterdir():
            if path.is_file():
                path.chmod(0o600)
    shutil.rmtree(directory)


def launch(item, op, action="preview", build="local", desktop=False, offline=False, expected=None):
    root = Path(item["root"])
    with locked(root):
        if desktop:
            with op.stage("离线继续，未拉取远端" if offline else "检查远端并快进"):
                sync(root, offline)
        with op.stage("核对项目与清单"):
            data = project_data(root, item.get("project"), expected)
            if desktop and (not item.get("COOKED") or item.get("mode") == "pull" and not item.get("SOURCE")):
                raise ValueError("请在项目菜单中绑定成品目录，拉取模式还需要指定来源和本地缓存")
            cache, source = asset_locations(required("COOKED", item),
                                            required("SOURCE", item) if item.get("mode") == "pull" else None)
            cooked = Path(cache)
            builds = required("BUILDS", item) if build == "prebuilt" else item.get("BUILDS")
            if builds and build != "local":
                builds = location(builds)
            if not source and not cooked.is_dir():
                raise ValueError(f"请检查成品挂载目录 {cooked}" if desktop else
                                 f"STELLAVIUM_COOKED: missing directory {cooked}")
            session = manifest(data, cooked)
        with op.stage("同步成品" if source else "绑定只读成品目录"):
            if source:
                count = pull(session, source, offline)
                op.event("running", done=count, unit="bytes")
            if offline:
                for row in session["assets"]:
                    path = Path(session["cooked_root"]) / row["path"]
                    if path.stat().st_size != row["bytes"] or sha256(path) != row["sha256"]:
                        raise ValueError(f"{row['id']}: bytes or sha256 mismatch")
        directory = Path(tempfile.mkdtemp())
        process = None
        try:
            file = directory / "session.json"
            file.write_text(json.dumps(session), encoding="utf-8")
            file.chmod(0o400)
            if action == "check":
                with op.stage("校验并回放"):
                    return check(root, session, file)
            if action == "export":
                return package(root, session, file, Path(required("OUTPUT", item)), op)
            record = None
            if build == "auto":
                with op.stage("核对预编译身份"):
                    record = probe_prebuilt(root, builds, offline)
                build = "prebuilt" if record["status"] == "match" else "local"
            if action == "editor":
                command = required("EDITOR", item)
            elif build == "prebuilt":
                with op.stage("下载并校验预编译程序"):
                    command = prebuilt(root, builds, directory, offline, record)
            else:
                with op.stage("本地快编", done=0, total=1, unit="构建步骤"):
                    if desktop and not shutil.which("cargo"):
                        raise ValueError("未找到匹配的预编译底座，请安装 Rust 或检查底座源")
                    command = compile_program(root, "dev", directory)
                    op.event("running", done=1, total=1, unit="构建步骤")
            op.step = "打开编辑器" if action == "editor" else "启动预览"
            op.event("running")
            env = dict(os.environ, STELLAVIUM_SESSION=str(file), JACKDAW_OPEN_PROJECT=str(root))
            process = subprocess.Popen([command], cwd=root, env=env)
        finally:
            if process is None:
                cleanup(directory)
    # Wait on the caller's worker, outside the project lock. A PID is only progress.
    try:
        op.event("running", pid=process.pid)
        code = process.wait()
        if not desktop:
            return code
        if code:
            raise ValueError(f"进程已退出，退出码 {code}")
        return dict(pid=process.pid, returncode=code)
    finally:
        cleanup(directory)
