"""Proses pekerja OCR paralel (dipakai pipeline untuk ribuan foto).

Setiap proses memuat model OCR satu kali, lalu memproses banyak foto. Jumlah proses
dan thread per proses ditentukan otomatis dari CPU & RAM komputer (hwinfo.detect).
Pekerja tidak pernah menulis ke database/folder bukti: hanya membaca foto dan
mengembalikan teks ke proses utama.
"""
from __future__ import annotations

import os
import traceback

_ENG = None


def init_worker(threads: int) -> None:
    global _ENG
    if os.environ.get("CFES_TEST_SIMULATE_POOL_CRASH") == "1":  # hanya untuk tes otomatis fallback
        os._exit(3)
    os.environ["OMP_NUM_THREADS"] = str(threads)
    try:
        import torch

        torch.set_num_threads(threads)
    except Exception:  # noqa: BLE001
        pass
    from .extractors import Engines

    _ENG = Engines()
    _ENG.ocr_reader()


def ocr_image_task(file_id: int, path: str, min_side: int) -> dict:
    """Kembalikan {file_id, segs, skip, error} untuk satu foto."""
    from .extractors import extract_image, image_too_small

    try:
        reason = image_too_small(path, min_side)
        if reason:
            return {"file_id": file_id, "segs": [], "skip": reason, "error": None}
        return {"file_id": file_id, "segs": extract_image(path, _ENG), "skip": None, "error": None}
    except Exception as exc:  # noqa: BLE001
        return {"file_id": file_id, "segs": [], "skip": None,
                "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-1500:]}
