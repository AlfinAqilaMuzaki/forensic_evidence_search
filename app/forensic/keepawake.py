"""Cegah Windows masuk mode sleep selama proses panjang (ekstraksi ribuan file semalaman).

Hanya mencegah SLEEP otomatis (layar tetap boleh mati). Otomatis kembali normal saat
proses selesai/dihentikan atau aplikasi ditutup.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def _set(flags: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except Exception:  # noqa: BLE001
        return False


@contextmanager
def keep_awake():
    ok = _set(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    try:
        yield ok
    finally:
        _set(ES_CONTINUOUS)
