"""Jendela utama: header cyberpunk, bar folder bukti, navigasi samping, 5 modul.

Semua operasi berat berjalan di thread terpisah (lihat ui/widgets.TaskRunner)
supaya UI tetap responsif pada ribuan/ratusan ribu file.
"""
from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QMainWindow, QMessageBox,
    QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from .forensic import AUTHOR, REPO_URL, TOOL_NAME, TOOL_VERSION
from .ui import theme
from .ui.page_extract import ExtractPage
from .ui.page_photo import PhotoPage
from .ui.page_records import AuditPage, InventoryPage
from .ui.page_search import SearchPage
from .ui.state import AppState
from .ui.widgets import HeaderBar, button, chip, label, refresh_theme_widgets, register_icon, themed
from .workspace import app_dir

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{TOOL_NAME} v{TOOL_VERSION}  —  by {AUTHOR}")
        self.resize(1480, 960)
        self.setMinimumSize(960, 600)
        self.state = AppState()
        logo = app_dir() / "logo.png"
        from .forensic.fconfig import BASE_DIR

        ico = BASE_DIR / "assets" / "app.ico"
        self.setWindowIcon(QIcon(str(ico)) if ico.exists() else theme.glyph_icon("shield", "#00d4ff", 32))
        self._build(str(logo) if logo.exists() else None)
        self.apply_theme(theme.current())
        # Selalu mulai dalam keadaan kosong (analisis baru). Analisis lama dibuka lewat RIWAYAT.
        self.state.evidence_changed.connect(self._refresh_bar)
        self._refresh_bar()

    # ------------------------------------------------------------------ UI
    def _build(self, logo) -> None:
        root = QWidget()
        root.setObjectName("Root")
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.header = HeaderBar("CYBER FORENSIC EVIDENCE SEARCH",
                                "EKSTRAKSI  •  PENCARIAN  •  PENGAMANAN BUKTI DIGITAL", logo,
                                f"v{TOOL_VERSION}  •  dibuat oleh {AUTHOR.upper()}  •  github.com/AlfinAqilaMuzaki")
        self.header_chips = []
        for t in ("● OFFLINE", "🔒 BUKTI READ-ONLY"):
            c = label(t, "HeaderChip")
            self.header.right.addWidget(c, 0, Qt.AlignVCenter)
            self.header_chips.append(c)
        self.btn_theme = button("", "theme", "", "Ganti tema tampilan: Dark / Light")
        self.btn_theme.clicked.connect(self.toggle_theme)
        self.header.right.addWidget(self.btn_theme, 0, Qt.AlignVCenter)
        self.btn_about = button("TENTANG", "info", "", "Tentang aplikasi & pembuat")
        self.btn_about.clicked.connect(self.show_about)
        self.header.right.addWidget(self.btn_about, 0, Qt.AlignVCenter)
        v.addWidget(self.header)

        # --- bar folder bukti
        bar = QFrame()
        bar.setObjectName("Card")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(16, 10, 16, 10)
        bl.setSpacing(10)
        bl.addWidget(label("FOLDER BUKTI", "CardTitle"))
        self.ev_edit = QLineEdit()
        self.ev_edit.setReadOnly(True)
        self.ev_edit.setPlaceholderText("Belum dipilih — folder berisi video, foto, audio, dokumen (tidak akan diubah)")
        self.ev_edit.setMinimumWidth(260)
        bl.addWidget(self.ev_edit, 4)
        b = button("PILIH FOLDER BUKTI", "folder", "Primary")
        b.clicked.connect(self.pick_evidence)
        bl.addWidget(b)
        b_new = button("ANALISIS BARU", "refresh", "",
                       "Tutup analisis sekarang (data tetap tersimpan) lalu pilih folder bukti baru")
        b_new.clicked.connect(self.new_analysis)
        bl.addWidget(b_new)
        b_hist = button("RIWAYAT", "clock", "", "Daftar analisis sebelumnya: buka lagi, lihat data, atau hapus")
        b_hist.clicked.connect(self.show_history)
        bl.addWidget(b_hist)
        bl.addSpacing(12)
        self.ws_title = label("DATA HASIL", "StatCaption")
        bl.addWidget(self.ws_title)
        self.ws_lbl = label("-", "PathLabel")
        self.ws_lbl.setMaximumWidth(330)
        self.ws_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bl.addWidget(self.ws_lbl, 2)
        b2 = button("", "open", "", "Buka folder data hasil analisis")
        b2.clicked.connect(lambda: self.state.workspace and self.state.workspace.exists()
                           and os.startfile(str(self.state.workspace)))
        bl.addWidget(b2)
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(12, 10, 12, 0)
        wl.addWidget(bar)
        v.addWidget(wrap)

        # --- isi: sidebar + halaman
        body = QHBoxLayout()
        body.setContentsMargins(0, 8, 0, 0)
        body.setSpacing(0)
        side = QFrame()
        side.setObjectName("Sidebar")
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 14, 0, 12)
        sl.setSpacing(2)
        sl.addWidget(label("  MODUL", "StatCaption"))
        self.stack = QStackedWidget()
        self.pages = {
            "extract": ExtractPage(self.state),
            "search": SearchPage(self.state),
            "photo": PhotoPage(self.state),
            "inventory": InventoryPage(self.state),
            "audit": AuditPage(self.state),
        }
        themed(self.pages["search"])
        self.pages["extract"].restart_requested.connect(self.restart_analysis)
        nav = (("extract", "01  EKSTRAKSI BUKTI", "scan"), ("search", "02  CARI TEKS", "search"),
               ("photo", "03  CARI FOTO MIRIP", "image"), ("inventory", "04  INVENTARIS && HASH", "fingerprint"),
               ("audit", "05  AUDIT LOG", "log"))
        self.navgroup = QButtonGroup(self)
        self.navbtn = {}
        for key, text, glyph in nav:
            nb = button(text, glyph, "Nav")
            nb.setCheckable(True)
            nb.clicked.connect(lambda _=False, k=key: self.go(k))
            self.navgroup.addButton(nb)
            self.navbtn[key] = nb
            sl.addWidget(nb)
            self.stack.addWidget(self._scroll(self.pages[key]))
        sl.addStretch(1)
        sl.addWidget(label("  ALUR KERJA", "StatCaption"))
        sl.addWidget(label("  1. Pilih folder bukti\n  2. Ekstraksi (sekali)\n  3. Cari teks / foto\n"
                           "  4. Amankan + laporan\n  5. Verifikasi integritas", "SideFoot"))
        sl.addSpacing(12)
        credit = QFrame()
        credit.setObjectName("Credit")
        cl = QVBoxLayout(credit)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(4)
        cl.addWidget(label("DIBUAT OLEH", "StatCaption"))
        cl.addWidget(label(AUTHOR.upper(), "CreditName", wrap=True))
        cl.addWidget(label(f"{TOOL_NAME}\nv{TOOL_VERSION} • offline", "SideFoot"))
        gh = button("GITHUB", "open", "Ghost", REPO_URL)
        gh.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPO_URL)))
        cl.addWidget(gh)
        cwrap = QHBoxLayout()
        cwrap.setContentsMargins(10, 0, 10, 0)
        cwrap.addWidget(credit)
        sl.addLayout(cwrap)
        side_scroll = QScrollArea()
        side_scroll.setObjectName("SideScroll")
        side_scroll.setWidget(side)
        side_scroll.setWidgetResizable(True)
        side_scroll.setFixedWidth(268)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side_scroll.setFrameShape(QFrame.NoFrame)
        body.addWidget(side_scroll)
        body.addWidget(self.stack, 1)
        v.addLayout(body, 1)
        self.setCentralWidget(root)

        self.sb_ws = label("Folder bukti belum dipilih")
        self.statusBar().addWidget(self.sb_ws, 1)
        self.statusBar().addPermanentWidget(label("READ-ONLY  •  SHA-256/MD5  •  audit log berantai"))
        self.statusBar().addPermanentWidget(label(f"© 2026 {AUTHOR}"))
        self.go("extract")

    # ------------------------------------------------------------- aksi
    def go(self, key: str) -> None:
        self.navbtn[key].setChecked(True)
        self.stack.setCurrentWidget(self._wraps[key])
        if key in ("inventory", "audit"):
            self.pages[key].refresh()
        if key == "photo":
            self.pages["photo"].refresh_index_info()

    def _scroll(self, page: QWidget) -> QScrollArea:
        """Halaman dibungkus scroll area: di layar kecil/skala 125-150% isi tidak saling tumpuk."""
        sa = QScrollArea()
        sa.setWidget(page)
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        if not hasattr(self, "_wraps"):
            self._wraps = {}
        self._wraps[next(k for k, v in self.pages.items() if v is page)] = sa
        return sa

    def resizeEvent(self, e) -> None:  # noqa: N802 - tata letak responsif
        super().resizeEvent(e)
        w = self.width()
        for c in getattr(self, "header_chips", []):
            c.setVisible(w >= 1420)
        if hasattr(self, "ws_title"):
            self.ws_title.setVisible(w >= 1380)
            self.ws_lbl.setVisible(w >= 1380)

    def pick_evidence(self) -> None:
        if self.any_busy():
            QMessageBox.warning(self, "Sedang berjalan", "Hentikan proses yang berjalan sebelum ganti folder bukti.")
            return
        d = QFileDialog.getExistingDirectory(self, "Pilih Folder Barang Bukti", self.state.evidence_dir or "")
        if d:
            self._set_evidence(d)

    def _set_evidence(self, d: str, quiet: bool = False) -> None:
        err = self.state.set_evidence(d)
        if err:
            if not quiet:
                QMessageBox.warning(self, "Folder bukti", err)
            return
        self.pages["photo"].refresh_index_info()
        self.go("extract")

    def _refresh_bar(self) -> None:
        if self.state.evidence_dir:
            self.ev_edit.setText(self.state.evidence_dir)
            parts = self.state.workspace.parts
            self.ws_lbl.setText("…\\" + "\\".join(parts[-2:]))   # path pendek; lengkap di tooltip
            self.ws_lbl.setToolTip(str(self.state.workspace))
            self.sb_ws.setText(f"BUKTI: {self.state.evidence_dir}   →   DATA: {self.state.workspace}")
        else:
            self.ev_edit.clear()
            self.ws_lbl.setText("-")
            self.ws_lbl.setToolTip("")
            self.sb_ws.setText("Analisis baru — pilih FOLDER BUKTI, atau buka analisis lama lewat RIWAYAT")

    def new_analysis(self) -> None:
        if self.any_busy():
            QMessageBox.warning(self, "Sedang berjalan", "Hentikan proses yang sedang berjalan dulu.")
            return
        if self.state.evidence_dir:
            self.state.clear_evidence()
        self.go("extract")
        self.pages["extract"].log("=== ANALISIS BARU — analisis sebelumnya tetap tersimpan (lihat RIWAYAT) ===")
        self.pick_evidence()

    def show_history(self) -> None:
        from .ui.history import HistoryDialog

        dlg = HistoryDialog(self, self.state.workspace, self.any_busy())
        accepted = dlg.exec()
        if accepted and dlg.want_new:
            self.new_analysis()
            return
        if accepted and dlg.chosen:
            if self.any_busy():
                QMessageBox.warning(self, "Sedang berjalan", "Hentikan proses yang sedang berjalan dulu.")
                return
            self._set_evidence(dlg.chosen.evidence_dir)

    def close_current_for_delete(self) -> None:
        """Dipanggil RIWAYAT sebelum menghapus analisis yang sedang terbuka."""
        self.state.clear_evidence()

    def restart_analysis(self) -> None:
        if not self.state.evidence_dir:
            QMessageBox.information(self, "Ulang dari awal", "Belum ada folder bukti yang dibuka.")
            return
        if self.any_busy():
            QMessageBox.warning(self, "Sedang berjalan", "Hentikan proses yang sedang berjalan dulu.")
            return
        msg = ("Ulang analisis folder ini DARI AWAL?\n\n" + self.state.evidence_dir + "\n\n"
               "Hasil analisis sebelumnya (teks ekstraksi, index foto, audit log, paket bukti diamankan) "
               "TIDAK dihapus, tapi DIARSIPKAN ke DATA_ANALISIS/_ARSIP dan masih bisa dilihat dari RIWAYAT.\n\n"
               "Setelah ini tekan MULAI / LANJUTKAN EKSTRAKSI untuk memproses ulang semua file.")
        if QMessageBox.question(self, "Ulang dari awal", msg) != QMessageBox.Yes:
            return
        try:
            archived = self.state.restart_current()
        except OSError as exc:
            QMessageBox.critical(self, "Gagal", f"{exc}\n\nTutup laporan/file hasil analisis yang sedang "
                                 "terbuka, lalu coba lagi.")
            return
        self.pages["photo"].refresh_index_info()
        self.go("extract")
        self.pages["extract"].log(f"=== ULANG DARI AWAL — data lama diarsipkan: {archived} ===")

    def toggle_theme(self) -> None:
        self.apply_theme("light" if theme.current() == "dark" else "dark")

    def apply_theme(self, name: str) -> None:
        theme.set_current(name)
        QApplication.instance().setStyleSheet(theme.qss())
        refresh_theme_widgets()
        self.btn_theme.setText("TEMA LIGHT" if name == "dark" else "TEMA DARK")
        self.header.update()

    def show_about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(f"Tentang {TOOL_NAME}")
        box.setTextFormat(Qt.RichText)
        box.setTextInteractionFlags(Qt.TextBrowserInteraction)
        box.setText(
            f"<h3 style='margin:0'>{TOOL_NAME}</h3><p>Versi {TOOL_VERSION}</p>"
            f"<p>Alat forensik digital offline untuk ekstraksi, pencarian, dan pengamanan bukti digital: "
            f"teks di video, audio, foto, dan dokumen, serta pencarian foto mirip.</p>"
            f"<p><b>Dibuat oleh:</b> {AUTHOR}<br>"
            f"<b>Sumber resmi:</b> <a href='{REPO_URL}'>{REPO_URL}</a></p>"
            f"<p style='color:gray'>Hasil OCR/transkrip otomatis wajib diverifikasi oleh pemeriksa.</p>")
        b_upd = box.addButton("CEK UPDATE", QMessageBox.ActionRole)
        box.addButton("TUTUP", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is b_upd:
            self.check_update()

    def check_update(self) -> None:
        """Cek versi terbaru di GitHub; bila ada, buka halaman download (Setup.exe baru)."""
        from .ui.update import check_latest
        from .ui.widgets import TaskRunner

        if getattr(self, "_upd_runner", None) is None:
            self._upd_runner = TaskRunner(self)
        if self._upd_runner.busy():
            return
        self.statusBar().showMessage("Mengecek update di GitHub…", 10000)
        # di thread terpisah: jendela tidak "Not Responding" walau koneksi lambat/offline
        self._upd_runner.start(lambda lg, pr, stop: check_latest(), self._update_done,
                               lambda m: self._update_done({"error": m}))

    def _update_done(self, info: dict) -> None:
        self.statusBar().clearMessage()
        if "error" in info:
            QMessageBox.warning(self, "Cek update", "Tidak bisa terhubung ke GitHub (komputer mungkin offline).\n\n"
                                f"Detail: {info['error']}\n\nCek manual: {REPO_URL}/releases/latest")
            return
        if not info["newer"]:
            QMessageBox.information(self, "Cek update", f"Aplikasi sudah versi terbaru (v{TOOL_VERSION}).")
            return
        ask = QMessageBox.question(
            self, "Update tersedia",
            f"Versi baru v{info['latest']} tersedia (terpasang: v{TOOL_VERSION}).\n\n"
            "Cara update (data analisis & bukti diamankan TETAP AMAN):\n"
            "1. Klik YES untuk membuka halaman download.\n"
            "2. Unduh file Setup .exe + .bin, simpan di folder yang sama.\n"
            "3. Tutup aplikasi ini, lalu jalankan Setup.exe yang baru (Lanjut → Pasang → Selesai).\n\n"
            "Buka halaman download sekarang?")
        if ask == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl(info["url"]))

    def any_busy(self) -> bool:
        p = self.pages
        runners = [p["extract"].runner, p["search"].runner, p["search"].sec_runner,
                   p["photo"].idx_runner, p["photo"].s_runner, p["photo"].sec_runner]
        return any(r.busy() for r in runners)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.any_busy():
            ans = QMessageBox.question(self, "Proses masih berjalan",
                                       "Masih ada proses berjalan. Hentikan dan tutup aplikasi?\n"
                                       "(Progres tersimpan dan bisa dilanjutkan nanti.)")
            if ans != QMessageBox.Yes:
                event.ignore()
                return
        for p in ("extract", "search", "photo"):
            self.pages[p].shutdown()
        self.state.close()
        super().closeEvent(event)


def main() -> None:
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(TOOL_NAME)
    app.setFont(QFont(theme.BODY_FONT, 10))
    theme.load_saved()
    win = MainWindow()
    avail = app.primaryScreen().availableGeometry()
    if avail.width() < 1500 or avail.height() < 980:
        win.showMaximized()   # layar laptop / skala 125-150%: pakai seluruh layar
    else:
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
