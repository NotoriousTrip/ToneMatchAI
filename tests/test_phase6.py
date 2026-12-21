"""Phase 6: separation add-on safety, packaging privacy check, closing while a task runs."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile

import numpy as np
import pytest

from core import separation_addon as addon
from core import stem_separator as ss
from core.app_paths import AppPaths


@pytest.fixture
def paths(tmp_path):
    return AppPaths(tmp_path / "data").ensure()


def _serve(monkeypatch, body: bytes):
    monkeypatch.setattr(addon.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body))


def test_lock_is_fully_pinned():
    lock = addon.load_lock()
    for item in [lock["python"], *lock["wheels"]]:
        assert item["url"].startswith("https://") and len(item["sha256"]) == 64 and item["size"] > 0
    names = {w["name"].lower() for w in lock["wheels"]}
    assert {"torch", "demucs", "numpy"} <= names


def test_fetch_rejects_wrong_checksum_and_http(monkeypatch, tmp_path):
    _serve(monkeypatch, b"tampered")
    target = tmp_path / "x.whl"
    with pytest.raises(addon.AddonError, match="checksum"):
        addon.fetch("https://example.org/x.whl", "0" * 64, target, lambda n: None)
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(addon.AddonError, match="HTTPS"):
        addon.fetch("http://example.org/x.whl", "0" * 64, target, lambda n: None)


def test_fetch_keeps_verified_file_and_reuses_it(monkeypatch, tmp_path):
    body = b"good"
    sha = hashlib.sha256(body).hexdigest()
    _serve(monkeypatch, body)
    target = tmp_path / "x.whl"
    addon.fetch("https://example.org/x.whl", sha, target, lambda n: None)
    monkeypatch.setattr(addon.urllib.request, "urlopen", lambda *a, **k: pytest.fail("downloaded again"))
    addon.fetch("https://example.org/x.whl", sha, target, lambda n: None)
    assert target.read_bytes() == body


def test_extract_refuses_path_traversal(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../../evil.txt", "x")
    with pytest.raises(addon.AddonError, match="Unsafe path"):
        addon.safe_extract(z, tmp_path / "a" / "b")
    assert not (tmp_path / "evil.txt").exists()


def test_wheel_layout():
    assert addon._wheel_name("torch/__init__.py") == "Lib/site-packages/torch/__init__.py"
    assert addon._wheel_name("x-1.data/purelib/x/a.py") == "Lib/site-packages/x/a.py"
    assert addon._wheel_name("x-1.data/data/vcruntime140.dll") == "vcruntime140.dll"
    assert addon._wheel_name("x-1.data/scripts/x.exe") is None


def test_partial_addon_is_not_installed(paths):
    assert not addon.is_installed(paths)
    d = addon.addon_dir(paths)
    d.mkdir()
    (d / "python.exe").write_bytes(b"")
    assert not addon.is_installed(paths)
    (d / addon.MARKER).write_text(json.dumps({"addon_version": addon.load_lock()["addon_version"]}))
    assert addon.is_installed(paths)


def test_packaged_app_never_uses_in_process_torch(monkeypatch, paths):
    monkeypatch.setattr(ss.sys, "frozen", True, raising=False)
    assert not ss.separation_installed(paths)
    ok, msg = ss.separation_status(paths)
    assert not ok and "optional" in msg
    assert "add-on" in ss.setup_label(paths)


def test_broken_addon_falls_back(monkeypatch, paths, tmp_path):
    import soundfile as sf

    song = tmp_path / "s.wav"
    sf.write(str(song), np.random.default_rng(0).normal(0, 0.1, 44100), 44100)
    monkeypatch.setattr(ss.sys, "frozen", True, raising=False)
    monkeypatch.setattr(ss.separation_addon, "is_installed", lambda p: True)

    def boom(*a, **k):
        raise addon.AddonError("add-on crashed")

    monkeypatch.setattr(ss.separation_addon, "separate", boom)
    stem = ss.separate_bass(song, paths)
    assert stem.method == "lowpass_fallback" and not stem.reliable and "add-on crashed" in stem.note


def test_privacy_check_finds_text_in_both_encodings(tmp_path):
    from scripts.build_windows import find_private

    (tmp_path / "a.bin").write_bytes(b"\0C:\\Users\\SomeBody\\x")
    (tmp_path / "b.bin").write_bytes("somebody".encode("utf-16-le"))
    (tmp_path / "c.bin").write_bytes(b"clean")
    assert find_private(tmp_path, ["somebody"]) == ["a.bin: somebody", "b.bin: somebody"]


def test_worker_result_after_app_is_gone_is_dropped(monkeypatch):
    from ui import workers

    class DeadSignal:
        def emit(self, *a):
            raise RuntimeError("Signal source has been deleted")

    w = workers.Worker(lambda: 1)
    monkeypatch.setattr(workers, "QCoreApplication", type("Q", (), {"instance": staticmethod(lambda: None)}))
    w._emit(DeadSignal(), 1)  # must not raise


def test_selecting_a_nav_item_opens_its_page(monkeypatch, paths):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from ui import main_window as mw

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(mw.MainWindow, "first_run_check", lambda self: None)
    w = mw.MainWindow(paths)
    for i in range(w.nav.count()):
        w.nav.clearSelection()
        w.nav.item(i).setSelected(True)
        assert w.stack.currentIndex() == i
    app.processEvents()


def test_results_arrive_when_the_window_is_busy(monkeypatch):
    """Regression: the sender was freed with the worker, and Qt then dropped its queued result."""
    import time

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QThreadPool
    from PySide6.QtWidgets import QApplication

    from ui import workers

    app = QApplication.instance() or QApplication([])
    got, failed = [], []

    def start(i):
        def job(progress):
            progress(1.0, "end")
            if i % 2:
                raise ValueError("x")

        w = workers.Worker(job, with_progress=True)
        w.signals.finished.connect(lambda _r: got.append(i))
        w.signals.failed.connect(lambda _tb: failed.append(i))
        QThreadPool.globalInstance().start(w)

    for i in range(40):
        start(i)
    QThreadPool.globalInstance().waitForDone()  # every task ends before the GUI thread handles anything
    end = time.monotonic() + 1.6
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert len(got) == len(failed) == 20
    assert not workers._live
