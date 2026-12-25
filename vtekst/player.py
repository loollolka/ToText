"""The player under the text: button, seek bar, time and speed."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QFontMetrics
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QStyle, QWidget

from . import theme
from .formats import clock
from .i18n import T
from .widgets import button, menu as styled_menu

RATES = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)


def rate_label(rate: float) -> str:
    text = f"{rate:g}"
    return T(text.replace(".", ","), text) + "×"


class _SeekSlider(QSlider):
    """A seek bar: a click jumps right to that place and not "one step" towards it."""

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt gives the name
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > 0:
            value = QStyle.sliderValueFromPosition(
                self.minimum(), self.maximum(), int(event.position().x()), self.width()
            )
            self.setValue(value)
            self.sliderMoved.emit(value)
        super().mousePressEvent(event)


class PlayerBar(QWidget):
    position_changed = Signal(float)  # seconds
    started = Signal()  # the user turned the recording on
    rate_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._player = QMediaPlayer(self)
        self._audio = QAudioOutput(self)
        self._player.setAudioOutput(self._audio)
        if hasattr(self._player, "setPitchCompensation"):
            self._player.setPitchCompensation(True)  # so that the voice does not squeak when sped up
        self._source: Path | None = None
        self._duration = 0
        self._pending: int | None = None
        self._dragging = False
        self._rate = 1.0
        self._palette = theme.DARK

        self.play_button = button(variant="ghost")
        self.play_button.setFixedSize(32, 32)
        self.play_button.setToolTip(T("Слушать или пауза (пробел)", "Play or pause (space)"))
        self.play_button.clicked.connect(self.toggle)

        self.slider = _SeekSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.setFixedHeight(20)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.sliderPressed.connect(self._drag_start)
        self.slider.sliderMoved.connect(self._drag_move)
        self.slider.sliderReleased.connect(self._drag_end)

        self.time = QLabel()
        self.time.setProperty("role", "meta")
        self.time.setFont(theme.mono_font(12))
        self.time.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        widest = QFontMetrics(theme.mono_font(12)).horizontalAdvance("0:00:00 / 0:00:00")
        self.time.setMinimumWidth(widest + 4)

        self.rate_button = button(rate_label(1.0), "text")
        self.rate_button.setToolTip(T("Скорость", "Speed"))
        self.rate_button.clicked.connect(self._choose_rate)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.play_button)
        layout.addWidget(self.slider, 1)
        layout.addSpacing(4)
        layout.addWidget(self.time)
        layout.addWidget(self.rate_button)

        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(self._on_duration)
        self._player.playbackStateChanged.connect(lambda _state: self._update_icon())
        self._player.mediaStatusChanged.connect(self._on_status)
        self._player.errorOccurred.connect(self._on_error)
        self._update_time(0)

    # ------------------------------------------------------------------ #

    @property
    def source(self) -> Path | None:
        return self._source

    @property
    def duration(self) -> float:
        return self._duration / 1000

    def apply_palette(self, palette: theme.Palette) -> None:
        self._palette = palette
        self._update_icon()

    def load(self, path: Path) -> None:
        if self._source == path:
            return
        self._player.stop()
        self._source = path
        self._duration = 0
        self._pending = None
        self.slider.setRange(0, 0)
        self.play_button.setEnabled(True)
        self.time.setToolTip("")
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._update_time(0)
        self._update_icon()

    def unload(self) -> None:
        if self._source is None:
            return
        self._player.stop()
        self._player.setSource(QUrl())
        self._source = None
        self._duration = 0
        self.slider.setRange(0, 0)
        self._update_time(0)
        self._update_icon()

    def is_playing(self) -> bool:
        return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def position(self) -> float:
        return self._player.position() / 1000

    def play_from(self, seconds: float) -> None:
        if self._source is None or not self.play_button.isEnabled():
            return
        ms = max(0, int(seconds * 1000))
        if self._player.mediaStatus() in (
            QMediaPlayer.MediaStatus.NoMedia,
            QMediaPlayer.MediaStatus.LoadingMedia,
        ):
            self._pending = ms  # the file is still opening: seek once it is open
        self._player.setPosition(ms)
        self._player.play()
        self.started.emit()

    def toggle(self) -> None:
        if self._source is None or not self.play_button.isEnabled():
            return
        if self.is_playing():
            self._player.pause()
            return
        if self._duration and self._player.position() >= self._duration - 200:
            self._player.setPosition(0)  # played to the end: start again
        self._player.play()
        self.started.emit()

    def pause(self) -> None:
        if self.is_playing():
            self._player.pause()

    def set_rate(self, rate: float) -> None:
        self._rate = rate
        self._player.setPlaybackRate(rate)
        self.rate_button.setText(rate_label(rate))

    def set_muted(self, muted: bool) -> None:
        self._audio.setMuted(muted)

    # ------------------------------------------------------------------ #

    def _update_icon(self) -> None:
        name = "pause" if self.is_playing() else "play"
        self.play_button.setIcon(theme.icon(name, self._palette.text, disabled=self._palette.muted))
        self.play_button.setIconSize(QSize(16, 16))

    def _update_time(self, ms: int) -> None:
        hours = self._duration >= 3_600_000
        self.time.setText(f"{clock(ms / 1000, hours)} / {clock(self._duration / 1000, hours)}")

    def _on_duration(self, ms: int) -> None:
        self._duration = ms
        self.slider.setRange(0, max(0, ms))
        self._update_time(self._player.position())

    def _on_position(self, ms: int) -> None:
        if not self._dragging:
            self.slider.blockSignals(True)
            self.slider.setValue(ms)
            self.slider.blockSignals(False)
            self._update_time(ms)
        self.position_changed.emit(ms / 1000)

    def _on_status(self, status) -> None:
        loaded = (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        )
        if self._pending is not None and status in loaded:
            ms, self._pending = self._pending, None
            self._player.setPosition(ms)
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._update_icon()

    def _on_error(self, _error, message: str) -> None:
        self.play_button.setEnabled(False)
        self.time.setText(T("Не удалось воспроизвести", "Cannot be played"))
        self.time.setToolTip(message or "")
        self._update_icon()

    def _drag_start(self) -> None:
        self._dragging = True

    def _drag_move(self, value: int) -> None:
        self._update_time(value)

    def _drag_end(self) -> None:
        self._dragging = False
        self._player.setPosition(self.slider.value())

    def _choose_rate(self) -> None:
        menu = styled_menu(self)
        group = QActionGroup(menu)
        for rate in RATES:
            action = QAction(rate_label(rate), menu)
            action.setCheckable(True)
            action.setChecked(abs(rate - self._rate) < 1e-6)
            action.triggered.connect(lambda _checked=False, r=rate: self._pick_rate(r))
            group.addAction(action)
            menu.addAction(action)
        menu.exec(self.rate_button.mapToGlobal(self.rate_button.rect().topLeft()))

    def _pick_rate(self, rate: float) -> None:
        self.set_rate(rate)
        self.rate_changed.emit(rate)
