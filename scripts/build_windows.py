"""Build the packaged app, portable zip and installer.

Usage (on Windows, inside the virtual environment)::

    pip install pyinstaller==6.22.3
    python scripts/make_assets.py          # icon + licence file, when dependencies change
    python scripts/build_windows.py [--out RELEASE_FOLDER]

Result: ``dist\\ToneMatchAI\\ToneMatchAI.exe`` (no Python install needed) and,
in the release folder (default ``release``), the portable zip plus, when Inno Setup 6
is installed, the installer. The build stops if any file in ``dist`` contains
this PC's user name, project path or test-data folder.
"""
from __future__ import annotations

import argparse
import getpass
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "ToneMatchAI"
EXCLUDE = ["torch", "demucs", "librosa", "numba", "llvmlite", "sklearn", "huggingface_hub", "sympy", "networkx",
           "safetensors", "sphn", "lameenc", "julius", "einops", "hf_xet", "tkinter", "pytest", "IPython", "matplotlib",
           "PySide6.QtWebEngineCore", "PySide6.QtPdf", "PySide6.QtQml", "PySide6.QtQuick"]


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def version_file() -> Path:
    v = version()
    nums = tuple(int(x) for x in v.split(".")) + (0,)
    strings = {"CompanyName": "ToneMatch AI", "FileDescription": "ToneMatch AI", "FileVersion": v,
               "InternalName": "ToneMatchAI", "OriginalFilename": "ToneMatchAI.exe", "ProductName": "ToneMatch AI",
               "ProductVersion": v}
    body = ", ".join(f"StringStruct({k!r}, {s!r})" for k, s in strings.items())
    out = ROOT / "build" / "version_info.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0, OS=0x40004, "
        "fileType=1, subtype=0, date=(0, 0)), kids=[StringFileInfo([StringTable('040904B0', "
        f"[{body}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])", encoding="utf-8")
    return out


def build() -> None:
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "ToneMatchAI",
        "--icon", str(ROOT / "assets" / "tonematch.ico"), "--version-file", str(version_file()),
        "--specpath", str(ROOT / "build"),
        "--add-data", f"{ROOT / 'ui' / 'styles.qss'};ui",
        "--add-data", f"{ROOT / 'config'};config",
        "--add-data", f"{ROOT / 'assets'};assets",
        # Run as a script by the optional add-on's own Python, so it must exist as a file.
        "--add-data", f"{ROOT / 'core' / 'separation_worker.py'};core",
        "--hidden-import", "comtypes.stream",
        "--collect-data", "imageio_ffmpeg",       # FFmpeg
        "--collect-data", "_soundfile_data",      # libsndfile
        "--collect-binaries", "_soundfile_data",
    ]
    for m in EXCLUDE:
        cmd += ["--exclude-module", m]
    subprocess.run([*cmd, str(ROOT / "main.py")], cwd=ROOT, check=True)


def private_strings() -> list[str]:
    return [getpass.getuser(), str(ROOT), ROOT.name + "_testdata", ROOT.name + "_backup", "D:\\OpenStudio",
            *[x for x in os.environ.get("TONEMATCH_PRIVATE_STRINGS", "").split(";") if x]]


def find_private(folder: Path, needles: list[str]) -> list[str]:
    """Files containing a needle, as UTF-8 or UTF-16, ignoring case; compiled Python modules are unpacked too."""
    pats = [(n, p) for n in needles for v in {n, n.replace("\\", "/"), n.replace("\\", "\\\\")}
            for p in (v.lower().encode(), v.lower().encode("utf-16-le"))]
    hits = []

    def check(label: str, data: bytes) -> None:
        low = data.lower()
        hits.extend(f"{label}: {n}" for n, p in pats if p in low)

    for f in folder.rglob("*"):
        if not f.is_file():
            continue
        check(str(f.relative_to(folder)), f.read_bytes())
        if f.suffix == ".zip":
            with zipfile.ZipFile(f) as z:
                for n in z.namelist():
                    check(f"{f.name}!{n}", z.read(n))
        if f.name == "ToneMatchAI.exe":
            from PyInstaller.archive.readers import CArchiveReader

            arc = CArchiveReader(str(f))
            for n, entry in arc.toc.items():
                if entry[-1] in ("z", "Z"):
                    pyz = arc.open_embedded_archive(n)
                    for mod in pyz.toc:
                        check(f"{n}!{mod}", pyz.extract(mod, raw=True) or b"")
                else:
                    check(f"{f.name}!{n}", arc.extract(n) or b"")
    return sorted(set(hits))


def iscc() -> Path | None:
    places = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs", Path(os.environ.get("ProgramFiles(x86)", "")),
              Path(os.environ.get("ProgramFiles", ""))]
    return next((p / "Inno Setup 6" / "ISCC.exe" for p in places if (p / "Inno Setup 6" / "ISCC.exe").is_file()), None)


def main() -> int:
    if sys.platform != "win32":
        print("Build on Windows.")
        return 2
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "release")
    ap.add_argument("--skip-build", action="store_true", help="package the existing dist folder")
    args = ap.parse_args()
    if not args.skip_build:
        build()
    for doc in ("THIRD_PARTY_LICENSES.txt", "HANDOFF.md", "docs/ToneMatch_AI_How_To.pdf"):
        shutil.copy2(ROOT / doc, DIST / Path(doc).name)
    hits = find_private(DIST, private_strings())
    if hits:
        print("STOPPED: private text found in the build:\n  " + "\n  ".join(hits[:40]))
        return 1
    print("Privacy check passed: no user name, project path or test data in the build.")
    args.out.mkdir(parents=True, exist_ok=True)
    name = f"ToneMatchAI-{version()}"
    made = [Path(shutil.make_archive(str(args.out / f"{name}-portable"), "zip", DIST.parent, DIST.name))]
    compiler = iscc()
    if compiler:
        subprocess.run([str(compiler), "/Qp", f"/DAppVersion={version()}", f"/DSourceDir={DIST}", f"/O{args.out}",
                        f"/F{name}-setup", str(ROOT / "packaging" / "ToneMatchAI.iss")], check=True)
        made.append(args.out / f"{name}-setup.exe")
    else:
        print("Inno Setup 6 was not found, so no installer was made.")
    size = sum(f.stat().st_size for f in DIST.rglob("*") if f.is_file())
    print(f"App folder: {size / 1e6:.0f} MB")
    for f in made:
        print(f"{f}  {f.stat().st_size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
