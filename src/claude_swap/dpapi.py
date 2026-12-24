"""Encrypt a secret for the signed-in Windows user (DPAPI).

Windows derives the key from the user's own login, so a copy of the file is of
no use to another user or on another machine. It does not keep the secret from
other programs the same user runs.
"""

from __future__ import annotations

import sys

# Fail instead of showing a dialog.
_UI_FORBIDDEN = 0x1


def supported() -> bool:
    return sys.platform == "win32"


def protect(data: bytes) -> bytes:
    """Raises OSError when Windows refuses."""
    return _call("CryptProtectData", data)


def unprotect(data: bytes) -> bytes:
    """Raises OSError when ``data`` was not protected by this user here."""
    return _call("CryptUnprotectData", data)


def _call(function: str, data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [
            ("size", wintypes.DWORD),
            ("data", ctypes.POINTER(ctypes.c_char)),
        ]

    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), function)
    # Both functions take: input, description, extra entropy, reserved,
    # prompt, flags, output. Only the first and the last two are used.
    call.argtypes = [
        ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob),
    ]
    call.restype = wintypes.BOOL
    local_free = ctypes.WinDLL("kernel32").LocalFree
    local_free.argtypes = [ctypes.c_void_p]
    local_free.restype = ctypes.c_void_p

    source = Blob(len(data), ctypes.create_string_buffer(data, len(data)))
    result = Blob()
    if not call(
        ctypes.byref(source), None, None, None, None, _UI_FORBIDDEN,
        ctypes.byref(result),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        local_free(result.data)
