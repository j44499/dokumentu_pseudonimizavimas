"""The masking app: `python -m maskapp`. A program window (pywebview: the system's own web view, WebKit on macOS,
Edge WebView2 on Windows) showing the local page in static/; no web server, no network port.
"""
import sys
from pathlib import Path

PAGE = Path(__file__).resolve().parent / "static" / "index.html"


class Dialogs:
    """The system's file dialogs, for the Api."""

    def __init__(self, window):
        self.w = window

    def _dialog(self, kind, **kw):
        import webview
        return self.w.create_file_dialog(getattr(webview.FileDialog, kind), **kw)

    def open_files(self, kinds):
        return list(self._dialog("OPEN", allow_multiple=True, file_types=(f"Dokumentai ({kinds})",)) or [])

    def open_file(self, kinds):
        r = self._dialog("OPEN", file_types=(f"Failai ({kinds})",))
        return r[0] if r else None

    def choose_folder(self):
        r = self._dialog("FOLDER")
        return r[0] if r else None

    def save_file(self, name):
        ext = Path(name).suffix.lower()
        kinds = {".docx": "Word dokumentas", ".txt": "Tekstas"}
        types = (f"{kinds.get(ext, 'Failas')} (*{ext})",) if ext else ()
        r = self._dialog("SAVE", save_filename=name, file_types=types)
        return (r[0] if isinstance(r, (list, tuple)) else r) or None


def watch_drops(window, api):
    """Files dropped on the window: pywebview gives their full paths to Python only (not to the page). On the Atkurti
    tab they are restored, elsewhere masked."""
    from webview.dom import DOMEventHandler

    def dropped(event):
        paths = [f.get("pywebviewFullPath") for f in event.get("dataTransfer", {}).get("files", [])]
        paths = [p for p in paths if p]
        if not paths:
            return
        if window.evaluate_js("S.view") == "unmask":  # on the Atkurti tab: files to restore
            api.restore_files(paths)
            window.evaluate_js("window.restoredAdded && window.restoredAdded()")
        else:
            api.add_files(paths)
            window.evaluate_js("window.filesAdded && window.filesAdded()")

    def ignore(event):
        pass

    window.dom.document.events.dragover += DOMEventHandler(ignore, prevent_default=True)
    window.dom.document.events.drop += DOMEventHandler(dropped, prevent_default=True, stop_propagation=True)


APP_ID = "easy8.Dokumentpseudonimizavimas"  # Windows: the taskbar groups the window as this program, not as Python


def main():
    import webview
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    from maskapp.api import Api
    api = Api()
    window = webview.create_window("Dokumentų pseudonimizavimas", url=PAGE.as_uri(), js_api=api, width=1280, height=820,
                                   min_size=(900, 600), text_select=True)
    api._dialogs = Dialogs(window)
    window.events.loaded += lambda: watch_drops(window, api)
    webview.start(http_server=False, private_mode=True, icon=str(PAGE.parent / "app.ico"))


if __name__ == "__main__":
    main()
