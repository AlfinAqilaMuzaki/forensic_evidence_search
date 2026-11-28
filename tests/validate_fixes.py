"""Validasi perbaikan hasil code review v2.5.x (skenario nyata).

    python tests/validate_fixes.py <folder_kerja_kosong>

Butuh dataset WhatsApp uji (tests/make_whatsapp_dataset.py) - dibuat otomatis.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.forensic.pipeline import CaseProcessor, ExtractOptions  # noqa: E402
from app.forensic.search import TextSearcher  # noqa: E402
from app.forensic.store import CaseStore  # noqa: E402

results = []


def check(name, cond):
    results.append(bool(cond))
    print(f"  [{'OK' if cond else 'GAGAL'}] {name}", flush=True)


def run(ev, ws, **kw):
    st = CaseStore(ws)
    st.init_workspace(str(ev))
    logs = []
    r = CaseProcessor(st, str(ev)).run(ExtractOptions(whisper_model="small", **kw), logs.append,
                                       lambda a, b, c: None, lambda: False)
    return st, r, logs


def lock_file(path: str):
    """Buka file tanpa izin berbagi (dwShareMode=0) seperti aplikasi lain yang menguncinya."""
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(path, 0x80000000, 0, None, 3, 0x80, None)
    return h


def main() -> int:
    root = Path(sys.argv[1])
    if root.exists():
        shutil.rmtree(root, onerror=lambda f, p, e: (os.chmod(p, 0o666), f(p)))
    ev = root / "bukti"
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import make_whatsapp_dataset as mw
    mw.main(ev)
    vn = ev / "WhatsApp/Media/WhatsApp Voice Notes/202611/PTT-20261112-WA0003.opus"
    # salinan voice note dengan NAMA LAIN dan waktu modifikasi LEBIH LAMA -> dialah yang dipakai
    old_copy = ev / "rekaman_lama.opus"
    shutil.copy2(vn, old_copy)
    t_old = time.time() - 86400 * 30
    os.utime(old_copy, (t_old, t_old))
    # ikon kecil + file yang akan dikunci
    from PIL import Image
    (ev / "ikon").mkdir()
    Image.new("RGB", (40, 40), (200, 50, 50)).save(ev / "ikon" / "kecil.png")
    locked = ev / "terkunci.txt"
    locked.write_text("dokumen yang sedang dibuka aplikasi lain", encoding="utf-8")

    print("A. file terkunci saat hash")
    h = lock_file(str(locked))
    try:
        st, r, logs = run(ev, root / "ws")
    finally:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
    row = st.conn.execute("SELECT status, error FROM files WHERE name='terkunci.txt'").fetchone()
    check("file terkunci berstatus GAGAL dengan pesan jelas", row and row[0] == "error" and "hash" in (row[1] or ""))
    check("ringkasan menghitung gagal (bukan 0)", r.errors >= 1)
    check("log menampilkan [ERROR] untuk file terkunci", any("[ERROR]" in l and "terkunci.txt" in l for l in logs))

    print("D. konteks chat lewat duplikat bernama lain")
    hits = TextSearcher(root / "ws").search("tolong lakukan penyerangan itu", "fuzzy", 80)
    vh = [x for x in hits if x.name in ("rekaman_lama.opus", "PTT-20261112-WA0003.opus")]
    check("file DIPAKAI = salinan tertua (rekaman_lama.opus)", vh and vh[0].name == "rekaman_lama.opus")
    check("voice note tetap terhubung ke chat lewat nama duplikatnya", vh and vh[0].context and "Chat:" in vh[0].context)

    print("C. opsi 'lewati gambar kecil' dimatikan pada run berikutnya")
    st.close()
    st, r, logs = run(ev, root / "ws", skip_small=False)
    row = st.conn.execute("SELECT status FROM files WHERE name='kecil.png'").fetchone()
    check("ikon yang tadinya DILEWATI kini diproses", row and row[0] == "done")

    print("B. file asli hilang -> duplikatnya diproses pada run yang sama")
    st.close()
    shutil.move(str(old_copy), str(root / "dipindah.opus"))
    st, r, logs = run(ev, root / "ws")
    row = st.conn.execute("SELECT status, n_segments FROM files WHERE name='PTT-20261112-WA0003.opus'").fetchone()
    check("duplikat diproses sendiri (status SELESAI, ada teks)", row and row[0] == "done" and (row[1] or 0) > 0)

    print("E. riwayat menghitung duplikat/dilewati sebagai sudah ditangani")
    from app.ui import history
    import app.workspace as wsmod  # noqa: F401
    info = history._read(root / "ws", False)
    total_handled = st.conn.execute(
        "SELECT COUNT(*) FROM files WHERE status IN ('done','duplicate','skipped')").fetchone()[0]
    check("kolom Selesai di RIWAYAT = done + duplikat + dilewati", info and info.n_done == total_handled)
    st.close()

    ok = all(results)
    print("\nHASIL:", "LULUS" if ok else "GAGAL", f"({sum(results)}/{len(results)})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
