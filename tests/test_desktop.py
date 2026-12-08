import asyncio
import os
from http.client import HTTPConnection
from pathlib import Path
import socket
from subprocess import TimeoutExpired
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

import httpx

import desktop
from server.host import HOST, ShutdownRequested, Supervisor, local_server, reserve_socket, run_generation
from server.main import CAMPAIGN, app, exclusive_server


class DesktopTests(unittest.TestCase):
    def test_occupied_port_selects_another_owned_loopback_port(self):
        with reserve_socket(0) as occupied:
            port = occupied.getsockname()[1]
            with self.assertRaises(OSError):
                reserve_socket(port)
            with reserve_socket(port, fallback=True) as listener:
                address, chosen_port = listener.getsockname()
                self.assertEqual(address, "127.0.0.1")
                self.assertNotEqual(chosen_port, port)
                with self.assertRaises(OSError), socket.socket() as challenger:
                    challenger.bind((address, chosen_port))

    def test_generation_event_loop_supports_async_subprocesses(self):
        async def serve(server, *, sockets):
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-c", "print('ready')", stdout=asyncio.subprocess.PIPE,
            )
            stdout, _ = await child.communicate()
            self.assertEqual(child.returncode, 0)
            self.assertEqual(stdout.strip(), b"ready")
            server.started = True
            server.lifespan = MagicMock(shutdown_failed=False)

        with (
            patch.object(app.state, "managed_exit", create=True),
            patch("server.host.signal.signal"),
            patch("uvicorn.Server.serve", new=serve),
        ):
            run_generation(reserve_socket(0), MagicMock())

    def test_server_restarts_on_same_port_and_releases_lock_when_window_owner_exits(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            "TRPG_DATA_ROOT": directory, "TRPG_MODE": "mock", "TRPG_DB_PATH": "",
        }):
            database = Path(directory) / "campaigns" / CAMPAIGN / "studio.mock.sqlite3"
            with local_server(0) as (url, check_server), httpx.Client(base_url=url, trust_env=False) as client:
                check_server()
                with self.assertRaises(RuntimeError), exclusive_server(database):
                    self.fail("The running server should own the database lock.")

                initial = client.get("/api/app/status").json()["generation"]
                campaign = {"id": "harbor", "name": "Test harbor"}
                self.assertEqual(client.post("/api/library/campaigns", json=campaign).status_code, 201)
                result = client.post("/api/campaigns/switch", json={"id": campaign["id"]})
                self.assertEqual(result.status_code, 200, result.text)
                response = client.post("/api/app/restart", json={}, headers={"Origin": url.rstrip("/")})
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json(), {"generation": initial, "action": "restart"})
                deadline = monotonic() + 10
                while monotonic() < deadline:
                    check_server()
                    try:
                        status = client.get("/api/app/status", timeout=0.4).json()
                    except httpx.TransportError:
                        continue
                    if status["generation"] != initial:
                        self.assertIsNone(status["action"])
                        break
                    sleep(0.05)
                else:
                    self.fail("The replacement server did not come up on the same port.")
                self.assertEqual(client.get("/api/state").json()["campaign"]["id"], campaign["id"])
                database = Path(directory) / "campaigns" / campaign["id"] / "studio.mock.sqlite3"
                with self.assertRaises(RuntimeError), exclusive_server(database):
                    self.fail("The replacement server should own the database lock.")

            with exclusive_server(database):
                port = urlsplit(url).port
                connection = HTTPConnection(HOST, port, timeout=1)
                try:
                    with self.assertRaises(OSError):
                        connection.request("GET", "/api/state")
                finally:
                    connection.close()

    def test_desktop_shutdown_closes_the_launcher_without_reopening_the_window(self):
        server = MagicMock()
        check_server = MagicMock(side_effect=ShutdownRequested)
        server.return_value.__enter__.return_value = ("http://127.0.0.1:8765/", check_server)
        with (
            patch.object(desktop.sys, "platform", "win32"),
            patch.object(desktop, "local_server", server),
            patch.object(desktop, "open_desktop", side_effect=lambda url, check, browser: check()) as window,
        ):
            self.assertEqual(desktop.main([]), 0)
        window.assert_called_once()
        server.return_value.__exit__.assert_called_once()

    def test_webview_exits_gracefully_when_the_server_requests_shutdown(self):
        process = MagicMock()
        process.__enter__.return_value = process
        process.poll.return_value = None

        def ready_process(command, **kwargs):
            Path(command[-1]).touch()
            return process

        def wait_for_close(timeout):
            self.assertEqual(timeout, 5)
            ready = Path(launch.call_args.args[0][-1])
            self.assertTrue(ready.with_name("close").exists())
            process.poll.return_value = 0

        process.wait.side_effect = wait_for_close
        with (
            patch("importlib.util.find_spec", return_value=True),
            patch.object(desktop.subprocess, "Popen", side_effect=ready_process) as launch,
            patch.object(desktop.subprocess, "CREATE_NO_WINDOW", 0, create=True),
            self.assertRaises(ShutdownRequested),
        ):
            desktop.try_webview("http://127.0.0.1:8765/", MagicMock(side_effect=ShutdownRequested))
        process.terminate.assert_not_called()

    def test_webview_watcher_destroys_requested_windows_and_exits_on_manual_close(self):
        for manual in (False, True):
            with self.subTest(manual=manual), TemporaryDirectory() as directory:
                ready = Path(directory) / "ready"
                webview = MagicMock(settings={})
                guilib = MagicMock()
                guilib.initialize.return_value.renderer = "edgechromium"
                window = webview.create_window.return_value
                window.native.Invoke.side_effect = lambda callback: callback()
                loaded_event = window.events.loaded
                closed_event = window.events.closed

                def start(watch, **kwargs):
                    loaded_event.__iadd__.call_args.args[0]()
                    self.assertTrue(ready.exists())
                    if manual:
                        closed_event.__iadd__.call_args.args[0]()
                    else:
                        ready.with_name("close").touch()
                    watch()

                webview.start.side_effect = start
                system = MagicMock(Action=lambda callback: callback)
                with patch.dict(sys.modules, {"webview": webview, "webview.guilib": guilib, "System": system}):
                    desktop.run_webview("http://127.0.0.1:8765/", ready)
                self.assertIs(webview.create_window.call_args.kwargs["text_select"], True)
                self.assertIs(window.native.webview.CoreWebView2.Settings.AreDefaultContextMenusEnabled, True)
                window.show.assert_called_once_with()
                self.assertEqual(window.destroy.call_count, 0 if manual else 1)

    def test_browser_window_stays_open_while_supervisor_restarts_on_its_reserved_port(self):
        listener = MagicMock()
        listener.getsockname.return_value = (HOST, 8765)
        events = []
        supervisor = Supervisor(8765, lambda: events.append("build"))
        old = supervisor.process = MagicMock(exitcode=None)
        supervisor.control = MagicMock()
        supervisor.control.recv.return_value = "restart"
        replacement = MagicMock(exitcode=None)

        def start(next_listener):
            self.assertEqual(old.exitcode, 0)
            old.close.assert_called_once()
            self.assertIs(next_listener, listener)
            events.append(("start", supervisor.port))
            supervisor.process = replacement

        browser = MagicMock(pid=123)
        browser.poll.return_value = None
        browser.wait.side_effect = [TimeoutExpired("edge", 2), 0]

        def advance(_):
            if old.exitcode is None:
                self.assertEqual(events, [])
                old.exitcode = 0

        url = "http://127.0.0.1:8765/"
        owned_socket = MagicMock()
        owned_socket.__enter__.return_value = listener
        with (
            patch.object(supervisor, "start", side_effect=start),
            patch("server.host.reserve_restart_socket", return_value=owned_socket) as reserve,
            patch.object(desktop.subprocess, "Popen", return_value=browser) as launch,
            patch.object(desktop, "browser_window_handles", side_effect=[{7}, {7}, set(), set(), set(), set()]),
            patch.object(desktop, "sleep", side_effect=advance),
        ):
            self.assertTrue(desktop.try_browser("edge.exe", url, supervisor.check))
        launch.assert_called_once()
        reserve.assert_called_once_with(8765)
        self.assertIn(f"--app={url}", launch.call_args.args[0])
        self.assertEqual(events, ["build", ("start", 8765)])

    def test_failed_native_window_uses_browser_in_preference_order(self):
        check_server = MagicMock()
        with (
            patch.object(desktop, "try_webview", return_value=False) as webview,
            patch.object(desktop, "browser_paths", return_value=["edge", "chrome"]),
            patch.object(desktop, "try_browser", side_effect=[False, True]) as browser,
        ):
            desktop.open_desktop("http://127.0.0.1:8765/", check_server, browser_only=False)
        webview.assert_called_once_with("http://127.0.0.1:8765/", check_server)
        self.assertEqual([call.args[0] for call in browser.call_args_list], ["edge", "chrome"])

    def test_browser_window_uses_isolated_profile_and_exits_when_window_closes(self):
        process = MagicMock(pid=123)
        process.poll.return_value = None
        process.wait.side_effect = [TimeoutExpired("edge", 2), 0]
        check_server = MagicMock()
        with (
            patch.object(desktop.subprocess, "Popen", return_value=process) as launch,
            patch.object(desktop, "browser_window_handles", side_effect=[{7}, {7}, set(), set(), set(), set()]),
            patch.object(desktop, "sleep"),
        ):
            self.assertTrue(desktop.try_browser("edge.exe", "http://127.0.0.1:8765/", check_server))

        command = launch.call_args.args[0]
        profile = next(flag.split("=", 1)[1] for flag in command if flag.startswith("--user-data-dir="))
        self.assertIn("--app=http://127.0.0.1:8765/", command)
        self.assertIn("--disable-background-mode", command)
        self.assertIn("--window-size=1440,920", command)
        self.assertFalse(Path(profile).exists())
        process.terminate.assert_called_once_with()
        self.assertEqual([call.kwargs["timeout"] for call in process.wait.call_args_list], [2, 5])
