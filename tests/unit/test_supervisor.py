"""Runs the real supervisor with stand-in commands and checks signal handling and exit codes."""

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def start(commands: dict[str, list[str]], role: str = "all") -> subprocess.Popen[str]:
    code = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, {str(ROOT)!r})
        import supervise
        supervise.COMMANDS = {commands!r}
        supervise.STOP_TIMEOUT = 5
        sys.exit(supervise.main())
        """
    )
    return subprocess.Popen(
        [sys.executable, "-c", code],
        env=os.environ | {"ROLE": role},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_sigterm_stops_both_and_exits_zero():
    proc = start({"web": ["sleep", "30"], "worker": ["sleep", "30"]})
    time.sleep(1)
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0
    assert out.count('"started"') == 2
    assert "all processes stopped" in out


def test_child_crash_stops_the_other_and_propagates_code():
    proc = start({"web": ["sleep", "30"], "worker": ["sh", "-c", "exit 3"]})
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 3
    assert '"process": "worker"' in out
    assert "sent SIGTERM" in out


def test_role_web_runs_only_web():
    proc = start({"web": ["sh", "-c", "exit 0"], "worker": ["sleep", "30"]}, role="web")
    out, _ = proc.communicate(timeout=10)
    assert out.count('"started"') == 1
    assert proc.returncode == 1  # an unexpected exit is always a failure


def test_invalid_role():
    proc = start({"web": ["true"], "worker": ["true"]}, role="bogus")
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode != 0
    assert "ROLE must be one of" in out
