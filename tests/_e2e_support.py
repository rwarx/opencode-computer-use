"""Shared process lifecycle for opt-in manual desktop E2E scripts."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def mcp_server(overrides=None):
    env = os.environ.copy()
    src = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (src, env.get("PYTHONPATH", "")) if part
    )
    if overrides:
        env.update(overrides)
    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "opencode_computer_use"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=REPO_ROOT,
        text=True,
        bufsize=1,
        encoding="utf-8",
        env=env,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
