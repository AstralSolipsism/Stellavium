"""Native window adapters. pywebview calls public methods on worker threads."""
import os
import platform
import subprocess
import sys

from tools.launch.core import projects, runtime, workspace
from tools.launch.core.store import home, load


class Bridge:
    def __init__(self, resources, notify=None):
        self._resources = resources
        self._version = load(resources / "template.json", {}).get("revision", "开发版")[:8]
        self._notify = notify
        self._path = home() / "projects.json"
        self._outputs = {}

    def snapshot(self, refresh=False):
        data = projects.registry(self._path)
        rows = []
        tools = workspace.tools()
        for name, item in data["projects"].items():
            info = workspace.inspect(item, refresh)
            rows.append(dict(info, name=name, id=name, pid=item["project"], path=item["root"],
                             src=item.get("mode", "mount"), builds=item.get("BUILDS", ""),
                             cooked=item.get("SOURCE" if item.get("mode") == "pull" else "COOKED", ""),
                             cache=item.get("COOKED", "")))
        return dict(projects=rows, cur=data.get("current"), env=tools, jd=tools["editor"],
                    folder=str(home()), version=self._version,
                    system=platform.system() + " " + platform.machine())

    def add(self, mode, directory, name, url, sources):
        return projects.add(self._path, self._resources, mode, directory, name, url, sources)

    def run(self, name, target, action, options):
        item = projects.selected(self._path, name)
        if item["root"] != target:
            raise ValueError("项目登记已更改，请刷新")
        terminal = {}

        def send(event):
            if event.get("terminal"):
                terminal.update(event)
            elif self._notify:
                self._notify(dict(event, action=action))

        op = runtime.Operation(target, send)
        try:
            result = op.execute(workspace.perform, op, self._path, name, item, action, options)
        except Exception:
            if not terminal:
                raise
        else:
            if action == "export":
                self._outputs[op.operation_id] = result["output"]
        return terminal

    def browse(self, name, operation_id=None):
        folder = (self._outputs[operation_id] if operation_id
                  else projects.selected(self._path, name)["root"])
        if os.name == "nt":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])
