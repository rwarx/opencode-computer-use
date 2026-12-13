"""Acceptance E2E: Notepad Hello World via MCP (criterion #34).

Opens Notepad with Win+R, types Latin + Cyrillic, saves to a unique temporary
file, verifies file content, screenshots, closes Notepad, and cleans up.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading

from _e2e_support import mcp_server

_n = [10]


def send(obj):
    p.stdin.write(json.dumps(obj) + "\n")
    p.stdin.flush()


def read_one(timeout_s=60):
    out = []

    def _rd():
        try:
            out.append(p.stdout.readline())
        except Exception as e:
            out.append("EXC:" + str(e))

    t = threading.Thread(target=_rd, daemon=True)
    t.start()
    t.join(timeout_s)
    if not out or out[0] in ("", None):
        raise RuntimeError("no response from server")
    return json.loads(out[0])


def call(name, args, show=160):
    _n[0] += 1
    send({"jsonrpc": "2.0", "id": _n[0], "method": "tools/call",
          "params": {"name": name, "arguments": args}})
    r = read_one()
    if "error" in r:
        raise RuntimeError(f"{name}: {r['error']}")
    cs = r["result"]["content"]
    txt = " | ".join(c.get("text", "")[:show] for c in cs if c["type"] == "text")
    nimg = sum(1 for c in cs if c["type"] == "image")
    print(f"[{name}] images={nimg} :: {txt[:220]}", flush=True)
    return r


with TemporaryDirectory(prefix="opencode-notepad-e2e-") as temporary_dir:
    TARGET = str(Path(temporary_dir) / "opencode_computer_use_test.txt")
    with mcp_server() as p:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                         "clientInfo": {"name": "e2e", "version": "1"}}})
        read_one()
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        call("computer_hotkey", {"keys": ["WIN", "R"], "screenshot_after": False})
        call("computer_wait", {"seconds": 0.8})
        call("computer_type", {"text": "notepad", "screenshot_after": False})
        call("computer_key", {"key": "ENTER"})
        call("computer_wait_for_window", {"title": "Notepad", "timeout": 15})
        call("computer_type", {"text": "Hello from OpenCode! \u041f\u0440\u0438\u0432\u0435\u0442 \u043c\u0438\u0440! ",
                                "screenshot_after": False})
        call("computer_hotkey", {"keys": ["CTRL", "S"], "screenshot_after": False})
        call("computer_wait", {"seconds": 1.0})
        call("computer_type", {"text": TARGET, "screenshot_after": False})
        call("computer_key", {"key": "ENTER"})
        call("computer_wait", {"seconds": 1.0})

        target = Path(TARGET)
        assert target.exists(), "save failed: file not found"
        content = target.read_text(encoding="utf-8-sig")
        print("FILE CONTENT:", repr(content[:80]), flush=True)
        assert "Hello from OpenCode" in content, "typed text mismatch"

        call("computer_screenshot", {"monitor": 1, "scale": 0.5})
        call("computer_hotkey", {"keys": ["ALT", "F4"], "screenshot_after": False})
        call("computer_wait", {"seconds": 0.8})
        print("NOTEPAD E2E: PASS", flush=True)
