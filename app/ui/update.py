"""Cek versi terbaru di GitHub Releases (hanya saat pengguna menekan CEK UPDATE).

Satu-satunya akses internet aplikasi ini: membaca info rilis publik dari GitHub.
Tidak ada data bukti/analisis yang dikirim.
"""
from __future__ import annotations

import json
import re
import urllib.request
from typing import Optional

from ..forensic import REPO_URL, TOOL_VERSION

API = REPO_URL.replace("https://github.com/", "https://api.github.com/repos/") + "/releases/latest"


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def check_latest(timeout: float = 8.0) -> dict:
    """{'latest': '2.5.0', 'newer': bool, 'url': halaman rilis, 'assets': [...]} atau {'error': ...}."""
    try:
        req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "CyberForensicEvidenceSearch-UpdateCheck"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        tag = data.get("tag_name", "")
        return {"latest": tag.lstrip("v"), "newer": _ver(tag) > _ver(TOOL_VERSION),
                "url": data.get("html_url") or REPO_URL + "/releases/latest",
                "assets": [a.get("name") for a in data.get("assets", [])], "notes": data.get("body", "")}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


_ = Optional
