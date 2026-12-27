"""The sole GUI dependency boundary."""
import json
import os
from pathlib import Path
import subprocess
import sys

from tools.hub.bridge import Bridge
from tools.launch.core import projects


def main():
    import webview

    if getattr(sys, "frozen", False):
        resources = Path(sys._MEIPASS) / "resources"
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        else:
            os.environ["LD_LIBRARY_PATH"] = os.getenv("LD_LIBRARY_PATH_ORIG", "")
    else:
        resources = Path(__file__).parent
    for key in list(os.environ):
        if key.startswith("STELLAVIUM_"):
            del os.environ[key]

    class Desktop(Bridge):
        def pick(self, editor=False):
            kind = webview.FileDialog.OPEN if editor else webview.FileDialog.FOLDER
            paths = window.create_file_dialog(kind)
            if paths:
                if editor:
                    projects.settings(paths[0])
                return paths[0]

        def files(self):
            return window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True)

        def detect(self):
            return projects.settings("")["editor"]

    def emit(event):
        window.evaluate_js(f"window.progress({json.dumps(event)})")

    api = Desktop(resources, emit)
    window = webview.create_window("Stellavium Hub", js_api=api, width=1320, height=800,
                                   min_size=(720, 520), background_color="#1b1d22",
                                   html=(resources / "index.html").read_text("utf-8"))

    def loaded():
        def drop(event):
            files = event["dataTransfer"]["files"]
            paths = [f.get("pywebviewFullPath") for f in files]
            window.evaluate_js(f"window.dropped({json.dumps(paths)})")
        window.dom.get_element("#hub").events.drop += drop

    window.events.loaded += loaded
    webview.start(gui="edgechromium" if os.name == "nt" else "gtk")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        text = f"无法启动 Stellavium Hub，请检查系统运行库。\n{error}"
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text + "\n请安装 Microsoft Edge WebView2。", "Hub", 16)
        else:
            subprocess.run(["zenity", "--error", "--no-markup", "--text",
                            text + "\n请安装 GTK 3 和 WebKitGTK 4.1。"])
        raise
