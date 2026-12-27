"""System Git, with scoped commits and create-only conflict snapshots."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from .assets import raw


class Conflict(ValueError):
    pass


class Offline(ValueError):
    pass


def git(root, *args, index=None, optional=False):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
               GIT_LITERAL_PATHSPECS="1", GCM_INTERACTIVE="never")
    if index:
        env["GIT_INDEX_FILE"] = index
    try:
        result = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=120,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise ValueError("请安装 Git 并重新检测") from exc
    except subprocess.TimeoutExpired as exc:
        raise Offline("连接超时，请检查网络与 Git 凭据") from exc
    if result.returncode:
        if optional:
            return ""
        raise ValueError("Git 操作失败，请检查仓库、外部凭据和权限。\n" +
                         result.stderr.decode(errors="replace").strip())
    return result.stdout.decode().rstrip("\n")


def remote_url(url):
    if not (url.startswith(("https://", "ssh://", "git@")) or Path(url).is_absolute()):
        raise ValueError("请提供 HTTPS、SSH 仓库地址或本地仓库的绝对路径")
    return url


def managed(name):
    path = Path(name)
    return not raw(path) and (
        name in (".gitignore", "Cargo.toml", "Cargo.lock", "jackdaw.toml", "build.rs",
                 "project/manifest.json", "vendor/sdk.json") or
        name.startswith("assets/") and name.endswith(".bsn") or
        name.startswith(("src/", "vendor/stellavium/")) and
        (name.endswith(".rs") or path.name == "Cargo.toml"))


def status(root, refresh=False):
    # -z keeps quoting, spaces and Unicode out of the parser. Never glob paths in commits.
    if git(root, "rev-parse", "--show-prefix"):
        raise ValueError("请选择 Git 仓库根目录")
    branch = git(root, "symbolic-ref", "--short", "-q", "HEAD", optional=True)
    remote = git(root, "config", "--get", f"branch.{branch}.remote", optional=True)
    merge = git(root, "config", "--get", f"branch.{branch}.merge", optional=True)
    head = git(root, "rev-parse", "--verify", "HEAD", optional=True)
    upstream = bool(head and remote and merge)
    remotes = git(root, "remote").splitlines()
    if not remote and len(remotes) == 1:
        remote = remotes[0]
    url = git(root, "remote", "get-url", "--push", remote) if remote else ""
    if refresh and upstream:
        try:
            git(root, "fetch", "--no-tags", "--", remote, merge)
        except ValueError as error:
            raise Offline(f"未能检查远端，未拉取更新。{error}") from error
    ahead = behind = 0
    if upstream:
        ahead, behind = map(int, git(root, "rev-list", "--left-right", "--count",
                                     "HEAD...@{u}").split())
    entries = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                  "--no-renames").split("\0")[:-1]
    changes = [line[3:] for line in entries if managed(line[3:])]
    unmerged = [line[3:] for line in entries if "U" in line[:2] or line[:2] in ("AA", "DD")]
    conflict = not branch or unmerged or behind and (ahead or entries)
    state = ("conflict" if conflict else "behind" if behind else "dirty" if entries else
             "ahead" if ahead else "latest" if upstream else "local")
    return dict(br=branch, remote=remote, git=url, upstream=merge.removeprefix("refs/heads/"),
                changes=changes, unmerged=unmerged, dirty=len(entries), n=behind, ahead=ahead,
                head=head, sync=state)


def sync(root, offline=False):
    state = status(root, not offline)
    if state["sync"] == "conflict":
        raise Conflict("分支已分叉、存在未合并文件或更新前有本地修改。请先处理冲突。")
    if state["n"] and not offline:
        git(root, "-c", "merge.autoStash=false", "merge", "--ff-only", "@{upstream}")
    return state


def snapshot(root, state, files, message):
    if not files:
        return state["head"]
    with tempfile.TemporaryDirectory() as temp:
        index = str(Path(temp) / "index")
        git(root, "read-tree", state["head"] or "--empty", index=index)
        git(root, "add", "-A", "--", *files, index=index)
        tree = git(root, "write-tree", index=index)
        parent = ["-p", state["head"]] if state["head"] else []
        return git(root, "commit-tree", tree, *parent, "-m", message)


def save_branch(root, remote, project, commit):
    base = f"hub/{project}-changes"
    if not git(root, "check-ref-format", "--branch", base, optional=True):
        base = f"hub/{hashlib.sha256(project.encode()).hexdigest()[:12]}-changes"
    number = 1
    while True:
        branch = base if number == 1 else f"{base}-{number}"
        ref = "refs/heads/" + branch
        number += 1
        if git(root, "show-ref", "--verify", ref, optional=True):
            continue
        existing = git(root, "ls-remote", "--heads", "--", remote, ref)
        if existing:
            continue
        try:
            # Empty expected oid is a compare-and-create, never an update.
            git(root, "push", f"--force-with-lease={ref}:", "--", remote, f"{commit}:{ref}")
        except ValueError:
            received = git(root, "ls-remote", "--heads", "--", remote, ref)
            if not received:
                raise
            if received.split()[0] != commit:
                continue
        return dict(branch=branch, commit=commit)


def publish(item, confirmed, files, message, separate=False):
    root = Path(item["root"])
    state = status(root)
    if state["unmerged"] or not state["br"]:
        raise ValueError("请先切回分支并处理未合并文件，不能提交冲突标记")
    remote = state["remote"]
    target = state["upstream"] or confirmed["target"]
    git(root, "check-ref-format", "--branch", target)
    if (state["br"] != confirmed["br"] or remote and state["git"] != confirmed["git"]
            or state["upstream"] != confirmed["upstream"]):
        raise ValueError("请核对仓库分支和推送目标")
    if not set(files) <= set(state["changes"]) or confirmed["head"] != state["head"]:
        raise ValueError("改动已变化，请重新确认文件")
    if files and not git(root, "var", "GIT_AUTHOR_IDENT", optional=True):
        raise ValueError("请先在 Git 客户端配置提交姓名与邮箱")
    if not remote:
        remote = "origin"
        git(root, "remote", "add", remote, remote_url(confirmed["git"]))
    if separate:
        commit = snapshot(root, state, files, message)
        return save_branch(root, remote, item["project"], commit)
    if state["sync"] == "conflict":
        raise Conflict("请先处理冲突")
    if files:
        git(root, "add", "-A", "--", *files)
        git(root, "commit", "--only", "-m", message, "--", *files)
    commit = git(root, "rev-parse", "HEAD")
    ref = "refs/heads/" + target
    # A failed connection may have lost the acknowledgement of a successful push.
    tip = git(root, "ls-remote", "--heads", "--", state["git"] or remote, ref).split()
    if not tip or tip[0] != commit:
        try:
            git(root, "push", "--", remote, f"{commit}:{ref}")
        except ValueError:
            if (state["upstream"] and status(root, True)["n"]) or (not state["upstream"] and tip):
                raise Conflict("远端已更新。本地提交已保留，可另存为分支。")
            raise
    if not state["upstream"]:
        git(root, "fetch", "--", remote, ref)
        git(root, "branch", "--set-upstream-to", remote + "/" + target, state["br"])
    return dict(commit=commit, branch=target)
