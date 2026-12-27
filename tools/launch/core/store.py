"""Machine-local files. Serialize the complete read/modify/replace operation."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile

from tools.ci.build import key


def home():
    if os.name == "nt":
        base = Path(os.environ["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
    return base / "Stellavium"


@contextmanager
def locked(path):
    # Separate inode from the replaced file. The OS releases it even on a crash.
    folder = home() / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / key(os.path.normcase(path.resolve()))).open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def load(path, default):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def replace(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        new = Path(directory) / "new.json"
        new.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        new.replace(path)
