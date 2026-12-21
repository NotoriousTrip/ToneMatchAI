"""Maintainer tool: draw assets/tonematch.ico and collect THIRD_PARTY_LICENSES.txt.

    python scripts/make_assets.py

The licence file covers what the packaged app contains, plus what the
optional bass-separation add-on downloads.
"""
from __future__ import annotations

import os
import struct
import sys
import urllib.request
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = ["PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6", "pywinauto", "comtypes", "pywin32", "six",
           "psutil", "pydantic", "pydantic_core", "annotated-types", "typing_extensions", "typing-inspection",
           "numpy", "scipy", "soundfile", "cffi", "pycparser", "soxr", "imageio-ffmpeg", "pyinstaller"]
ADDON = ["torch", "demucs", "julius", "lameenc", "einops", "sphn", "safetensors", "huggingface_hub"]
GNU = ("GPL-3.0-only", "LGPL-3.0-only", "LGPL-2.1-only")  # texts from the SPDX licence list

INTRO = """ToneMatch AI - third-party software
===================================

ToneMatch AI contains or uses the software below. Each item keeps its own licence.

Components with special terms
-----------------------------
* FFmpeg (ffmpeg-win-x86_64-v9.0.2.exe, from the imageio-ffmpeg package): the gyan.dev "essentials" build, made with
  --enable-gpl --enable-version3, so this program is under the GNU GPL version 3. ToneMatch AI runs it as a separate
  program. Source code: https://ffmpeg.org/download.html and https://www.gyan.dev/ffmpeg/builds/
* Qt 6 and PySide6 (The Qt Company): used under the GNU LGPL version 3, as separate DLL files that you may replace.
  Source code: https://download.qt.io/official_releases/QtForPython/ and https://download.qt.io/official_releases/qt/
  Qt Multimedia includes FFmpeg libraries under the GNU LGPL version 2.1 or later.
* libsndfile (inside the soundfile package): GNU LGPL version 2.1 or later. Source: https://github.com/libsndfile/libsndfile
* libsoxr (inside the soxr package): GNU LGPL version 2.1 or later. Source: https://github.com/dofuuz/python-soxr
* Microsoft Visual C++ runtime DLLs: redistributed under Microsoft's Visual Studio redistributable terms.
* Python 3.11: Python Software Foundation License, https://docs.python.org/3.11/license.html

Optional bass-separation add-on
-------------------------------
Not included. If you ask for it, ToneMatch AI downloads it from python.org, PyPI, pytorch.org and Hugging Face:
Python (PSF), PyTorch (BSD-3-Clause and others), Demucs and the htdemucs model (MIT, Meta Platforms, Inc.), lameenc
(LGPL-3.0-or-later) and their dependencies. The licence files are inside the downloaded packages.

No amp captures, cabinet impulse responses or music are included with ToneMatch AI.
OpenStudio is separate software and is not included.
"""


def licence_text(dist: metadata.Distribution) -> str:
    out = []
    for f in dist.files or []:
        low = f.name.lower()
        if ".dist-info" in str(f) and low.startswith(("license", "licence", "copying", "notice", "authors")):
            try:
                out.append(f"[{f.name}]\n" + f.locate().read_text(encoding="utf-8", errors="replace").strip())
            except OSError:
                pass
    return "\n\n".join(out) or "(no licence file in the package; see the project's home page)"


def write_licences() -> None:
    parts = [INTRO]
    for title, names in (("Included packages", BUNDLED), ("Main add-on packages (downloaded on request)", ADDON)):
        parts.append("\n" + "=" * 78 + f"\n{title}\n" + "=" * 78)
        for n in names:
            d = metadata.distribution(n)
            m = d.metadata
            lic = m.get("License-Expression") or (m.get("License") or "").splitlines()[:1]
            lic = lic if isinstance(lic, str) else (lic[0] if lic else "see below")
            parts.append("\n" + "-" * 78 + f"\n{m['Name']} {d.version} - {lic}\n" + "-" * 78)
            parts.append(licence_text(d))
    for g in GNU:
        with urllib.request.urlopen(f"https://raw.githubusercontent.com/spdx/license-list-data/main/text/{g}.txt", timeout=60) as r:  # noqa: S310
            parts.append("\n" + "=" * 78 + f"\nGNU licence text: {g}\n" + "=" * 78 + "\n" + r.read().decode("utf-8"))
    (ROOT / "THIRD_PARTY_LICENSES.txt").write_text("\n".join(parts), encoding="utf-8")


def write_icon() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QRadialGradient

    app = QGuiApplication([])
    swirl = QImage(str(ROOT / "assets" / "theme" / "pattern.png"))  # made by scripts/make_theme_assets.py
    pngs = []
    sizes = (16, 24, 32, 48, 64, 128, 256)
    for size in sizes:
        img = QImage(size, size, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 64, size / 64)
        p.setPen(Qt.NoPen)
        # The theme's orange swirl (assets/theme/pattern.png) in a rounded square, with a dark knob in the middle
        # that matches the logo in the app's header.
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
        p.setClipPath(clip)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        side = swirl.height() * 0.62
        src = QRectF(swirl.width() * 0.52 - side / 2, swirl.height() * 0.48 - side / 2, side, side)
        p.drawImage(QRectF(2, 2, 60, 60), swirl, src)
        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(26, 14, 5, 170), 2))
        p.drawRoundedRect(QRectF(3, 3, 58, 58), 13, 13)
        knob = QRadialGradient(QPointF(28, 27), 22)
        knob.setColorAt(0, QColor("#4d423b"))
        knob.setColorAt(0.6, QColor("#241D19"))
        knob.setColorAt(1, QColor("#120E0B"))
        p.setPen(QPen(QColor("#120E0B"), 2.5))
        p.setBrush(knob)
        p.drawEllipse(QPointF(32, 32), 12.5, 12.5)
        p.setPen(QPen(QColor("#FFB46B"), 4 if size <= 24 else 3.2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(32, 32), QPointF(32 + 8.5 * 0.906, 32 - 8.5 * 0.423))
        p.end()
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        pngs.append(bytes(data))
    del app
    offset = 6 + 16 * len(pngs)
    head, body = struct.pack("<HHH", 0, 1, len(pngs)), b""
    for s, d in zip(sizes, pngs):
        head += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(d), offset + len(body))
        body += d
    out = ROOT / "assets" / "tonematch.ico"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(head + body)


if __name__ == "__main__":
    write_icon()
    write_licences()
    sys.exit(0)
