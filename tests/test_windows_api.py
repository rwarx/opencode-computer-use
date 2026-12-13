"""Inspect pointer-sized WinAPI declarations without calling native APIs."""
import ctypes
from ctypes import wintypes

from opencode_computer_use import windows_mgr


def test_window_handle_functions_have_pointer_sized_signatures():
    for name in ("GetForegroundWindow",):
        assert getattr(windows_mgr.user32, name).restype == wintypes.HWND
    for name in ("IsWindow", "IsWindowVisible", "SetForegroundWindow"):
        fn = getattr(windows_mgr.user32, name)
        assert fn.argtypes == [wintypes.HWND]
        assert fn.restype == wintypes.BOOL


def test_process_functions_have_pointer_sized_signatures():
    kernel = windows_mgr.kernel32
    assert kernel.OpenProcess.restype == wintypes.HANDLE
    assert kernel.CloseHandle.argtypes == [wintypes.HANDLE]
    assert kernel.QueryFullProcessImageNameW.argtypes == [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
