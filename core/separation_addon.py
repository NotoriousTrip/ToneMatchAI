"""Optional bass-separation add-on for the packaged app.

The packaged app has no pip and does not ship torch (~1 GB installed). On
request it builds a private Python runtime in ``<data>\\separation_addon``:
the official embeddable Python plus the wheels listed in
``config/separation_addon.json``. Each file is fetched over HTTPS from
python.org, PyPI or pytorch.org and must match its pinned SHA-256 before it
is used. Separation then runs as a separate process
(:mod:`core.separation_worker`), so a crash there cannot take the app down.

Nothing is installed system-wide. The add-on is built in a ``.partial``
folder and renamed at the end, so an interrupted download is never mistaken
for a working one; files already downloaded and verified are reused.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

import numpy as np

from core.app_paths import AppPaths

LOCK = Path(__file__).resolve().parents[1] / "config" / "separation_addon.json"
WORKER = Path(__file__).resolve().parent / "separation_worker.py"
MARKER = "addon.json"
NEEDED_FREE_BYTES = 2_500_000_000
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
Progress = Callable[[float, str], None]
log = logging.getLogger(__name__)


class AddonError(RuntimeError):
    pass


def addon_dir(paths: AppPaths) -> Path:
    return paths.root / "separation_addon"


def load_lock() -> dict:
    return json.loads(LOCK.read_text(encoding="utf-8"))


def download_size_mb() -> int:
    lock = load_lock()
    return round((lock["python"]["size"] + sum(w["size"] for w in lock["wheels"])) / 1e6)


def is_installed(paths: AppPaths) -> bool:
    d = addon_dir(paths)
    try:
        marker = json.loads((d / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return marker.get("addon_version") == load_lock()["addon_version"] and (d / "python.exe").is_file()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def fetch(url: str, sha256: str, target: Path, on_bytes: Callable[[int], None]) -> None:
    """Download ``url`` to ``target``; keep it only if the SHA-256 matches."""
    if not url.startswith("https://"):
        raise AddonError(f"Refusing a download that is not HTTPS: {url}")
    if target.is_file() and _sha256(target) == sha256:
        on_bytes(target.stat().st_size)
        return
    tmp = target.with_suffix(target.suffix + ".tmp")
    h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:  # noqa: S310 - https checked above
        while block := r.read(1 << 18):
            h.update(block)
            f.write(block)
            on_bytes(len(block))
    if h.hexdigest() != sha256:
        tmp.unlink(missing_ok=True)
        raise AddonError(f"{target.name} did not match its expected checksum, so it was discarded. Please try again.")
    os.replace(tmp, target)


def safe_extract(archive: Path, dest: Path, rename: Callable[[str], str | None] = lambda n: n) -> None:
    """Unzip, refusing any entry that would land outside ``dest``."""
    base = dest.resolve()
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name = rename(info.filename)
            if not name or info.is_dir():
                continue
            out = (base / name).resolve()
            if not out.is_relative_to(base):
                raise AddonError(f"Unsafe path in {archive.name}: {info.filename}")
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)


def _wheel_name(name: str) -> str | None:
    """Map a wheel entry to its place in the runtime folder."""
    parts = name.split("/")
    if parts[0].endswith(".data"):
        if name.lower().endswith(".dll"):  # Visual C++ runtime: must sit next to python.exe
            return parts[-1]
        if parts[1] not in ("purelib", "platlib"):
            return None  # command-line launchers are not needed
        parts = parts[2:]
    return "Lib/site-packages/" + "/".join(parts)


def install(paths: AppPaths, progress: Progress | None = None) -> Path:
    progress = progress or (lambda f, m: None)
    final = addon_dir(paths)
    if is_installed(paths):
        return final
    if shutil.disk_usage(paths.root).free < NEEDED_FREE_BYTES:
        raise AddonError("Not enough free disk space: the bass-separation add-on needs about 2.5 GB while installing.")
    lock = load_lock()
    items = [{**lock["python"], "file": "python.zip", "name": "Python"}] + lock["wheels"]
    total, got = sum(i["size"] for i in items), 0
    cache = paths.root / "separation_addon.download"
    cache.mkdir(parents=True, exist_ok=True)
    for item in items:
        def on_bytes(n: int, name: str = item["name"]) -> None:
            nonlocal got
            got += n
            progress(0.75 * min(1.0, got / total), f"Downloading {name} ({got / 1e6:.0f} of {total / 1e6:.0f} MB)…")

        try:
            fetch(item["url"], item["sha256"], cache / item["file"], on_bytes)
        except OSError as exc:
            raise AddonError(f"Could not download {item['name']}: {exc}. Check the internet connection and try "
                             "again; finished files are kept.") from exc

    partial = final.with_name(final.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    safe_extract(cache / "python.zip", partial)
    for i, w in enumerate(lock["wheels"]):
        progress(0.75 + 0.2 * i / len(lock["wheels"]), f"Installing {w['name']}…")
        safe_extract(cache / w["file"], partial, _wheel_name)
    pth = next(partial.glob("python*._pth"))
    pth.write_text(pth.read_text(encoding="utf-8").rstrip() + "\nLib\\site-packages\n", encoding="utf-8")

    progress(0.96, "Checking the add-on…")
    _reset_dll_search()
    check = subprocess.run(  # noqa: S603
        [str(partial / "python.exe"), "-c", "import torch, demucs.apply, demucs.pretrained; print('ok')"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
        timeout=600, env=_env())
    if check.returncode or "ok" not in check.stdout:
        raise AddonError("The add-on was downloaded but does not start: " + _last_line(check.stderr))
    (partial / MARKER).write_text(json.dumps({"addon_version": lock["addon_version"]}), encoding="utf-8")
    shutil.rmtree(final, ignore_errors=True)
    os.replace(partial, final)
    shutil.rmtree(cache, ignore_errors=True)
    log.info("Bass-separation add-on installed")
    progress(1.0, "Add-on installed")
    return final


def _env() -> dict[str, str]:
    """The app's environment without anything that could redirect the private Python."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "_PYI", "_MEI"))}


def _last_line(text: str) -> str:
    lines = [x for x in text.strip().splitlines() if x.strip()]
    return lines[-1][:300] if lines else "no error text"


def _reset_dll_search() -> None:
    """Child processes inherit PyInstaller's DLL folder; the private Python must use its own DLLs."""
    if getattr(sys, "frozen", False):
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)


def _run(paths: AppPaths, args: list[str], progress: Progress) -> None:
    _reset_dll_search()
    log.info("Add-on worker starting: %s", args[0])
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(  # noqa: S603
            [str(addon_dir(paths) / "python.exe"), str(WORKER), *args],
            stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8", errors="replace",
            creationflags=_NO_WINDOW, env=_env())
        done = False
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("PROGRESS "):
                _, frac, msg = line.split(" ", 2)
                progress(float(frac), msg)
            elif line == "DONE":
                done = True
        log.info("Add-on worker closed its output (done=%s)", done)
        code = proc.wait()
        log.info("Add-on worker ended with exit code %s", code)
        if code or not done:
            err.seek(0)
            raise AddonError(_last_line(err.read().decode("utf-8", "replace")) + f" (exit code {code})")


def download_model(paths: AppPaths, models: Path) -> None:
    _run(paths, ["download", str(models)], lambda f, m: None)


def separate(paths: AppPaths, stereo: np.ndarray, models: Path, progress: Progress) -> np.ndarray:
    with tempfile.TemporaryDirectory(dir=paths.staging, prefix="separate_") as tmp:
        src, dst = Path(tmp) / "in.npy", Path(tmp) / "out.npy"
        np.save(src, np.asarray(stereo, dtype=np.float32))
        _run(paths, ["separate", str(models), str(src), str(dst)], progress)
        return np.load(dst, allow_pickle=False)
