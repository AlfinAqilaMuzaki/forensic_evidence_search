"""Validasi fitur percepatan: hash paralel, deteksi duplikat (transparan), lewati ikon kecil,
OCR foto paralel, dan transkrip GPU/CPU otomatis.

    python tests/validate_speed.py <folder_bukti> <folder_hasil>

Dataset contoh: folder bukti standar + salinan file dengan nama lain (mis. media WhatsApp
yang diteruskan), ikon 32x32, dan >= 8 foto agar OCR paralel aktif.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.forensic.hwinfo import detect  # noqa: E402
from app.forensic.pipeline import CaseProcessor, ExtractOptions  # noqa: E402
from app.forensic.search import TextSearcher  # noqa: E402
from app.forensic.store import CaseStore  # noqa: E402


def main() -> int:
    ev, ws = sys.argv[1], sys.argv[2]
    hw = detect()
    print("MESIN:", hw.describe())
    before = {str(p): (p.stat().st_size, p.stat().st_mtime) for p in Path(ev).rglob("*") if p.is_file()}
    store = CaseStore(ws)
    store.init_workspace(ev)
    logs = []
    t0 = time.time()
    st = CaseProcessor(store, ev).run(ExtractOptions(whisper_model="small"), logs.append,
                                      lambda a, b, c: None, lambda: False)
    dt = time.time() - t0
    for ln in logs:
        if any(k in ln for k in ("Fase", "paralel", "Whisper", "DUPLIKAT", "Mesin")):
            print("  log:", ln[:150])
    print(f"\nselesai {dt:.0f} dtk: diproses={st.processed} duplikat={st.duplicates} dilewati={st.skipped} "
          f"error={st.errors}")
    rows = list(store.conn.execute("SELECT name, status, dup_of, error FROM files ORDER BY path"))
    dups = [r for r in rows if r[1] == "duplicate"]
    skips = [r for r in rows if r[1] == "skipped"]
    for r in dups + skips:
        print(f"  {r[1]:9s} {r[0]:34s} {(r[3] or '')[:95]}")

    hits = TextSearcher(ws).search("hay tolong lakukan penyerangan itu", "fuzzy", 80)
    group = {"screenshot_chat.png", "IMG-20261112-WA0001.png", "IMG-20261113-WA0099.png"}
    shot = [h for h in hits if h.name in group]
    print(f"  foto dipakai: {shot[0].name if shot else '-'} | duplikat: {shot[0].duplicates if shot else '-'}")
    checks = {
        "4 file duplikat terdeteksi (2 foto WA, 1 voice note, 1 docx)": st.duplicates == 4 and len(dups) == 4,
        "duplikat diberi keterangan file yang DIPAKAI": all("dipakai untuk ekstraksi" in (r[3] or "") for r in dups),
        "3 ikon 32px dilewati dengan alasan": st.skipped == 3 and all("terlalu kecil" in (r[3] or "") for r in skips),
        "hasil pencarian menampilkan 2 lokasi duplikat foto": bool(shot) and len(shot[0].duplicates or []) == 2,
        "file DIPAKAI = yang paling lama (asli), bukan salinan": bool(shot) and shot[0].name == "screenshot_chat.png",
        "catatan_07.jpg (OCR paralel) ditemukan": any(h.name == "catatan_07.jpg" for h in hits),
        "tidak ada error": st.errors == 0,
        "folder bukti tidak berubah":
            before == {str(p): (p.stat().st_size, p.stat().st_mtime) for p in Path(ev).rglob("*") if p.is_file()},
    }
    if hw.ocr_workers > 1:
        checks["OCR paralel dipakai"] = any("OCR foto paralel" in ln for ln in logs)
    ok = True
    print()
    for k, v in checks.items():
        print(f"  [{'OK' if v else 'GAGAL'}] {k}")
        ok &= bool(v)
    print("\nHASIL:", "LULUS" if ok else "GAGAL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
