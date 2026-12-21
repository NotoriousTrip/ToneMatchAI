"""ToneMatch AI entry point."""
from __future__ import annotations

import sys
from pathlib import Path

from core.settings import resolve_data_root
from core.logging_setup import configure_logging


def main() -> int:
    paths = resolve_data_root().ensure()
    configure_logging(paths.logs)

    from PySide6.QtCore import QThreadPool
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow, load_stylesheet
    from ui.theme import apply_palette

    app = QApplication(sys.argv)
    app.setApplicationName("ToneMatch AI")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "assets" / "tonematch.ico")))
    app.setStyle("Fusion")       # same look on every Windows version; colours come from the theme
    apply_palette(app)
    app.setStyleSheet(load_stylesheet())
    window = MainWindow(paths)
    window.show()
    code = app.exec()
    # Let a running background task finish before Qt's objects are destroyed.
    QThreadPool.globalInstance().waitForDone(15_000)
    return code


if __name__ == "__main__":
    sys.exit(main())
