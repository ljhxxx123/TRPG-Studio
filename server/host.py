"""Run one loopback server at a time, reloading application code on restart."""

import argparse
import asyncio
from contextlib import contextmanager, nullcontext, suppress
import errno
from http.client import HTTPConnection, HTTPException
from multiprocessing import get_context
from pathlib import Path
import signal
import socket
import subprocess
import sys
from time import monotonic, sleep


HOST = "127.0.0.1"
DEFAULT_PORT = 8765
ROOT = Path(__file__).resolve().parents[1]


class ShutdownRequested(Exception):
    """The running application requested an orderly exit."""


def rebuild_frontend():
    if sys.platform != "win32":
        return
    script = ROOT / "build_frontend.ps1"
    try:
        subprocess.run([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script),
        ], cwd=ROOT, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"Could not build the frontend before restarting: {exc}") from exc


def port_occupied(exc):
    return exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) in (10013, 10048)


def reserve_socket(port, *, fallback=False):
    listener = socket.socket()
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((HOST, port))
        except OSError as exc:
            if not (fallback and port_occupied(exc)):
                raise
            listener.bind((HOST, 0))
        listener.listen()
        return listener
    except BaseException:
        listener.close()
        raise


def reserve_restart_socket(port):
    deadline = monotonic() + 5
    while True:
        try:
            return reserve_socket(port)
        except OSError as exc:
            if not port_occupied(exc) or monotonic() >= deadline:
                raise RuntimeError(f"Could not reclaim port {port} after restarting: {exc}") from exc
            sleep(0.1)


def wait_for_state(port, check_server, timeout=30):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        check_server()
        connection = HTTPConnection(HOST, port, timeout=0.5)
        try:
            connection.request("GET", "/api/app/status")
            with connection.getresponse() as response:
                if response.status == 200:
                    return
        except (OSError, HTTPException):
            pass
        finally:
            connection.close()
        sleep(0.1)
    raise RuntimeError("Timed out waiting for the local server.")


def run_generation(listener, control):
    import uvicorn

    from .main import app

    # The supervisor owns Ctrl+C and forwards it to this generation over the pipe.
    signal.signal(signal.SIGINT, signal.SIG_IGN)

    class ManagedServer(uvicorn.Server):
        def capture_signals(self):
            return nullcontext()

        async def on_tick(self, counter):
            if control.poll():
                with suppress(EOFError, OSError):
                    control.recv()
                self.should_exit = True
            return await super().on_tick(counter)

    server = ManagedServer(uvicorn.Config(
        app, host=HOST, port=listener.getsockname()[1], lifespan="on",
        timeout_graceful_shutdown=5, access_log=False, proxy_headers=False,
    ))

    def request_exit(action):
        try:
            control.send(action)
        finally:
            server.should_exit = True

    app.state.managed_exit = request_exit
    with listener, control:
        asyncio.run(server.serve(sockets=[listener]))
        if not server.started or server.lifespan.shutdown_failed:
            raise SystemExit(1)


class Supervisor:
    def __init__(self, port, before_restart=None):
        self.port = port
        self.before_restart = before_restart
        self.context = get_context("spawn")
        self.process = None
        self.control = None

    def start(self, listener):
        control, child = self.context.Pipe()
        process = self.context.Process(target=run_generation, args=(listener, child))
        try:
            with child, listener:
                process.start()
        except BaseException:
            control.close()
            raise
        self.control = control
        self.process = process
        wait_for_state(self.port, self.require_running)

    def require_running(self):
        if self.process.exitcode is not None:
            raise RuntimeError(f"The local server stopped (exit code {self.process.exitcode}).")

    def check(self):
        if self.process.exitcode is None:
            return
        if self.process.exitcode != 0:
            self.require_running()
        action = None
        with suppress(EOFError):
            if self.control.poll():
                action = self.control.recv()
        if action == "restart":
            self.clear()
            # Windows IOCP cannot register the old generation's socket on a
            # new loop, so bind a fresh socket on the same port.
            with reserve_restart_socket(self.port) as listener:
                if self.before_restart:
                    self.before_restart()
                self.start(listener)
        elif action == "shutdown":
            raise ShutdownRequested
        else:
            raise RuntimeError("The local server exited unexpectedly.")

    def clear(self):
        self.control.close()
        self.process.close()
        self.control = self.process = None

    def stop(self):
        if self.process is None:
            return
        if self.process.is_alive():
            with suppress(OSError):
                self.control.send("shutdown")
            self.process.join(timeout=15)
            if self.process.is_alive():
                self.process.kill()
                self.process.join()
        self.clear()


@contextmanager
def local_server(port, *, fallback=False, before_restart=None):
    with reserve_socket(port, fallback=fallback) as listener:
        supervisor = Supervisor(listener.getsockname()[1], before_restart)
        try:
            supervisor.start(listener)
            yield f"http://{HOST}:{supervisor.port}/", supervisor.check
        finally:
            supervisor.stop()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    try:
        with local_server(args.port, before_restart=rebuild_frontend) as (url, check_server):
            print(f"TRPG Studio: {url}", flush=True)
            while True:
                check_server()
                sleep(0.2)
    except (KeyboardInterrupt, ShutdownRequested):
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"TRPG Studio: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
