"""Write config/separation_addon.json: every file of the bass-separation add-on, pinned by URL + SHA-256.

Maintainer tool, only needed when the add-on's versions change::

    python -m pip install --dry-run --ignore-installed --only-binary :all: ^
        --report report.json -r requirements-separation.txt
    python scripts/make_addon_lock.py report.json

Hashes come from the package indexes (pip report / PyPI JSON). The Python
runtime's hash is computed from the python.org download over HTTPS.
"""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_URL = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
# Needed by the worker / by torch on a PC without the Visual C++ runtime; not in demucs' own requirements.
EXTRA = {"numpy": "2.4.6", "msvc-runtime": "14.51.36231"}


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - fixed https hosts
        return r.read()


def _size(url: str) -> int:
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as r:  # noqa: S310
        return int(r.headers["Content-Length"])


def _pypi(name: str, version: str) -> tuple[str, str]:
    files = json.loads(_get(f"https://pypi.org/pypi/{name}/{version}/json"))["urls"]
    # msvc-runtime holds plain DLLs, so its CPython 3.12 wheel also serves 3.11.
    tags = ["cp311-cp311-win_amd64.whl", "py3-none-win_amd64.whl", "py3-none-any.whl"]
    if name == "msvc-runtime":
        tags.append("cp312-cp312-win_amd64.whl")
    for tag in tags:
        for f in files:
            if f["filename"].endswith(tag):
                return f["url"], f["digests"]["sha256"]
    raise SystemExit(f"No usable wheel for {name} {version}")


def main() -> int:
    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    wheels = []
    for item in report["install"]:
        name, version = item["metadata"]["name"], item["metadata"]["version"]
        info = item["download_info"]
        url, sha = info["url"], info.get("archive_info", {}).get("hashes", {}).get("sha256")
        if not sha:
            url, sha = _pypi(name, version)
        wheels.append((name, version, url, sha))
    wheels += [(n, v, *_pypi(n, v)) for n, v in EXTRA.items()]
    python = _get(PYTHON_URL)
    out = {
        "addon_version": 1,
        "python": {"version": "3.11.9", "url": PYTHON_URL, "sha256": hashlib.sha256(python).hexdigest(),
                   "size": len(python)},
        "wheels": [{"name": n, "version": v, "file": urllib.parse.unquote(u.rsplit("/", 1)[1]), "url": u,
                    "sha256": s, "size": _size(u)} for n, v, u, s in wheels],
    }
    (ROOT / "config" / "separation_addon.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    total = out["python"]["size"] + sum(w["size"] for w in out["wheels"])
    print(f"{len(wheels)} wheels + Python, {total / 1e6:.0f} MB to download")
    return 0


if __name__ == "__main__":
    sys.exit(main())
