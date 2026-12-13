"""Keep automated tests on this checkout and desktop interaction opt-in."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["COMPUTER_USE_OVERLAY_AUTO"] = "0"


def pytest_addoption(parser):
    parser.addoption("--run-desktop", action="store_true", default=False,
                     help="Run Windows desktop protocol tests (captures screen and shows overlay)")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-desktop") and sys.platform == "win32":
        return
    skip = pytest.mark.skip(reason="Windows desktop tests require --run-desktop")
    for item in items:
        if item.path.name == "test_mcp_protocol.py":
            item.add_marker(skip)
