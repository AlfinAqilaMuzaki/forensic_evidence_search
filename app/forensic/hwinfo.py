"""Deteksi hardware & penyetelan otomatis kecepatan.

Aplikasi menyesuaikan diri dengan komputer yang dipakai:
- CPU lebih banyak core  -> OCR foto dijalankan di beberapa proses paralel
- RAM lebih besar        -> jumlah proses paralel boleh lebih banyak (± 1,3 GB per proses)
- GPU NVIDIA             -> transkrip suara (Whisper) memakai GPU (berkali lipat lebih cepat);
                            OCR & foto mirip memakai GPU bila PyTorch versi CUDA terpasang
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from . import fconfig

OCR_RAM_PER_WORKER_GB = 1.3   # RAM yang dipakai satu proses OCR (model + gambar)
OCR_MAX_WORKERS = 8


def add_gpu_dll_dirs() -> list[str]:
    """Daftarkan folder DLL CUDA (paket GPU di folder aplikasi / CUDA Toolkit) agar ditemukan."""
    cands = [fconfig.APP_DIR / "gpu", fconfig.BASE_DIR / "gpu"]
    cuda_path = os.environ.get("CUDA_PATH")
    if cuda_path:
        cands.append(Path(cuda_path) / "bin")
    added = []
    for d in cands:
        if d.is_dir() and any(d.glob("cublas*.dll")):
            try:
                os.add_dll_directory(str(d))
            except (OSError, AttributeError):
                pass
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            added.append(str(d))
    return added


@dataclass
class HwProfile:
    cpu_logical: int
    cpu_physical: int
    ram_gb: float
    ram_avail_gb: float
    gpu_name: str
    gpu_mem_gb: float
    torch_cuda: bool          # OCR/CLIP bisa di GPU (PyTorch CUDA)
    whisper_cuda: bool        # transkrip bisa di GPU (CTranslate2 + cuBLAS/cuDNN)
    ocr_workers: int
    ocr_threads: int
    whisper_device: str
    whisper_compute: str
    whisper_threads: int
    io_threads: int

    def describe(self) -> str:
        gpu = self.gpu_name or "tidak ada GPU NVIDIA"
        uses = []
        if self.whisper_cuda:
            uses.append("transkrip")
        if self.torch_cuda:
            uses.append("OCR")
        gpu_use = f" (dipakai: {', '.join(uses)})" if uses else (" (tidak dipakai — pasang Paket GPU)" if self.gpu_name else "")
        ocr = "GPU" if self.torch_cuda else f"{self.ocr_workers} proses paralel"
        return (f"CPU {self.cpu_physical} core / {self.cpu_logical} thread • RAM {self.ram_gb:.0f} GB • "
                f"GPU: {gpu}{gpu_use} • OCR: {ocr} • Transkrip: {self.whisper_device.upper()}")


def _gpu_info() -> tuple[str, float]:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=8,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = out.stdout.strip().splitlines()[0]
        name, mem = [x.strip() for x in line.split(",")]
        return name, float(mem) / 1024
    except Exception:  # noqa: BLE001
        return "", 0.0


def _whisper_cuda_ok() -> bool:
    """CTranslate2 melihat GPU *dan* DLL cuBLAS/cuDNN dapat dimuat."""
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() < 1:
            return False
        import ctypes

        for dll in ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn_ops64_9.dll"):
            ctypes.WinDLL(dll)
        return True
    except Exception:  # noqa: BLE001
        return False


@lru_cache(maxsize=1)
def detect() -> HwProfile:
    add_gpu_dll_dirs()
    cpu_l = os.cpu_count() or 4
    try:
        import psutil

        cpu_p = psutil.cpu_count(logical=False) or max(1, cpu_l // 2)
        vm = psutil.virtual_memory()
        ram, avail = vm.total / 2**30, vm.available / 2**30
    except Exception:  # noqa: BLE001
        cpu_p, ram, avail = max(1, cpu_l // 2), 8.0, 4.0
    try:
        import torch

        torch_cuda = bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        torch_cuda = False
    gpu_name, gpu_mem = _gpu_info()
    wcuda = _whisper_cuda_ok() if gpu_name else False

    # OCR paralel: dibatasi core fisik dan RAM yang tersedia
    if torch_cuda:
        workers, threads = 1, max(1, cpu_l // 2)
    else:
        by_cpu = max(1, cpu_p // 2)
        by_ram = max(1, int((avail - 2.0) / OCR_RAM_PER_WORKER_GB))
        workers = max(1, min(by_cpu, by_ram, OCR_MAX_WORKERS))
        # Terukur (6 core/12 thread): 3 proses x 2 thread = 1,5x lebih cepat dari 1 proses x 6 thread;
        # thread ekstra (hyper-threading) per proses justru memperlambat -> pakai core fisik / proses.
        threads = max(1, cpu_p // workers)
    return HwProfile(
        cpu_logical=cpu_l, cpu_physical=cpu_p, ram_gb=ram, ram_avail_gb=avail,
        gpu_name=gpu_name, gpu_mem_gb=gpu_mem, torch_cuda=torch_cuda, whisper_cuda=wcuda,
        ocr_workers=workers, ocr_threads=threads,
        whisper_device="cuda" if wcuda else "cpu",
        whisper_compute=("int8_float16" if wcuda else "int8"),
        whisper_threads=max(1, cpu_l if not wcuda else cpu_l // 2),
        io_threads=max(2, min(8, cpu_l)),
    )


def current() -> HwProfile:
    """Profil terkini: CPU/GPU dari cache, RAM bebas & jumlah proses OCR dihitung ulang sekarang."""
    from dataclasses import replace

    hw = detect()
    try:
        import psutil

        avail = psutil.virtual_memory().available / 2**30
    except Exception:  # noqa: BLE001
        return hw
    if hw.torch_cuda:
        return replace(hw, ram_avail_gb=avail)
    by_ram = max(1, int((avail - 2.0) / OCR_RAM_PER_WORKER_GB))
    workers = max(1, min(max(1, hw.cpu_physical // 2), by_ram, OCR_MAX_WORKERS))
    return replace(hw, ram_avail_gb=avail, ocr_workers=workers, ocr_threads=max(1, hw.cpu_physical // workers))


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


_ = Optional
