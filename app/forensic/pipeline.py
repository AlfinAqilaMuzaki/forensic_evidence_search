"""Pipeline kasus: scan folder bukti -> hash (SHA-256 + MD5) -> ekstraksi teks
per jenis file -> simpan segmen + salinan teks -> audit log.

Bisa dihentikan dan dilanjutkan kapan saja (file yang sudah selesai tidak
diproses ulang). Bila aplikasi crash di tengah satu file, file itu ditandai
'crash' pada run berikutnya supaya tidak membuat crash berulang.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import AUTHOR, REPO_URL, TOOL_NAME, TOOL_VERSION, fconfig
from .extractors import (
    Engines, StopRequested, extract_document, extract_image, extract_video_frames, image_too_small,
    fmt_ts, hash_file, kind_from_ext, probe_media, sniff_kind, transcribe,
)
from .store import CaseStore, now_text
from .textnorm import normalize

logger = logging.getLogger(__name__)

ProgressCb = Callable[[int, int, str], None]
LogCb = Callable[[str], None]


@dataclass
class ExtractOptions:
    kinds: set = field(default_factory=lambda: {"document", "database", "image", "audio", "video"})
    whisper_model: str = fconfig.WHISPER_DEFAULT_MODEL
    language: Optional[str] = fconfig.WHISPER_LANGUAGE
    frame_interval: float = fconfig.VIDEO_FRAME_INTERVAL
    video_ocr: bool = True
    video_asr: bool = True
    pdf_ocr: bool = True
    retry_failed: bool = False
    dedupe: bool = True            # file isi identik (SHA-256 sama) diekstrak sekali saja
    skip_small: bool = True        # lewati gambar sangat kecil (ikon/thumbnail)
    min_image_side: int = 64       # px: sisi terpanjang di bawah ini dianggap ikon/thumbnail

    def as_json(self) -> str:
        d = dict(self.__dict__)
        d["kinds"] = sorted(self.kinds)
        return json.dumps(d, ensure_ascii=False)


@dataclass
class RunStats:
    scanned: int = 0
    new_files: int = 0
    changed: int = 0
    missing: int = 0
    processed: int = 0
    errors: int = 0
    duplicates: int = 0
    skipped: int = 0
    stopped: bool = False
    elapsed: float = 0.0


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w.\-]+", "_", name)[:80]


class CaseProcessor:
    def __init__(self, store: CaseStore, evidence_dir: str):
        self.store = store
        self.evidence_dir = Path(evidence_dir)

    # ------------------------------------------------------------------ scan
    def scan(self, log: LogCb, progress: ProgressCb, should_stop) -> RunStats:
        st = RunStats()
        known = self.store.known_files()
        seen = set()
        log(f"Scan folder bukti: {self.evidence_dir}")
        batch = 0
        for dirpath, _dirs, names in os.walk(self.evidence_dir):
            for name in names:
                if should_stop():
                    st.stopped = True
                    self.store.commit()
                    return st
                full = str(Path(dirpath) / name)
                seen.add(full)
                st.scanned += 1
                try:
                    s = os.stat(full)
                except OSError as exc:
                    log(f"  [ERROR] tidak bisa membaca {full}: {exc}")
                    continue
                prev = known.get(full)
                if prev is not None:
                    fid, size, mtime, status = prev
                    if size == s.st_size and mtime == s.st_mtime and status != "missing":
                        continue
                    # File berubah sejak terakhir di-hash -> catat & proses ulang
                    self.store.delete_segments(fid)
                    self.store.update_file(fid, size=s.st_size, mtime=s.st_mtime, status="pending",
                                           sha256=None, md5=None, error=None, n_segments=0, dup_of=None)
                    self.store.release_duplicates_of(fid)
                    self.store.audit("FILE_BERUBAH", f"{full} (ukuran/waktu berubah sejak scan sebelumnya)")
                    st.changed += 1
                    continue
                ext = Path(name).suffix.lower()
                kind = kind_from_ext(ext)
                detected_by = "ekstensi"
                mismatch = 0
                sk, sext = sniff_kind(full)
                if kind is None and sk is not None:
                    # Tanpa ekstensi (umum utk database aplikasi Android) atau ekstensi = tipe
                    # sebenarnya (.js arsip Twitter) BUKAN penyamaran; ekstensi lain = disamarkan.
                    disguised = bool(ext) and ext != sext and not (sk == "database" and ext in fconfig.DB_EXT)
                    kind, detected_by, mismatch = sk, "signature", int(disguised)
                elif kind is not None and sk is not None and sk != kind:
                    # isi file tidak sesuai ekstensinya (indikasi penyamaran)
                    kind, detected_by, mismatch = sk, "signature", 1
                rec = dict(
                    path=full, rel_path=os.path.relpath(full, self.evidence_dir), name=name, ext=ext,
                    kind=kind or "other", detected_by=detected_by, ext_mismatch=mismatch,
                    size=s.st_size, mtime=s.st_mtime, ctime=s.st_ctime,
                    status="pending" if kind else "unsupported",
                )
                self.store.add_file(rec)
                st.new_files += 1
                batch += 1
                if batch % 500 == 0:
                    self.store.commit()
                    progress(0, 0, f"scan: {st.scanned} file...")
        missing = [p for p in known if p not in seen and known[p][3] != "missing"]
        for p in missing:
            self.store.update_file(known[p][0], status="missing")
        st.missing = len(missing)
        self.store.commit()
        log(f"Scan selesai: {st.scanned} file di folder, baru={st.new_files}, berubah={st.changed}, hilang={st.missing}.")
        self.store.audit("SCAN", f"folder={self.evidence_dir} total={st.scanned} baru={st.new_files} "
                                 f"berubah={st.changed} hilang={st.missing}")
        return st

    # ---------------------------------------------------------------- run
    def run(self, opts: ExtractOptions, log: LogCb, progress: ProgressCb, should_stop) -> RunStats:
        """Fase: scan -> hash paralel -> deteksi duplikat -> ekstraksi (dokumen/DB, OCR foto paralel,
        audio/video di GPU/CPU). Bisa dihentikan & dilanjutkan kapan saja."""
        from .hwinfo import current

        t0 = time.time()
        hw = current()   # RAM bebas & jumlah proses OCR dihitung ulang saat ekstraksi dimulai
        log(f"Mesin: {hw.describe()}")
        crashed = self.store.reset_crashed()
        if crashed:
            log(f"{crashed} file ditandai 'crash' dari sesi sebelumnya (dilewati).")
        if opts.retry_failed:
            n = self.store.requeue_failed()
            log(f"{n} file error/crash dijadwalkan ulang.")
        st = self.scan(log, progress, should_stop)
        if st.stopped:
            return st
        n = self.store.requeue_orphan_duplicates()   # setelah scan: file asli yang hilang/gagal sudah diketahui
        if n:
            log(f"{n} duplikat yang file aslinya hilang/gagal akan diproses sendiri.")
        if not opts.dedupe:
            n = self.store.requeue_status("duplicate")
            if n:
                log(f"Opsi duplikat dimatikan: {n} file DUPLIKAT diproses ulang secara terpisah.")
        if not opts.skip_small:
            n = self.store.requeue_status("skipped")
            if n:
                log(f"Opsi lewati gambar kecil dimatikan: {n} file DILEWATI akan di-OCR.")

        todo = self.store.files_to_process(opts.kinds)
        self.store.audit("MULAI_EKSTRAKSI", f"{len(todo)} file, opsi={opts.as_json()}, mesin={hw.describe()}")
        log(f"Akan diproses: {len(todo)} file ({', '.join(fconfig.KIND_LABEL[k] for k in sorted(opts.kinds))}).")

        # ---- Fase 1: hash SHA-256/MD5 paralel (I/O disk)
        if not self._hash_all(todo, hw.io_threads, log, progress, should_stop, st):
            st.stopped = True
            return self._finish(st, t0)
        todo = [r for r in todo if r.get("status") != "error"]

        # ---- Fase 2: duplikat (isi identik / SHA-256 sama) diekstrak sekali saja
        if opts.dedupe:
            todo = self._mark_duplicates(todo, log, st)

        # ---- Fase 3: ekstraksi
        engines = Engines(opts.whisper_model, opts.language, log=log)
        self._total, self._done, self._t_start = len(todo), 0, time.time()
        images = [r for r in todo if r["kind"] == "image"]
        media = [r for r in todo if r["kind"] in ("audio", "video")]
        others = [r for r in todo if r["kind"] not in ("image", "audio", "video")]
        for group in (others,):
            for rec in group:
                if should_stop():
                    st.stopped = True
                    return self._finish(st, t0)
                if not self._process_one(rec, opts, engines, log, progress, should_stop, st):
                    st.stopped = True
                    return self._finish(st, t0)
        if images:
            remaining = images
            if hw.ocr_workers > 1 and len(images) >= 8:
                res = self._ocr_parallel(images, opts, hw, log, progress, should_stop, st)
                if res is False:
                    st.stopped = True
                    return self._finish(st, t0)
                remaining = res  # [] bila semua selesai; sisa foto bila pool paralel rusak
            for rec in remaining:
                if should_stop() or not self._process_one(rec, opts, engines, log, progress, should_stop, st):
                    st.stopped = True
                    return self._finish(st, t0)
        for rec in media:
            if should_stop() or not self._process_one(rec, opts, engines, log, progress, should_stop, st):
                st.stopped = True
                return self._finish(st, t0)
        # duplikat yang file aslinya GAGAL pada run ini -> diproses sendiri sekarang (tidak menunggu run berikutnya)
        if self.store.requeue_orphan_duplicates():
            again = [r for r in self.store.files_to_process(opts.kinds)]
            if again:
                log(f"{len(again)} duplikat diproses sendiri karena file aslinya gagal diekstrak.")
                self._total += len(again)
                for rec in again:
                    if should_stop() or not self._process_one(rec, opts, engines, log, progress, should_stop, st):
                        st.stopped = True
                        break
        return self._finish(st, t0)

    def _finish(self, st: RunStats, t0: float) -> RunStats:
        st.elapsed = time.time() - t0
        self.store.audit("SELESAI_EKSTRAKSI" if not st.stopped else "EKSTRAKSI_DIHENTIKAN",
                         f"diproses={st.processed} duplikat={st.duplicates} dilewati={st.skipped} "
                         f"error={st.errors} durasi={st.elapsed:.0f}s")
        return st

    # ---------------------------------------------------------- fase hash
    def _hash_all(self, todo: list[dict], threads: int, log, progress, should_stop, st: RunStats) -> bool:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        need = [r for r in todo if not r.get("sha256")]
        if not need:
            return True
        log(f"Fase 1/3: menghitung hash SHA-256/MD5 {len(need)} file ({threads} thread paralel)...")

        def job(rec):
            if not os.path.exists(rec["path"]):
                raise FileNotFoundError("file tidak ada lagi di folder bukti")
            return hash_file(rec["path"], should_stop)
        done = 0
        with ThreadPoolExecutor(max_workers=threads) as ex:
            futs = {ex.submit(job, r): r for r in need}
            for fut in as_completed(futs):
                rec = futs[fut]
                done += 1
                try:
                    sha, md5 = fut.result()
                    rec["sha256"], rec["md5"] = sha, md5
                    self.store.update_file(rec["id"], sha256=sha, md5=md5, hashed_at=time.time())
                except StopRequested:
                    pass
                except Exception as exc:  # noqa: BLE001 - mis. file terkunci / tanpa izin baca
                    rec["status"] = "error"
                    self._fail(rec, f"Gagal membaca untuk hash: {type(exc).__name__}: {exc}", log, st)
                if done % 200 == 0 or done == len(need):
                    self.store.commit()
                    progress(done, len(need), f"hash SHA-256/MD5 {done}/{len(need)}")
                if should_stop():
                    ex.shutdown(cancel_futures=True)
                    self.store.commit()
                    return False
        self.store.commit()
        return True

    # ------------------------------------------------------- fase duplikat
    def _mark_duplicates(self, todo: list[dict], log, st: RunStats) -> list[dict]:
        canon: dict[str, dict] = {}
        for fid, path, name, sha in self.store.conn.execute(
                "SELECT id, path, name, sha256 FROM files WHERE status='done' AND sha256 IS NOT NULL"):
            canon.setdefault(sha, {"id": fid, "path": path, "name": name})
        keep, groups = [], 0
        # File yang DIPAKAI per kelompok identik: yang sudah diekstrak sebelumnya, selain itu file dengan
        # waktu modifikasi PALING LAMA (kemungkinan file asli), lalu path alfabetis bila sama.
        for rec in sorted(todo, key=lambda r: (r.get("mtime") or 0, r["path"])):
            sha = rec.get("sha256")
            orig = canon.get(sha) if sha else None
            if orig is None:
                if sha:
                    canon[sha] = {"id": rec["id"], "path": rec["path"], "name": rec["name"]}
                keep.append(rec)
                continue
            if orig.get("count") is None:
                orig["count"] = 0
                groups += 1
            orig["count"] += 1
            self.store.update_file(rec["id"], status="duplicate", dup_of=orig["id"], n_segments=0,
                                   processed_at=time.time(),
                                   error=f"Duplikat: isi identik (SHA-256 sama) dengan ID {orig['id']} "
                                         f"\"{orig['name']}\" yang dipakai untuk ekstraksi ({orig['path']})")
            st.duplicates += 1
        self.store.commit()
        if st.duplicates:
            log(f"Fase 2/3: {st.duplicates} file DUPLIKAT (isi identik) dalam {groups} kelompok -> cukup diekstrak "
                f"sekali. Rincian: Inventaris -> filter DUPLIKAT / LAPORAN DUPLIKAT.")
            self.store.audit("DUPLIKAT_TERDETEKSI", f"{st.duplicates} file duplikat dalam {groups} kelompok")
        else:
            log("Fase 2/3: tidak ada file duplikat.")
        # urutan ekstraksi tetap: dokumen -> database -> foto -> audio -> video (kecil dulu)
        keep.sort(key=lambda r: (fconfig.KIND_ORDER.get(r["kind"], 9), r["size"] or 0))
        return keep

    # ---------------------------------------------------------- ekstraksi
    def _tick(self, progress, label: str, msg: str) -> None:
        eta = ""
        if self._done:
            per = (time.time() - self._t_start) / self._done
            eta = f" | sisa ~{fmt_ts(per * (self._total - self._done))}"
        progress(self._done, self._total, f"{label} - {msg}{eta}")

    def _save(self, rec: dict, segs: list[dict], duration, opts: ExtractOptions, log, st: RunStats,
              skip: Optional[str] = None) -> None:
        fid = rec["id"]
        label = f"[{fconfig.KIND_LABEL.get(rec['kind'], rec['kind'])}] {rec['name']}"
        if skip:
            self.store.update_file(fid, status="skipped", error=skip, n_segments=0, processed_at=time.time())
            self.store.commit()
            st.skipped += 1
            return
        for s in segs:
            s["norm"] = normalize(s["text"])
        segs = [s for s in segs if s["norm"]]
        self.store.delete_segments(fid)
        self.store.add_segments(fid, segs)
        txt_rel = self._write_extract_txt(rec, rec.get("sha256") or "", rec.get("md5") or "", segs)
        self.store.update_file(fid, status="done", error=None, n_segments=len(segs),
                               n_chars=sum(len(s["text"]) for s in segs), duration=duration,
                               processed_at=time.time(), extract_txt=txt_rel, options=opts.as_json())
        self.store.commit()
        st.processed += 1
        if segs:
            log(f"  OK {label}: {len(segs)} segmen teks")

    def _fail(self, rec: dict, exc, log, st: RunStats) -> None:
        self.store.update_file(rec["id"], status="error", error=str(exc)[:1000], processed_at=time.time())
        self.store.commit()
        st.errors += 1
        log(f"  [ERROR] [{fconfig.KIND_LABEL.get(rec['kind'], rec['kind'])}] {rec['name']}: {exc}")

    def _process_one(self, rec, opts, engines, log, progress, should_stop, st) -> bool:
        """Proses satu file di proses utama. False = dihentikan pengguna."""
        label = f"[{fconfig.KIND_LABEL.get(rec['kind'], rec['kind'])}] {rec['name']}"

        def sub(msg: str):
            self._tick(progress, label, msg)
        self.store.update_file(rec["id"], status="processing")
        self.store.commit()
        try:
            if not os.path.exists(rec["path"]):
                raise FileNotFoundError("file tidak ada lagi di folder bukti")
            skip = image_too_small(rec["path"], opts.min_image_side if opts.skip_small else 0) \
                if rec["kind"] == "image" else None
            if skip:
                self._save(rec, [], None, opts, log, st, skip=skip)
            else:
                segs, duration = self._extract(rec, opts, engines, should_stop, sub)
                self._save(rec, segs, duration, opts, log, st)
        except StopRequested:
            self.store.update_file(rec["id"], status="pending")
            self.store.commit()
            log(f"  Dihentikan saat memproses {label} (akan diulang saat dilanjutkan).")
            return False
        except Exception as exc:  # noqa: BLE001
            logger.exception("Gagal memproses %s", rec["path"])
            self._fail(rec, f"{type(exc).__name__}: {exc}", log, st)
        self._done += 1
        self._tick(progress, label, "selesai")
        return True

    def _ocr_parallel(self, images, opts, hw, log, progress, should_stop, st):
        """OCR ribuan foto di beberapa proses paralel (jumlah sesuai CPU & RAM).
        Hasil: False = dihentikan pengguna; list = foto yang belum selesai (kosong bila semua selesai).
        Bila proses paralel rusak (RAM habis, proses dimatikan antivirus, dll), sisa foto
        dikembalikan agar diproses berurutan - tidak ada foto yang tertinggal."""
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor, as_completed
        from concurrent.futures.process import BrokenProcessPool


        log(f"OCR foto paralel: {hw.ocr_workers} proses x {hw.ocr_threads} thread untuk {len(images)} foto "
            f"(menyesuaikan CPU {hw.cpu_logical} thread & RAM {hw.ram_gb:.0f} GB)...")
        min_side = opts.min_image_side if opts.skip_small else 0
        by_id = {r["id"]: r for r in images}
        finished: set[int] = set()
        ctx = mp.get_context("spawn")
        try:
            return self._ocr_pool_loop(images, opts, hw, log, progress, should_stop, st, min_side, by_id,
                                       finished, ctx, ProcessPoolExecutor, as_completed)
        except BrokenProcessPool as exc:
            rest = [r for r in images if r["id"] not in finished]
            log(f"  [PERINGATAN] OCR paralel berhenti ({exc}); {len(rest)} foto sisanya diproses berurutan.")
            self.store.audit("OCR_PARALEL_FALLBACK", f"{len(rest)} foto diproses berurutan: {exc}")
            return rest

    def _ocr_pool_loop(self, images, opts, hw, log, progress, should_stop, st, min_side, by_id, finished, ctx,
                       ProcessPoolExecutor, as_completed):
        from .ocr_pool import init_worker, ocr_image_task

        with ProcessPoolExecutor(max_workers=hw.ocr_workers, mp_context=ctx, initializer=init_worker,
                                 initargs=(hw.ocr_threads,)) as ex:
            # kirim bertahap agar STOP cepat berlaku dan memori antrean kecil
            pending = {}
            it = iter(images)
            window = hw.ocr_workers * 3

            def fill():
                while len(pending) < window:
                    r = next(it, None)
                    if r is None:
                        return
                    pending[ex.submit(ocr_image_task, r["id"], r["path"], min_side)] = r["id"]
            fill()
            while pending:
                if should_stop():
                    ex.shutdown(wait=False, cancel_futures=True)
                    self.store.commit()
                    log("  OCR paralel dihentikan; foto yang belum selesai akan diproses saat dilanjutkan.")
                    return False
                fut = next(as_completed(list(pending)))
                fid = pending.pop(fut)
                res = fut.result()  # BrokenProcessPool -> ditangani pemanggil (sisa foto berurutan)
                finished.add(fid)
                rec = by_id.get(res.get("file_id"))
                if rec is not None:
                    if res.get("error"):
                        self._fail(rec, res["error"], log, st)
                    else:
                        self._save(rec, res["segs"], None, opts, log, st, skip=res.get("skip"))
                    self._done += 1
                    self._tick(progress, f"[Foto] {rec['name']}", "selesai")
                fill()
        return []

    def _extract(self, rec: dict, opts: ExtractOptions, engines: Engines, should_stop, sub):
        path, kind = rec["path"], rec["kind"]
        ext = rec["ext"]
        if rec.get("detected_by") == "signature":
            _k, sext = sniff_kind(path)
            ext = sext or ext
        if kind == "document":
            return extract_document(path, ext, engines, opts.pdf_ocr, should_stop, sub), None
        if kind == "database":
            from .chatparse import extract_database

            segs, dbtype = extract_database(path, self.store.case_dir / fconfig.TMP_DIR, should_stop, sub)
            sub(f"{dbtype}: {len(segs)} pesan/baris teks")
            return segs, None
        if kind == "image":
            sub("OCR foto")
            return extract_image(path, engines), None
        if kind in ("audio", "video"):
            info = probe_media(path)
            dur = info["duration"]
            segs: list[dict] = []
            if (kind == "audio" or opts.video_asr) and info["has_audio"] is not False:
                sub("transkripsi suara")
                try:
                    segs.extend(transcribe(path, engines, dur, should_stop, sub))
                except StopRequested:
                    raise
                except Exception as exc:  # noqa: BLE001
                    if kind == "audio":
                        raise
                    logger.warning("Audio video %s tidak bisa ditranskrip: %s", path, exc)
            if kind == "video" and opts.video_ocr and info["has_video"] is not False:
                sub("OCR frame video")
                segs.extend(extract_video_frames(path, rec["id"], self.store.case_dir, engines,
                                                 opts.frame_interval, dur, should_stop, sub))
            segs.sort(key=lambda s: (s.get("t_start") or 0, s["source"]))
            return segs, dur
        return [], None

    def _write_extract_txt(self, rec: dict, sha: str, md5: str, segs: list[dict]) -> str:
        rel = Path(fconfig.EXTRACT_DIR) / f"{rec['id']:06d}_{_safe_name(rec['name'])}.txt"
        lines = [
            "=== HASIL EKSTRAKSI TEKS (FORENSIK DIGITAL) ===",
            f"File sumber : {rec['path']}",
            f"Jenis       : {fconfig.KIND_LABEL.get(rec['kind'], rec['kind'])} (deteksi: {rec.get('detected_by')})",
            f"Ukuran      : {rec['size']} byte",
            f"SHA-256     : {sha}",
            f"MD5         : {md5}",
            f"Diekstrak   : {now_text()}",
            f"Alat        : {TOOL_NAME} v{TOOL_VERSION} - dibuat oleh {AUTHOR} ({REPO_URL})",
            f"Jumlah segmen teks: {len(segs)}",
            "=" * 60, "",
        ]
        for s in segs:
            src = fconfig.SOURCE_LABEL.get(s["source"], s["source"])
            lines.append(f"[{src} | {s.get('label') or '-'}]")
            lines.append(s["text"])
            if s.get("ref"):
                lines.append(f"(file terkait: {s['ref']})")
            lines.append("")
        (self.store.case_dir / rel).write_text("\n".join(lines), encoding="utf-8")
        return str(rel).replace("\\", "/")

    # ---------------------------------------------------------- verifikasi
    def verify_integrity(self, log: LogCb, progress: ProgressCb, should_stop) -> dict:
        rows = self.store.conn.execute(
            "SELECT id, path, sha256 FROM files WHERE sha256 IS NOT NULL").fetchall()
        res = {"ok": 0, "changed": [], "missing": [], "total": len(rows)}
        for i, (fid, path, sha) in enumerate(rows, 1):
            if should_stop():
                break
            progress(i - 1, len(rows), f"verifikasi hash {Path(path).name}")
            if not os.path.exists(path):
                res["missing"].append(path)
                continue
            try:
                now_sha, _ = hash_file(path, should_stop)
            except StopRequested:
                break
            if now_sha == sha:
                res["ok"] += 1
            else:
                res["changed"].append(path)
                log(f"  [PERINGATAN] Hash berubah: {path}")
        progress(len(rows), len(rows), "verifikasi selesai")
        ok_chain, chain_msg = self.store.verify_audit_chain()
        res["audit_chain"] = chain_msg
        self.store.audit("VERIFIKASI_INTEGRITAS",
                         f"cocok={res['ok']} berubah={len(res['changed'])} hilang={len(res['missing'])} "
                         f"dari={res['total']}; {chain_msg}")
        return res
