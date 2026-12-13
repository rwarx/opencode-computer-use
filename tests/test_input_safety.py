"""Input regressions: all native input, clipboard, coordinates and waits are mocked."""
import ctypes
import threading
import time
from unittest.mock import Mock

import pytest

from opencode_computer_use import keyboard, mouse, safety
from opencode_computer_use.coords import MonitorInfo


REAL_WAIT = getattr(safety, "wait", None)


@pytest.fixture(autouse=True)
def native(monkeypatch):
    safety.reset_stop()
    monkeypatch.setenv("COMPUTER_USE_OVERLAY_AUTO", "0")
    monkeypatch.setenv("COMPUTER_USE_ALLOW_KEYBOARD", "1")
    monkeypatch.setenv("COMPUTER_USE_ALLOW_MOUSE", "1")
    monkeypatch.setenv("COMPUTER_USE_SINGLE_MONITOR", "0")
    monkeypatch.setattr(mouse, "list_monitors", lambda: [MonitorInfo(0, "test", 0, 0, 100, 100, True, 1.0)], raising=False)
    events = []

    def send(_count, ptr, _size):
        obj = ptr._obj
        if obj.type == keyboard.INPUT_KEYBOARD:
            events.append(("key", obj.ki.wVk, obj.ki.wScan, obj.ki.dwFlags))
        else:
            events.append(("mouse", obj.mi.dwFlags))
        return 1

    user = Mock(SendInput=Mock(side_effect=send), VkKeyScanW=Mock(return_value=ord("V")),
                OpenClipboard=Mock(return_value=1), EmptyClipboard=Mock(return_value=1),
                SetClipboardData=Mock(return_value=0x123456789), CloseClipboard=Mock(return_value=1))
    kernel = Mock(GlobalAlloc=Mock(return_value=0x123456789),
                  GlobalLock=Mock(return_value=0x234567890), GlobalUnlock=Mock(return_value=0),
                  GlobalFree=Mock(return_value=0))
    monkeypatch.setattr(keyboard, "user32", user)
    monkeypatch.setattr(mouse, "user32", user)
    monkeypatch.setattr(keyboard, "kernel32", kernel)
    monkeypatch.setattr(ctypes, "memmove", Mock())
    monkeypatch.setattr(mouse, "to_absolute", lambda x, y, *args: (x, y))
    monkeypatch.setattr(mouse, "get_virtual_desktop", lambda: object())
    monkeypatch.setattr(mouse, "position", lambda: (1, 2))
    # Old code sleeps; fixed code uses safety.wait. Neither actually sleeps here.
    monkeypatch.setattr(time, "sleep", lambda _: None)
    monkeypatch.setattr(safety, "wait", lambda delay, kind: safety.check_input_allowed(kind), raising=False)
    cleanups = [getattr(module, "release_all", None) for module in (keyboard, mouse)]
    yield events, user, kernel
    # Restore successful native mocks before cleanup, including failure-path tests.
    user.SendInput.side_effect = send
    user.SendInput.return_value = 1
    for cleanup in cleanups:
        if cleanup:
            cleanup()
    assert not getattr(keyboard, "_held_keys", {})
    assert not getattr(mouse, "_held_buttons", {})
    safety.reset_stop()


def test_pointer_sized_clipboard_signatures():
    # Inspect the real declarations only: never invoke a native function here.
    for fn, args, result in [
        (ctypes.windll.kernel32.GlobalAlloc, [ctypes.wintypes.UINT, ctypes.c_size_t], ctypes.c_void_p),
        (ctypes.windll.kernel32.GlobalLock, [ctypes.c_void_p], ctypes.c_void_p),
        (ctypes.windll.kernel32.GlobalUnlock, [ctypes.c_void_p], ctypes.wintypes.BOOL),
        (ctypes.windll.kernel32.GlobalFree, [ctypes.c_void_p], ctypes.c_void_p),
        (ctypes.windll.user32.OpenClipboard, [ctypes.wintypes.HWND], ctypes.wintypes.BOOL),
        (ctypes.windll.user32.EmptyClipboard, [], ctypes.wintypes.BOOL),
        (ctypes.windll.user32.SetClipboardData, [ctypes.wintypes.UINT, ctypes.c_void_p], ctypes.c_void_p),
        (ctypes.windll.user32.CloseClipboard, [], ctypes.wintypes.BOOL),
        (ctypes.windll.user32.SendInput, [ctypes.wintypes.UINT, ctypes.c_void_p, ctypes.c_int], ctypes.wintypes.UINT),
        (ctypes.windll.user32.VkKeyScanW, [ctypes.wintypes.WCHAR], ctypes.c_short),
    ]:
        assert fn.argtypes == args
        assert fn.restype == result


@pytest.mark.parametrize("failure", ["GlobalAlloc", "GlobalLock", "OpenClipboard", "EmptyClipboard", "SetClipboardData"])
def test_clipboard_failure_frees_owned_memory(native, failure):
    events, user, kernel = native
    fn = getattr(kernel if failure.startswith("Global") else user, failure)
    fn.return_value = 0
    with pytest.raises(RuntimeError, match=failure):
        keyboard.type_text("hello", use_clipboard=True)
    assert not events
    if failure != "GlobalAlloc":
        kernel.GlobalFree.assert_called_once_with(0x123456789)
    if failure == "GlobalLock":
        ctypes.memmove.assert_not_called()
    if failure in ("EmptyClipboard", "SetClipboardData"):
        user.CloseClipboard.assert_called_once()


def test_clipboard_success_transfers_ownership(native):
    _, user, kernel = native
    keyboard.type_text("hello", use_clipboard=True)
    kernel.GlobalFree.assert_not_called()
    user.SetClipboardData.assert_called_once_with(keyboard.CF_UNICODETEXT, 0x123456789)


@pytest.mark.parametrize("action", [lambda: keyboard.press_key("ENTER"),
                                   lambda: keyboard.type_text("x"),
                                   lambda: keyboard.type_text("\n\t"),
                                   lambda: keyboard.type_text("paste", use_clipboard=True),
                                   lambda: keyboard.hotkey("CTRL", "V"),
                                   lambda: mouse.click_at(1, 2),
                                   lambda: mouse.drag(1, 2, 3, 4)])
def test_failure_during_held_input_releases(native, monkeypatch, action):
    events, _, _ = native

    def fail_when_held(*_):
        if any((e[0] == "key" and not e[3] & keyboard.KEYEVENTF_KEYUP)
               or (e[0] == "mouse" and e[1] & mouse.MOUSEEVENTF_LEFTDOWN) for e in events):
            raise RuntimeError("injected wait failure")

    monkeypatch.setattr(time, "sleep", fail_when_held)
    monkeypatch.setattr(safety, "wait", fail_when_held)
    with pytest.raises(RuntimeError, match="injected"):
        action()
    if events[-1][0] == "key":
        assert events[-1][3] & keyboard.KEYEVENTF_KEYUP
    else:
        assert events[-1][1] & mouse.MOUSEEVENTF_LEFTUP


def test_hotkey_failed_second_down_releases_first(native):
    events, user, _ = native
    send = user.SendInput.side_effect
    calls = 0

    def fail_second(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected send failure")
        return send(*args)

    user.SendInput.side_effect = fail_second
    with pytest.raises(RuntimeError, match="injected"):
        keyboard.hotkey("CTRL", "V")
    assert events[-1] == ("key", keyboard.VK_CONTROL, 0, keyboard.KEYEVENTF_KEYUP)


def test_emergency_stop_releases_only_tracked_input(native):
    events, _, _ = native
    keyboard.key_down("CTRL")
    mouse.button_down("right")
    safety.emergency_stop("test")
    assert ("key", keyboard.VK_CONTROL, 0, keyboard.KEYEVENTF_KEYUP) in events
    assert ("mouse", mouse.MOUSEEVENTF_RIGHTUP) in events
    count = len(events)
    keyboard.release_all()
    mouse.release_all()
    assert len(events) == count


def test_release_permitted_while_stopped_and_policy_disabled(native, monkeypatch):
    events, _, _ = native
    safety.emergency_stop("test")
    monkeypatch.setenv("COMPUTER_USE_ALLOW_KEYBOARD", "0")
    monkeypatch.setenv("COMPUTER_USE_ALLOW_MOUSE", "0")
    keyboard.key_up("CTRL")
    mouse.button_up("left")
    assert len(events) == 2


@pytest.mark.parametrize("kind", ["stop", "keyboard", "mouse"])
def test_low_level_send_checks_stop_and_policy(native, monkeypatch, kind):
    events, _, _ = native
    if kind == "stop":
        safety.emergency_stop("test")
    else:
        monkeypatch.setenv(f"COMPUTER_USE_ALLOW_{kind.upper()}", "0")
    actions = [lambda: keyboard._send_ki(13, 0, 0)] if kind == "keyboard" else [lambda: mouse._send(mouse.MOUSEEVENTF_MOVE)]
    if kind == "stop":
        actions.append(lambda: keyboard._send_ki(13, 0, 0))
    for action in actions:
        with pytest.raises(RuntimeError):
            action()
    assert not events


@pytest.mark.parametrize("action", [lambda: keyboard.type_text("abcdef"),
                                   lambda: mouse.drag(1, 2, 30, 40, steps=100),
                                   lambda: mouse.scroll_at(1, 2, 100)])
def test_running_operation_stops_before_next_event(native, action):
    events, user, _ = native
    send = user.SendInput.side_effect

    def stop_after_first(*args):
        result = send(*args)
        # Stop is set before the emergency cleanup takes the dispatch lock.
        safety._stop.set()
        return result

    user.SendInput.side_effect = stop_after_first
    with pytest.raises(RuntimeError, match="EMERGENCY STOP"):
        action()
    assert len(events) <= 2  # At most the first event and its cleanup release.
    if len(events) == 2:
        assert events[-1][0] == "key" and events[-1][3] & keyboard.KEYEVENTF_KEYUP


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), 1e20])
def test_invalid_intervals_rejected_before_input(native, value):
    events, _, _ = native
    with pytest.raises(ValueError):
        keyboard.type_text("x", interval=value)
    with pytest.raises(ValueError):
        mouse.drag(1, 2, 3, 4, step_delay=value)
    assert not events


def test_emergency_cleanup_continues_after_keyboard_failure(native, monkeypatch):
    calls = []
    monkeypatch.setattr(keyboard, "release_all", Mock(side_effect=RuntimeError("cleanup failed")), raising=False)
    monkeypatch.setattr(mouse, "release_all", lambda: calls.append("mouse"), raising=False)
    safety.emergency_stop("test")
    assert calls == ["mouse"]


def test_wait_uses_stop_event_and_rechecks_policy(native, monkeypatch):
    assert REAL_WAIT is not None
    monkeypatch.setattr(safety._stop, "wait", Mock(side_effect=lambda _: safety._stop.set() or True))
    with pytest.raises(RuntimeError, match="EMERGENCY STOP"):
        REAL_WAIT(10, "keyboard")
    safety._stop.wait.assert_called_once()


def test_hotkey_shifted_punctuation(native):
    events, user, _ = native
    user.VkKeyScanW.return_value = 0x100 | 0xBF  # '?' needs Shift + OEM_2.
    keyboard.hotkey("CTRL", "?")
    downs = [e[1] for e in events if e[0] == "key" and not e[3] & keyboard.KEYEVENTF_KEYUP]
    assert downs == [keyboard.VK_CONTROL, keyboard.VK_SHIFT, 0xBF]
    user.VkKeyScanW.assert_called_once_with("?")


@pytest.mark.parametrize("locked", [False, True])
@pytest.mark.parametrize("action", [lambda: mouse.button_down(), lambda: mouse.move_to(150, 2),
                                   lambda: mouse.click_at(150, 2), lambda: mouse.scroll_at(150, 2, 3)])
def test_outside_monitor_rejected_without_input(native, monkeypatch, locked, action):
    events, _, _ = native
    monkeypatch.setattr(mouse, "position", lambda: (150, 2))
    monkeypatch.setenv("COMPUTER_USE_SINGLE_MONITOR", str(int(locked)))
    monkeypatch.setenv("COMPUTER_USE_MONITOR", "0")
    if locked:
        monkeypatch.setattr(mouse, "list_monitors", lambda: [
            MonitorInfo(0, "locked", 0, 0, 100, 100, True, 1.0),
            MonitorInfo(1, "other", 100, 0, 100, 100, False, 1.0)])
    with pytest.raises(ValueError, match="outside"):
        action()
    assert not events


def test_release_does_not_query_or_reposition_cursor(native, monkeypatch):
    events, _, _ = native
    monkeypatch.setattr(mouse, "position", Mock(side_effect=AssertionError("must not query cursor")))
    mouse.button_up()
    assert events == [("mouse", mouse.MOUSEEVENTF_LEFTUP)]


def test_dispatch_lock_is_reentrant_and_shared(native):
    lock = getattr(safety, "dispatch_lock", None)
    assert lock is not None
    with lock:
        keyboard.key_down("CTRL")
        mouse.button_down("left")
        assert lock.acquire(blocking=False)
        lock.release()


def test_emergency_stop_interrupts_an_active_wait(native, monkeypatch):
    assert REAL_WAIT is not None
    monkeypatch.setattr(safety, "wait", REAL_WAIT)
    entered = threading.Event()
    finished = threading.Event()
    errors = []
    original = safety._stop.wait

    def signal_wait(delay):
        entered.set()
        return original(delay)

    monkeypatch.setattr(safety._stop, "wait", signal_wait)

    def type_slowly():
        try:
            keyboard.type_text("abc", interval=10)
        except RuntimeError as exc:
            errors.append(str(exc))
        finally:
            finished.set()

    worker = threading.Thread(target=type_slowly, daemon=True)
    worker.start()
    try:
        assert entered.wait(1)
        safety.emergency_stop("thread test")
        assert finished.wait(1)
        assert errors and "EMERGENCY STOP" in errors[0]
    finally:
        safety._stop.set()
        worker.join(timeout=1)
