"""A tiny process supervisor for the container.

``ROLE=all`` (default) runs gunicorn and one Celery worker with embedded beat; ``ROLE=web`` runs
only gunicorn; ``ROLE=worker`` only the worker. SIGTERM/SIGINT are forwarded to every child.
If any child exits on its own, the others are stopped and the supervisor exits with that
child's code, so the platform restarts the container. Uses only the standard library.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from types import FrameType

STOP_TIMEOUT = 25.0  # seconds before SIGKILL; gunicorn needs ≤ 10 s, a worker finishes its batch

COMMANDS: dict[str, list[str]] = {
    "web": ["gunicorn", "newsletter_site.wsgi:application", "-c", "newsletter_site/gunicorn_conf.py"],
    "worker": [
        "celery", "-A", "newsletter_site", "--quiet", "worker", "-B",
        "--pool", "solo", "--concurrency", "1",
        "--without-gossip", "--without-mingle", "--without-heartbeat",
        "--scheduler", "django_celery_beat.schedulers:DatabaseScheduler",
        "--loglevel", os.environ.get("LOG_LEVEL", "info").upper(),
    ],
}  # fmt: skip


def log(message: str, **fields: object) -> None:
    payload = {
        "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "level": "info",
        "logger": "supervisor",
        "message": message,
        **fields,
    }
    print(json.dumps(payload), flush=True)


def roles_for(role: str) -> list[str]:
    if role == "all":
        return ["web", "worker"]
    if role in COMMANDS:
        return [role]
    raise SystemExit(f"ROLE must be one of all, web, worker (got {role!r}).")


def main() -> int:
    role = os.environ.get("ROLE", "all").strip().lower() or "all"
    children: dict[str, subprocess.Popen[bytes]] = {}
    stopping = False

    def on_signal(signum: int, _frame: FrameType | None) -> None:
        nonlocal stopping
        if not stopping:
            log("shutdown requested", signal=signal.Signals(signum).name)
        stopping = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    for name in roles_for(role):
        env = os.environ | {"ROLE_PROCESS": name}
        children[name] = subprocess.Popen(COMMANDS[name], env=env)  # noqa: S603 - fixed argv
        log("started", process=name, pid=children[name].pid)

    exit_code = 0
    while not stopping:
        for name, child in children.items():
            code = child.poll()
            if code is not None:
                log("process exited, stopping the others", process=name, code=code)
                exit_code = code or 1
                stopping = True
                break
        else:
            time.sleep(0.5)

    for name, child in children.items():
        if child.poll() is None:
            child.send_signal(signal.SIGTERM)
            log("sent SIGTERM", process=name)
    deadline = time.monotonic() + STOP_TIMEOUT
    for name, child in children.items():
        try:
            child.wait(timeout=max(deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:
            log("did not stop in time, killing", process=name)
            child.kill()
            child.wait()
    log("all processes stopped", code=exit_code)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
