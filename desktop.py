"""Run TRPG Studio with a local server owned by one desktop window."""

import argparse
from contextlib import suppress
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep

from server.host import DEFAULT_PORT, ShutdownRequested, local_server, rebuild_frontend

ROOT = Path(__file__).resolve().parent


def run_webview(url, ready_file):
    import webview
    from webview.guilib import initialize

    webview.settings["ALLOW_DOWNLOADS"] = True
    if initialize("edgechromium").renderer != "edgechromium":
        raise RuntimeError("Microsoft Edge WebView2 is unavailable.")
    window = webview.create_window(
        "TRPG Studio", url, width=1440, height=920, min_size=(960, 640), hidden=True, text_select=True,
    )
    closed = Event()

    def enable_copy_menu():
        # WebView2 settings must be accessed on the WinForms UI thread.
        window.native.webview.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True

    def on_loaded():
        if not ready_file.exists():
            from System import Action

            window.native.Invoke(Action(enable_copy_menu))
            ready_file.touch()
            window.show()

    def wait_for_close():
        close_file = ready_file.with_name("close")
        while not closed.wait(0.2):
            if close_file.exists():
                window.destroy()
                return

    window.events.loaded += on_loaded
    window.events.closed += closed.set
    webview.start(wait_for_close, gui="edgechromium")


def stop_process(process):
    if process.poll() is None:
        with suppress(ProcessLookupError):
            process.terminate()
        process.wait(timeout=5)


def wait_for_window(process, ready, check_server, timeout=15):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        check_server()
        if ready():
            return True
        if process.poll() is not None:
            break
        sleep(0.1)
    return False


def try_webview(url, check_server):
    from importlib.util import find_spec

    if find_spec("webview") is None:
        return False
    with TemporaryDirectory(prefix="trpg-webview-") as session:
        ready_file = Path(session) / "ready"
        try:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "desktop.py"), "--webview", url, str(ready_file)],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError:
            return False
        with process:
            try:
                if not wait_for_window(process, ready_file.exists, check_server):
                    return False
                while process.poll() is None:
                    check_server()
                    sleep(0.2)
                return True
            finally:
                if process.poll() is None and ready_file.exists():
                    with suppress(OSError, subprocess.TimeoutExpired):
                        ready_file.with_name("close").touch()
                        process.wait(timeout=5)
                stop_process(process)


def browser_paths():
    folders = [os.environ.get(key) for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for executable, directory in (("msedge.exe", "Microsoft/Edge"), ("chrome.exe", "Google/Chrome")):
        installed = next((path for folder in folders if folder
                          and (path := Path(folder) / directory / "Application" / executable).is_file()), None)
        if browser := installed or shutil.which(executable):
            yield str(browser)


def browser_window_handles(pid):
    """Find app windows owned by Chromium's dedicated browser process."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    windows = set()

    @callback_type
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(wintypes.HWND(hwnd)):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wintypes.HWND(hwnd), name, len(name))
            if name.value == "Chrome_WidgetWin_1":
                windows.add(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return windows


def try_browser(browser, url, check_server):
    with TemporaryDirectory(prefix="trpg-browser-", ignore_cleanup_errors=True) as profile:
        try:
            process = subprocess.Popen([
                browser, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                "--disable-background-mode", "--window-size=1440,920", f"--app={url}",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return False
        with process:
            try:
                def has_window():
                    return bool(browser_window_handles(process.pid))

                if not wait_for_window(process, has_window, check_server):
                    return False
                # Chromium may briefly hide or replace the window while opening it.
                missing_polls = 0
                while process.poll() is None and missing_polls < 4:
                    check_server()
                    missing_polls = 0 if has_window() else missing_polls + 1
                    sleep(0.2)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=2)
                return True
            finally:
                stop_process(process)


def open_desktop(url, check_server, browser_only):
    if not browser_only:
        if try_webview(url, check_server):
            return
        print("WebView2 could not launch. Trying an Edge or Chrome app window.", flush=True)
    for browser in browser_paths():
        if try_browser(browser, url, check_server):
            return
    raise RuntimeError("Could not open a desktop window. Install Edge or Chrome, or run launch.ps1.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--browser", action="store_true", help="Use an Edge or Chrome app window.")
    parser.add_argument("--webview", nargs=2, metavar=("URL", "READY_FILE"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    if sys.platform != "win32":
        parser.error("The desktop launcher requires Windows.")
    try:
        if args.webview:
            url, ready_file = args.webview
            run_webview(url, Path(ready_file))
            return 0
        with local_server(args.port, fallback=True, before_restart=rebuild_frontend) as (url, check_server):
            print(f"TRPG Studio: {url}", flush=True)
            open_desktop(url, check_server, args.browser)
    except (KeyboardInterrupt, ShutdownRequested):
        return 0
    except Exception as exc:
        print(f"TRPG Studio: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
