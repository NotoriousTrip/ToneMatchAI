"""A tiny audio player (Qt Multimedia) shared by the preview buttons."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget


class AudioPlayer(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.output.setVolume(0.8)
        self.player.setAudioOutput(self.output)
        self.label = QLabel("")
        self.label.setWordWrap(True)
        self.stop_btn = QPushButton("■ Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stop_btn)
        lay.addWidget(self.label, 1)
        self.player.playbackStateChanged.connect(self._state)
        self.player.errorOccurred.connect(lambda _e, msg: self.label.setText(f"⚠ Playback failed: {msg}"))

    def play(self, path: Path, label: str) -> None:
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.label.setText(f"▶ {label}")
        self.player.play()

    def stop(self) -> None:
        self.player.stop()

    def _state(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.stop_btn.setEnabled(playing)
        if not playing and self.label.text().startswith("▶"):
            self.label.setText(self.label.text().replace("▶", "Played:", 1))
