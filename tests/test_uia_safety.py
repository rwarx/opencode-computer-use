"""Mocked UIA regressions: never scan the desktop or send real input."""
import builtins
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from opencode_computer_use import safety, uia
from opencode_computer_use.coords import MonitorInfo


def rect(left=10, top=20, right=50, bottom=60):
    return SimpleNamespace(left=left, top=top, right=right, bottom=bottom)


class PatternError(Exception):
    def __init__(self, hresult):
        self.hresult = hresult
        super().__init__("mock COM failure")


@pytest.fixture
def env(monkeypatch):
    import opencode_computer_use as package

    monkeypatch.setenv("COMPUTER_USE_OVERLAY_AUTO", "0")
    monkeypatch.setenv("COMPUTER_USE_ALLOW_MOUSE", "1")
    monkeypatch.setenv("COMPUTER_USE_SINGLE_MONITOR", "1")
    monkeypatch.setenv("COMPUTER_USE_MONITOR", "0")
    safety.reset_stop()
    overlay = ModuleType("opencode_computer_use.overlay")
    overlay.touch = Mock()
    mouse = ModuleType("opencode_computer_use.mouse")
    mouse.click_at = Mock()
    monitors = ModuleType("opencode_computer_use.monitors")
    monitor = MonitorInfo(0, "locked", 0, 0, 100, 100, True, 1.0)
    monitors.list_monitors = Mock(return_value=[monitor])
    monitors.get_monitor = Mock(return_value=monitor)
    windows = ModuleType("opencode_computer_use.windows_mgr")
    windows.user32 = SimpleNamespace(GetForegroundWindow=Mock(return_value=42))
    for name, module in [("overlay", overlay), ("mouse", mouse),
                         ("monitors", monitors), ("windows_mgr", windows)]:
        monkeypatch.setitem(sys.modules, f"opencode_computer_use.{name}", module)
        monkeypatch.setattr(package, name, module, raising=False)
    interface = object()
    generated = ModuleType("comtypes.gen.UIAutomationClient")
    generated.IUIAutomationInvokePattern = interface
    comtypes = ModuleType("comtypes")
    gen = ModuleType("comtypes.gen")
    comtypes.gen = gen
    gen.UIAutomationClient = generated
    for name, module in [("comtypes", comtypes), ("comtypes.gen", gen),
                         ("comtypes.gen.UIAutomationClient", generated)]:
        monkeypatch.setitem(sys.modules, name, module)
    pattern = SimpleNamespace(Invoke=Mock())
    unknown = SimpleNamespace(QueryInterface=Mock(return_value=pattern))
    element = SimpleNamespace(CurrentName="Save", CurrentControlType=50000,
                              CurrentBoundingRectangle=rect(), CurrentIsEnabled=True,
                              CurrentIsOffscreen=False,
                              GetCurrentPattern=Mock(return_value=unknown))
    walker = SimpleNamespace(GetFirstChildElement=Mock(return_value=None))
    automation = SimpleNamespace(ElementFromHandle=Mock(return_value=element),
                                 GetRootElement=Mock(return_value=element),
                                 CreateTrueCondition=Mock(return_value=object()),
                                 CreateTreeWalker=Mock(return_value=walker))
    monkeypatch.setattr(uia, "_get_uia", Mock(return_value=automation))
    yield SimpleNamespace(element=element, pattern=pattern, unknown=unknown,
                          interface=interface, automation=automation, mouse=mouse,
                          windows=windows, monitor=monitor)
    safety.reset_stop()


@pytest.mark.parametrize("fallback", [False, True])
def test_final_validation_and_action_share_dispatch_lock(env, monkeypatch, fallback):
    from contextlib import contextmanager

    locked = []

    @contextmanager
    def tracked_lock():
        locked.append(True)
        try:
            yield
        finally:
            locked.pop()

    monkeypatch.setattr(uia, "dispatch_lock", tracked_lock())
    original_check = uia._checked_target_center
    checks_under_lock = []

    def checked(element):
        checks_under_lock.append(bool(locked))
        return original_check(element)

    def action(*_args):
        assert locked, "action must be serialized with emergency stop"
        assert checks_under_lock[-1], "final validation must hold the same lock"

    monkeypatch.setattr(uia, "_checked_target_center", checked)
    if fallback:
        env.element.GetCurrentPattern.return_value = None
        env.mouse.click_at.side_effect = action
    else:
        env.pattern.Invoke.side_effect = action
    uia.invoke_element("Save")
    assert checks_under_lock[-1]


def test_invoke_queries_typed_interface(env):
    assert uia.invoke_element("Save") == {"invoked": True, "method": "InvokePattern"}
    env.unknown.QueryInterface.assert_called_once_with(env.interface)
    env.pattern.Invoke.assert_called_once_with()
    env.mouse.click_at.assert_not_called()


def test_initializes_uia_before_generated_interface_import(env, monkeypatch):
    original = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name == "comtypes.gen.UIAutomationClient":
            assert uia._get_uia.called, "generated interface imported before initialization"
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    uia.invoke_element("Save")


@pytest.mark.parametrize("bounds", [rect(110, 10, 130, 30), rect(-10, 10, 30, 30),
                                    rect(90, 10, 110, 30)])
def test_invoke_rejects_any_target_extending_outside_locked_monitor(env, bounds):
    env.element.CurrentBoundingRectangle = bounds
    with pytest.raises(ValueError, match="monitor"):
        uia.invoke_element("Save")
    env.element.GetCurrentPattern.assert_not_called()
    env.mouse.click_at.assert_not_called()


@pytest.mark.parametrize("attribute,value", [
    ("CurrentIsEnabled", False), ("CurrentIsOffscreen", True),
    ("CurrentBoundingRectangle", rect(10, 10, 10, 30)),
    ("CurrentBoundingRectangle", rect(20, 10, 10, 30)),
    ("CurrentBoundingRectangle", rect(10, 20, 30, 10)),
    ("CurrentBoundingRectangle", rect(float("nan"), 10, 30, 30)),
    ("CurrentBoundingRectangle", rect(10, 10, float("inf"), 30)),
])
def test_invalid_target_cannot_invoke_or_click(env, attribute, value):
    setattr(env.element, attribute, value)
    with pytest.raises(ValueError):
        uia.invoke_element("Save")
    env.element.GetCurrentPattern.assert_not_called()
    env.mouse.click_at.assert_not_called()


@pytest.mark.parametrize("blocked", ["stop", "policy"])
def test_input_gate_prevents_all_invocation(env, monkeypatch, blocked):
    if blocked == "stop":
        safety.emergency_stop("test")
    else:
        monkeypatch.setenv("COMPUTER_USE_ALLOW_MOUSE", "0")
    with pytest.raises(RuntimeError):
        uia.invoke_element("Save")
    env.element.GetCurrentPattern.assert_not_called()
    env.mouse.click_at.assert_not_called()


@pytest.mark.parametrize("mutation", ["stop", "policy", "offscreen", "disabled", "moved"])
def test_safety_rechecked_after_pattern_query(env, monkeypatch, mutation):
    def query(interface):
        if mutation == "stop":
            safety.emergency_stop("during lookup")
        elif mutation == "policy":
            monkeypatch.setenv("COMPUTER_USE_ALLOW_MOUSE", "0")
        elif mutation == "offscreen":
            env.element.CurrentIsOffscreen = True
        elif mutation == "disabled":
            env.element.CurrentIsEnabled = False
        else:
            env.element.CurrentBoundingRectangle = rect(110, 10, 130, 30)
        return env.pattern

    env.unknown.QueryInterface.side_effect = query
    with pytest.raises((ValueError, RuntimeError)):
        uia.invoke_element("Save")
    env.pattern.Invoke.assert_not_called()
    env.mouse.click_at.assert_not_called()


@pytest.mark.parametrize("hresult", [-2147220988, 0x80040204])
def test_unsupported_pattern_falls_back_to_center(env, hresult):
    env.element.GetCurrentPattern.side_effect = PatternError(hresult)
    result = uia.invoke_element("Save")
    assert result == {"invoked": True, "method": "click-fallback", "x": 30, "y": 40}
    env.mouse.click_at.assert_called_once_with(30, 40)


def test_null_pattern_falls_back(env):
    env.element.GetCurrentPattern.return_value = None
    assert uia.invoke_element("Save")["method"] == "click-fallback"
    env.mouse.click_at.assert_called_once_with(30, 40)


@pytest.mark.parametrize("stage", ["get", "query", "invoke"])
def test_actual_pattern_failure_never_falls_back(env, stage):
    method = {"get": env.element.GetCurrentPattern, "query": env.unknown.QueryInterface,
              "invoke": env.pattern.Invoke}[stage]
    method.side_effect = RuntimeError("provider failed")
    with pytest.raises(RuntimeError, match="provider failed"):
        uia.invoke_element("Save")
    env.mouse.click_at.assert_not_called()


def test_invoke_not_supported_error_is_not_retried_as_click(env):
    env.pattern.Invoke.side_effect = PatternError(0x80040204)
    with pytest.raises(PatternError):
        uia.invoke_element("Save")
    env.mouse.click_at.assert_not_called()


@pytest.mark.parametrize("mutation", ["stop", "policy", "offscreen", "disabled", "moved"])
def test_fallback_rechecks_safety_after_pattern_lookup(env, monkeypatch, mutation):
    def unsupported(pattern_id):
        if mutation == "stop":
            safety.emergency_stop("during pattern retrieval")
        elif mutation == "policy":
            monkeypatch.setenv("COMPUTER_USE_ALLOW_MOUSE", "0")
        elif mutation == "offscreen":
            env.element.CurrentIsOffscreen = True
        elif mutation == "disabled":
            env.element.CurrentIsEnabled = False
        else:
            env.element.CurrentBoundingRectangle = rect(110, 10, 130, 30)
        raise PatternError(0x80040204)

    env.element.GetCurrentPattern.side_effect = unsupported
    with pytest.raises((ValueError, RuntimeError)):
        uia.invoke_element("Save")
    env.mouse.click_at.assert_not_called()


@pytest.mark.parametrize("api", ["ui_tree", "find_element", "invoke_element"])
@pytest.mark.parametrize("hwnd", [None, 77])
def test_all_entry_points_use_foreground_or_explicit_window(env, api, hwnd):
    kwargs = {"hwnd": hwnd}
    if api != "ui_tree":
        kwargs["name"] = "Save"
    getattr(uia, api)(**kwargs)
    env.automation.ElementFromHandle.assert_called_once_with(42 if hwnd is None else 77)
    env.automation.GetRootElement.assert_not_called()


@pytest.mark.parametrize("api", ["ui_tree", "find_element", "invoke_element"])
def test_missing_foreground_does_not_scan_desktop(env, api):
    env.windows.user32.GetForegroundWindow.return_value = 0
    kwargs = {} if api == "ui_tree" else {"name": "Save"}
    with pytest.raises(RuntimeError, match="foreground"):
        getattr(uia, api)(**kwargs)
    env.automation.GetRootElement.assert_not_called()


@pytest.mark.parametrize("api", ["find_element", "invoke_element"])
@pytest.mark.parametrize("selector", [{"name": "Save", "control_type": "Buton"},
                                      {"name": "Save", "control_type": " "},
                                      {"name": " "}, {}])
def test_invalid_selector_is_rejected_before_search(env, api, selector):
    with pytest.raises(ValueError):
        getattr(uia, api)(**selector)
    env.automation.ElementFromHandle.assert_not_called()
    env.automation.GetRootElement.assert_not_called()


@pytest.mark.parametrize("api", ["find_element", "invoke_element"])
def test_type_only_selector_is_still_supported(env, api):
    assert getattr(uia, api)(control_type=" Button ")


def test_dead_incorrect_control_type_map_removed():
    assert not hasattr(uia, "CONTROL_TYPE_NAMES")
