"""Run a private local API alongside the native Windows desktop application."""

import argparse
import os
import socket
import subprocess
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from novel_factory.domain.errors import DomainError
from novel_factory.interfaces.bindings import (
    read_library_bindings,
    read_private_config,
    read_workspace_backup_binding,
    runtime_from_config,
)
from novel_factory.interfaces.http import create_app

DEFAULT_EXE = Path(__file__).resolve().parents[1] / "build" / "desktop-app" / "NovelFactory.exe"


def run(config, executable, library_bindings=None, *, backup_binding=None):
    if config["binding"].get("mode") != "author_desk":
        raise ValueError("A scoped author_desk binding is required")
    runtime = runtime_from_config(config, pool_size=8)
    try:
        binding = runtime.binding
        runtime.author_desk().read()
        with socket.create_server(("127.0.0.1", 0)) as listener:
            app = create_app(runtime.kernel, library_bindings=library_bindings,
                             workspace_backup_binding=backup_binding)
            server = uvicorn.Server(uvicorn.Config(
                app, log_level="warning", access_log=False, timeout_graceful_shutdown=5,
            ))
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, name="novel-factory-http")
            thread.start()
            try:
                deadline = monotonic() + 10
                while not server.started and thread.is_alive() and monotonic() < deadline:
                    sleep(0.03)
                if not server.started:
                    raise RuntimeError("The local API did not start")
                host, port = listener.getsockname()
                with subprocess.Popen(
                    [str(executable), "--server", f"http://{host}:{port}", "--work", binding.work_id,
                     "--branch", binding.branch_id, "--auth-stdin"],
                    stdin=subprocess.PIPE,
                ) as desktop:
                    desktop.stdin.write(config["token"].encode("utf-8"))
                    desktop.stdin.close()
                    return desktop.wait()
            finally:
                server.should_exit = True
                thread.join()
    finally:
        runtime.kernel.db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE)
    args = parser.parse_args()
    try:
        config = read_private_config(args.binding)
        library_config = os.environ.get("NF_LIBRARY_BINDINGS_FILE")
        library_bindings = read_library_bindings(library_config) if library_config else None
        backup_config = os.environ.get("NF_WORKSPACE_BACKUP_BINDING_FILE")
        backup_binding = read_workspace_backup_binding(backup_config) if backup_config else None
        return run(config, args.exe.resolve(strict=True), library_bindings, backup_binding=backup_binding)
    except (DomainError, SQLAlchemyError, OSError, RuntimeError, ValueError, KeyError):
        parser.exit(1, "Desktop startup failed. Check the private binding, executable, and migrated database.\n")


if __name__ == "__main__":
    raise SystemExit(main())
