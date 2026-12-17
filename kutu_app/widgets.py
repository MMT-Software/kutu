from __future__ import annotations

import datetime as dt
import io
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import (Property, QEasingCurve, QObject, QPoint, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer,
                            QVariantAnimation, Signal)
from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QCheckBox, QLayout, QComboBox, QDialog, QFrame, QLineEdit, QMenu, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from . import engine
from .i18n import Tr


def asset(name: str) -> str:
    return str(engine.asset_dir() / name)


def repolish(w: QWidget):
    w.style().unpolish(w)
    w.style().polish(w)


def muted() -> QLabel:
    l = QLabel()
    l.setObjectName("muted")
    return l


def pixmap_from_bytes(data: bytes, w: int, h: int, radius: int = 8) -> Optional[QPixmap]:
    """Any image format (YouTube serves WebP) → rounded, center-cropped pixmap."""
    img = QImage.fromData(data)  # JPEG/PNG: Qt decodes these directly (fast path)
    if img.isNull():  # WebP & friends: Pillow, then hand Qt a PNG
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as im:
                buf = io.BytesIO()
                im.convert("RGB").save(buf, "PNG")
            img = QImage.fromData(buf.getvalue())
        except Exception:
            return None
    if img.isNull():
        return None
    dpr = QApplication.instance().devicePixelRatio() if QApplication.instance() else 1.0
    W, H = int(w * dpr), int(h * dpr)
    img = img.scaled(W, H, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    img = img.copy((img.width() - W) // 2, (img.height() - H) // 2, W, H)
    out = QPixmap(W, H)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, W, H, radius * dpr, radius * dpr)
    p.setClipPath(path)
    p.drawImage(0, 0, img)
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


_THUMB_CACHE: dict = {}


def cached_thumb(path: Path, w: int, h: int, radius: int = 8) -> Optional[QPixmap]:
    """History thumbnails get decoded once, not on every list refresh (100 rows × every job event)."""
    try:
        dpr = QApplication.instance().devicePixelRatio() if QApplication.instance() else 1.0
        key = (str(path), path.stat().st_mtime, w, h, dpr)
    except OSError:
        return None
    if key not in _THUMB_CACHE:
        if len(_THUMB_CACHE) > 400:
            _THUMB_CACHE.clear()
        _THUMB_CACHE[key] = pixmap_from_bytes(path.read_bytes(), w, h, radius)
    return _THUMB_CACHE[key]


def jpeg_thumb(data: bytes, w: int = 192, h: int = 108) -> Optional[bytes]:
    """Small JPEG kept for the history list, so history never re-downloads thumbnails."""
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.fit(im.convert("RGB"), (w, h))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=82)
            return buf.getvalue()
    except Exception:
        return None


# --------------------------------------------------------------------------- basic pieces

class ElidedLabel(QLabel):
    """Single line that ends in … when there's no room, instead of wrapping or pushing things off-screen."""

    def __init__(self, text: str = "", mode=Qt.ElideRight):
        super().__init__()
        self._full = ""
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(40)
        self.setText(text)

    def setText(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full)
        self._apply()

    def text_full(self) -> str:
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        w = max(10, self.width())
        QLabel.setText(self, self.fontMetrics().elidedText(self._full, self._mode, w))

    def sizeHint(self):
        sh = super().sizeHint()
        sh.setWidth(self.fontMetrics().horizontalAdvance(self._full) + 4)
        return sh


class FlowLayout(QLayout):
    """Buttons in a row that continue on the next line when the window is too narrow, like words in a sentence.
    A plain row would push the page wider than the window and cut the last button off."""

    def __init__(self, spacing: int = 8):
        super().__init__()
        self._items = []
        self._gap = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, move=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):  # as wide as the widest button: everything else can wrap
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _place(self, rect, move: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line = area.x(), area.y(), 0
        for item in self._items:
            if item.widget() and not item.widget().isVisibleTo(item.widget().parentWidget()):
                continue
            hint = item.sizeHint()
            if x > area.x() and x + hint.width() > area.right() + 1:
                x, y, line = area.x(), y + line + self._gap, 0
            if move:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._gap
            line = max(line, hint.height())
        return y + line - rect.y() + m.bottom()


class Card(QFrame):
    def __init__(self, margins=(22, 20, 22, 22), spacing=14):
        super().__init__()
        self.setObjectName("card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(spacing)


def _passthrough(w: QWidget) -> QWidget:
    w.setAttribute(Qt.WA_TransparentForMouseEvents)
    return w


class Tile(QPushButton):
    """Icon in a tinted chip, a title, and one line saying what it does."""

    def __init__(self, icon: str):
        super().__init__()
        self.setObjectName("tile")
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumSize(170, 148)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 18, 18, 16)
        v.setSpacing(0)
        chip = _passthrough(QLabel())
        chip.setObjectName("tileChip")
        chip.setFixedSize(46, 46)
        chip.setAlignment(Qt.AlignCenter)
        chip.setPixmap(QIcon(asset(icon)).pixmap(26, 26))
        v.addWidget(chip)
        v.addStretch(1)
        self.title = _passthrough(QLabel())
        self.title.setObjectName("tileTitle")
        self.desc = _passthrough(ElidedLabel())
        self.desc.setObjectName("tileDesc")
        v.addWidget(self.title)
        v.addSpacing(3)
        v.addWidget(self.desc)

    def set_texts(self, title: str, desc: str):
        self.title.setText(title)
        self.desc.setText(desc)
        speak(self, title, desc)


class PrimaryButton(QPushButton):
    """The one big action per screen: bold verb + quieter details."""

    def __init__(self):
        super().__init__()
        self.setObjectName("primary")
        self.setCursor(Qt.PointingHandCursor)
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 0, 18, 0)
        h.setSpacing(10)
        h.addStretch(1)
        self.main = _passthrough(QLabel())
        self.main.setObjectName("primaryMain")
        self.detail = _passthrough(QLabel())
        self.detail.setObjectName("primaryDetail")
        h.addWidget(self.main)
        h.addWidget(self.detail)
        h.addStretch(1)

    def set_texts(self, main: str, detail: str = ""):
        if getattr(self, "_warning", False):
            self._after_warning = (main, detail)
            return
        self.main.setText(main)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.setAccessibleName(self.text())

    def set_done_look(self, on: bool):
        """Calm green 'already did this' look instead of the bright call to action."""
        if bool(self.property("done")) != on:
            self.setProperty("done", on)
            for w in (self, self.main, self.detail):
                repolish(w)

    def warn(self, text: str, seconds: float = 3.0):
        """Say it on the button you just pressed: e.g. 'Already downloading'. Can't be overwritten
        by progress updates elsewhere, and puts the normal label back afterwards."""
        if not getattr(self, "_warning", False):
            self._after_warning = (self.main.text(), self.detail.text())
        self._warning = False
        self.set_texts("⚠  " + text, "")
        self._warning = True
        self.setProperty("warn", True)
        for w in (self, self.main):
            repolish(w)
        self._warn_token = getattr(self, "_warn_token", 0) + 1
        token = self._warn_token
        QTimer.singleShot(int(seconds * 1000), lambda: self._end_warning(token))

    def _end_warning(self, token: int):
        if token != getattr(self, "_warn_token", 0):
            return
        self._warning = False
        self.setProperty("warn", False)
        for w in (self, self.main):
            repolish(w)
        self.set_texts(*self._after_warning)

    def text(self) -> str:  # for tests / accessibility
        return " · ".join(x for x in (self.main.text(), self.detail.text()) if x)

    def changeEvent(self, e):
        super().changeEvent(e)
        for w in (self.main, self.detail):
            w.setEnabled(self.isEnabled())


class Toggle(QCheckBox):
    """A switch that slides. Behaves exactly like a QCheckBox."""

    def __init__(self, text: str = ""):
        super().__init__(text)
        self.setCursor(Qt.PointingHandCursor)
        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def _animate(self, on: bool):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def snap(self):
        """Show the current state right away. An animation still running (from a change made a moment
        earlier) would otherwise finish later and leave the knob showing the old state."""
        self._anim.stop()
        self._set(1.0 if self.isChecked() else 0.0)

    def showEvent(self, e):
        self.snap()
        super().showEvent(e)

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(36 + 10 + fm.horizontalAdvance(self.text()) + 2, max(22, fm.height() + 4))

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = 20
        y = (self.height() - h) / 2
        track = QRectF(0, y, 36, h)
        off, on = QColor("#2E2E34"), QColor("#FF9F1C")
        c = QColor(
            int(off.red() + (on.red() - off.red()) * self._pos),
            int(off.green() + (on.green() - off.green()) * self._pos),
            int(off.blue() + (on.blue() - off.blue()) * self._pos),
        )
        if not self.isEnabled():
            c.setAlpha(110)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(track, h / 2, h / 2)
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QColor(255, 159, 28, 200))
            p.drawRoundedRect(track.adjusted(-3, -3, 3, 3), h / 2 + 3, h / 2 + 3)
            p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF") if self.isEnabled() else QColor("#9A9AA2"))
        p.drawEllipse(QRectF(2 + self._pos * 16, y + 2, 16, 16))
        p.setPen(QColor("#EDEDEF") if self.isEnabled() else QColor("#5E5E68"))
        p.drawText(QRectF(46, 0, self.width() - 46, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())


class HelpDot(QLabel):
    """A small (?) that explains the thing next to it the moment you hover it."""

    def __init__(self):
        super().__init__("?")
        self.setObjectName("helpDot")
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(18, 18)
        self.setCursor(Qt.WhatsThisCursor)

    def enterEvent(self, e):
        from PySide6.QtWidgets import QToolTip
        QToolTip.showText(self.mapToGlobal(QPoint(0, self.height() + 6)), self.toolTip(), self)

    def mousePressEvent(self, e):
        self.enterEvent(e)


class _Snapshot(QWidget):
    """A picture of the page you just left, painted on top and fading out."""

    def __init__(self, parent: QWidget, pm: QPixmap):
        super().__init__(parent)
        self.pm, self.alpha = pm, 1.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(parent.rect())

    def paintEvent(self, e):
        p = QPainter(self)
        p.setOpacity(self.alpha)
        p.drawPixmap(0, 0, self.pm)


class FadeStack(QStackedWidget):
    """Pages crossfade instead of snapping. The new page is shown live right away and a snapshot of the
    old one fades out on top: one cheap pixmap per frame. (An opacity effect over a whole live page
    re-rendered every widget on every frame, which is what made switching feel heavy.)"""

    def setCurrentIndex(self, i: int):
        if i == self.currentIndex():
            return
        old = self.currentWidget()
        pm = None
        if old is not None and self.isVisible():
            # grab through the window, so the snapshot includes the real dark background behind the page
            # (a page on its own renders onto Qt's default light gray: that was the bright flash)
            root = self.window()
            pm = root.grab(QRect(self.mapTo(root, QPoint(0, 0)), self.size()))
        super().setCurrentIndex(i)
        if pm is None or pm.isNull():
            return
        prev, self._snap = getattr(self, "_snap", None), None
        if prev is not None:
            try:
                prev.deleteLater()  # still fading from a quick double switch
            except RuntimeError:
                pass  # already gone (its fade finished)
        snap = self._snap = _Snapshot(self, pm)
        snap.show()
        snap.raise_()
        anim = QVariantAnimation(snap)
        anim.setDuration(160)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def step(v):
            snap.alpha = float(v)
            snap.update()
        anim.valueChanged.connect(step)
        anim.finished.connect(snap.deleteLater)
        anim.start()


class Responsive(QWidget):
    """Main controls + a side column (status, recent items). Narrow window: stacked like a phone.
    Wide window: side by side, so full screen uses the space instead of floating in the middle."""

    def __init__(self, main: QWidget, side: QWidget, breakpoint: int = 1100):
        super().__init__()
        self.breakpoint = breakpoint
        self.wide = None
        self.lay = QBoxLayout(QBoxLayout.TopToBottom, self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(16)
        for w in (main, side):
            wrap = QWidget()
            v = QVBoxLayout(wrap)
            v.setContentsMargins(0, 0, 0, 0)
            v.addWidget(w)
            v.addStretch(1)
            self.lay.addWidget(wrap)
        self._apply(False)

    def _apply(self, wide: bool):
        if wide == self.wide:
            return
        self.wide = wide
        self.lay.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
        self.lay.setStretch(0, 3 if wide else 0)
        self.lay.setStretch(1, 2 if wide else 0)
        self.lay.setSpacing(20 if wide else 12)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply(self.width() >= self.breakpoint)


class ActivityPill(QPushButton):
    """Top bar: what's running right now, with its own little progress bar. Click to go there."""

    def __init__(self):
        super().__init__()
        self.setObjectName("activity")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 6, 14, 6)
        h.setSpacing(9)
        self.icon = _passthrough(QLabel())
        self.icon.setFixedSize(16, 16)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        self.text = _passthrough(QLabel())
        self.text.setObjectName("activityText")
        self.bar = _passthrough(QProgressBar())
        self.bar.setObjectName("miniBar")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(3)
        self.bar.setRange(0, 100)
        texts.addWidget(self.text)
        texts.addWidget(self.bar)
        h.addWidget(self.icon)
        h.addLayout(texts)
        self.setMinimumWidth(230)
        self.setFixedHeight(42)
        self.hide()

    def update_state(self, download: bool, text: str, pct):
        self.icon.setPixmap(QIcon(asset("dl_small.svg" if download else "cv_small.svg")).pixmap(16, 16))
        self.text.setText(text)
        if pct is None:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(pct))


class Toast(QFrame):
    """One 'Download finished' card. They stack under the top bar (see ToastStack)."""
    action = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        self.page = None
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 10, 10, 10)
        h.setSpacing(12)
        self.icon = QLabel()
        self.icon.setFixedSize(22, 22)
        h.addWidget(self.icon)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self.title = QLabel()
        self.title.setObjectName("htitle")
        self.text = ElidedLabel()  # a file name: one line, shortened in the middle
        self.text.setObjectName("muted")
        self.note = QLabel()  # a message: wraps onto more lines, never cut off
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        self.meta = QLabel()
        self.meta.setObjectName("toastMeta")
        texts.addWidget(self.title)
        texts.addWidget(self.text)
        texts.addWidget(self.note)
        texts.addWidget(self.meta)
        h.addLayout(texts, 1)
        self.btn = QPushButton()
        self.btn.setObjectName("primarySmall")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(lambda: (self.action.emit(), self.dismiss()))
        h.addWidget(self.btn)
        x = QPushButton("✕")
        x.setObjectName("clearX")
        x.setFixedSize(30, 30)
        x.setCursor(Qt.PointingHandCursor)
        x.clicked.connect(self.dismiss)
        h.addWidget(x)
        for b in (self.btn, x):
            b.setFocusPolicy(Qt.TabFocus)
        self.setFixedWidth(520)
        self.hide()
        self._gone = False
        self._timer = QTimer(self, singleShot=True, timeout=self.dismiss)
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def fill(self, ok: bool, title: str, text: str, meta: str, button: str, seconds: int = 7,
             folder: bool = True):
        self.icon.setPixmap(QIcon(asset("check_circle.svg" if ok else "alert_circle.svg")).pixmap(22, 22))
        self.title.setText(title)
        self.text.setText(text if ok else "")
        self.note.setText("" if ok else text)
        self.text.setVisible(ok and bool(text))
        self.note.setVisible(not ok and bool(text))
        self.meta.setText(meta)
        self.meta.setVisible(bool(meta))
        self.btn.setText(button)
        self.btn.setIcon(QIcon(asset("folder_dark.svg")) if ok and folder else QIcon())  # only "Show in folder"
        self.adjustSize()
        self._seconds = seconds
        self._timer.start(seconds * 1000)

    def glide(self, end: QPoint, start: Optional[QPoint] = None):
        self._anim.stop()
        if start is None and not self.isVisible():
            self.move(end)
            return
        self._anim.setStartValue(start if start is not None else self.pos())
        self._anim.setEndValue(end)
        self._anim.start()

    def dismiss(self):
        if self._gone:
            return
        self._gone = True
        self._timer.stop()
        self.hide()
        self.closed.emit()
        self.deleteLater()

    def enterEvent(self, e):
        self._timer.stop()  # don't vanish while the mouse is on it

    def leaveEvent(self, e):
        if not self._gone:
            self._timer.start(3000)


class ToastStack(QObject):
    """Finished-job cards, newest on top, sliding down from under the top bar.
    Each keeps its own timer; when one goes, the ones below slide up."""
    TOP, GAP, MAX = 74, 8, 4

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.host = parent
        self.toasts: list[Toast] = []

    def push(self, ok: bool, title: str, text: str, meta: str, button: str, on_action: Callable,
             page=None, seconds: int = 7, folder: bool = True) -> Toast:
        t = Toast(self.host)
        t.page = page
        t.fill(ok, title, text, meta, button, seconds=seconds, folder=folder)
        t.action.connect(on_action)
        t.closed.connect(lambda t=t: self._closed(t))
        self.toasts.insert(0, t)
        for old in self.toasts[self.MAX:]:
            old.dismiss()
        self._layout(new=t)
        return t

    def visible(self) -> list[Toast]:
        return [t for t in self.toasts if not t._gone]

    def dismiss_page(self, page):
        for t in list(self.toasts):
            if t.page == page:
                t.dismiss()

    def dismiss_all(self):
        for t in list(self.toasts):
            t.dismiss()

    def _closed(self, t: Toast):
        if t in self.toasts:
            self.toasts.remove(t)
            self._layout()

    def _layout(self, new: Optional[Toast] = None):
        y = self.TOP
        x0 = self.host.width()
        for t in self.toasts:
            end = QPoint((x0 - t.width()) // 2, y)
            if t is new:
                t.move(end - QPoint(0, 24))
                t.show()
                t.raise_()
                t.glide(end, end - QPoint(0, 24))
            elif t.pos() != end:
                t.glide(end)
            y += t.sizeHint().height() + self.GAP

    def reposition(self):
        y = self.TOP
        for t in self.toasts:
            t._anim.stop()
            t.move((self.host.width() - t.width()) // 2, y)
            y += t.sizeHint().height() + self.GAP


def speak(w: QWidget, name: str, desc: str = ""):
    """What a screen reader says for w (Narrator, NVDA): its name, then the description.
    With no description Qt reads the tooltip instead, so a tooltip that just repeats the name would be
    heard twice ("Settings, Settings"); a blank description stops that."""
    w.setAccessibleName(name)
    tip = w.toolTip().strip()
    w.setAccessibleDescription(desc or (" " if not tip or tip == name.strip() or tip in name else ""))


def icon_button(icon: str, tip: str = "") -> QPushButton:
    b = QPushButton()
    b.setObjectName("iconBtn")
    b.setIcon(QIcon(asset(icon)))
    b.setIconSize(QSize(18, 18))
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.TabFocus)
    b.setToolTip(tip)
    speak(b, tip)  # an icon alone would be read as just "button"
    return b


def field(label: QLabel, widget: QWidget) -> QVBoxLayout:
    """Small uppercase label above a control."""
    v = QVBoxLayout()
    v.setSpacing(5)
    label.setObjectName("fieldLabel")
    v.addWidget(label)
    v.addWidget(widget)
    return v


class SizeLimit(QWidget):
    """'No limit / 10 MB / 20 MB · Discord / … / Custom…' plus an MB box that appears for Custom."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.combo = QComboBox()
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.combo.currentIndexChanged.connect(self._on_pick)
        self.custom = QLineEdit()
        self.custom.setFixedWidth(64)
        self.custom.setObjectName("fitCustom")
        self.custom.setPlaceholderText("MB")
        self.custom.hide()
        self.custom.textChanged.connect(lambda _t: self.changed.emit())
        h.addWidget(self.combo)
        h.addWidget(self.custom)
        self._na_tip = ""

    def retranslate(self, t: Tr):
        cur = self.combo.currentData()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(t("fit_none"), None)
        for mb in engine.FIT_PRESETS:
            note = engine.FIT_NOTES.get(mb)
            self.combo.addItem(f"{mb} MB" + (f"  ·  {note}" if note else ""), mb)
        self.combo.addItem(t("fit_custom"), "custom")
        i = self.combo.findData(cur)
        self.combo.setCurrentIndex(max(0, i))
        self.combo.blockSignals(False)
        self._tip = t("fit_tip")
        self.combo.setToolTip(self._tip)
        speak(self.combo, t("fit_field"), self._tip)
        speak(self.custom, t("fit_field") + " (MB)", t("fit_tip"))

    def _on_pick(self, _i):
        custom = self.combo.currentData() == "custom"
        self.custom.setVisible(custom)
        if custom:
            self.custom.setFocus(Qt.TabFocusReason)
        self.changed.emit()

    def value(self) -> Optional[float]:
        """MB, or None. A custom box that isn't a sane number reads as None (see is_bad)."""
        d = self.combo.currentData()
        if d == "custom":
            try:
                v = float(self.custom.text().replace(",", ".").strip())
                return v if 0.1 <= v <= 100_000 else None
            except ValueError:
                return None
        return d

    def is_bad(self) -> bool:
        return self.combo.currentData() == "custom" and self.value() is None

    def set_available(self, ok: bool, tip: str = ""):
        """Lossless formats and playlists can't be aimed at a size: greyed out and explained."""
        self.combo.setEnabled(ok)
        self.custom.setEnabled(ok)
        self.combo.setToolTip(getattr(self, "_tip", "") if ok else tip)


class DropZone(QFrame):
    clicked = Signal()
    cleared = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("dropzone")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setMinimumHeight(150)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)
        lay.addStretch(1)
        self.thumb = QLabel()
        self.thumb.hide()
        lay.addWidget(self.thumb)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.setAlignment(Qt.AlignCenter)
        self.title = QLabel()
        self.title.setObjectName("dropTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.sub = muted()
        self.sub.setAlignment(Qt.AlignCenter)
        texts.addWidget(self.title)
        texts.addWidget(self.sub)
        lay.addLayout(texts)
        lay.addStretch(1)
        self.clear_btn = QPushButton("✕", self)
        self.clear_btn.setObjectName("clearX")
        self.clear_btn.setCursor(Qt.PointingHandCursor)
        self.clear_btn.setFixedSize(30, 30)
        self.clear_btn.clicked.connect(self.cleared)
        self.clear_btn.hide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.clear_btn.move(self.width() - self.clear_btn.width() - 10, 10)

    def set_hover(self, on: bool):
        self.setProperty("hover", on)
        repolish(self)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.isEnabled():
            self.clicked.emit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
        elif e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.clear_btn.isVisible():
            self.cleared.emit()
        else:
            super().keyPressEvent(e)

    def enterEvent(self, e):
        self.set_hover(True)

    def leaveEvent(self, e):
        self.set_hover(False)


class Segmented(QFrame):
    """Video | Audio switch."""
    changed = Signal(str)

    def __init__(self, keys: list[str]):
        super().__init__()
        self.setObjectName("seg")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.btns: dict[str, QPushButton] = {}
        for i, k in enumerate(keys):
            b = QPushButton()
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName("segBtn")
            b.clicked.connect(lambda _=False, k=k: self.set(k, emit=True))
            lay.addWidget(b)
            self.btns[k] = b
        self.value = keys[0]
        self.set(keys[0])

    def set(self, key: str, emit: bool = False):
        self.value = key
        for k, b in self.btns.items():
            b.setChecked(k == key)
        if emit:
            self.changed.emit(key)

    def set_texts(self, texts: dict[str, str]):
        for k, t in texts.items():
            self.btns[k].setText(t)


# --------------------------------------------------------------------------- playlist picker

# --------------------------------------------------------------------------- convert: several files

MAX_FILES = 10
KIND_ICONS = {"video": "video.svg", "audio": "audio.svg", "image": "image.svg"}


class FileRow(QFrame):
    """One file waiting to be converted: its own format menu on the left, ✕ on the right."""
    format_picked = Signal(object, object)   # row, fmt (None = not chosen)
    remove_clicked = Signal(object)
    step = Signal(object, int)
    cut_changed = Signal(object)
    frame_changed = Signal(object)   # the "Frame at" time was edited
    FRAME_PV = (192, 108)

    def __init__(self, f: dict, t: Tr, choices: list):
        super().__init__()
        self.f = f
        self.setObjectName("frow")
        self.setFocusPolicy(Qt.ClickFocus)
        self.setProperty("bad", f["kind"] is None)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 8, 8)
        outer.setSpacing(8)
        lay = QHBoxLayout()
        lay.setSpacing(12)
        outer.addLayout(lay)
        self.combo = QComboBox()
        self.combo.setFixedWidth(128)
        self.combo.setFocusPolicy(Qt.TabFocus)
        speak(self, f["path"].name)
        speak(self.combo, f["path"].name + ": " + t("convert_to"))
        if f["kind"] is None:
            self.combo.addItem("—", None)
            self.combo.setEnabled(False)
        else:
            self.combo.addItem(t("cv_choose"), None)
            for item in choices:
                if item is None:
                    self.combo.insertSeparator(self.combo.count())
                else:
                    self.combo.addItem(t("cv_frame") if item == "frame" else item.upper(), item)
            i = self.combo.findData(f.get("fmt"))
            self.combo.setCurrentIndex(max(0, i))
        self.combo.setProperty("unset", f["kind"] is not None and not f.get("fmt"))
        self.combo.activated.connect(lambda i: self.format_picked.emit(self, self.combo.itemData(i)))
        lay.addWidget(self.combo)

        self.t = t
        self.pic = pic = QLabel()
        pic.setFixedSize(56, 36)
        pic.setAlignment(Qt.AlignCenter)
        pic.setObjectName("hthumb")
        lay.addWidget(pic)

        texts = QVBoxLayout()
        texts.setSpacing(1)
        name = ElidedLabel()
        name.setObjectName("htitle")
        name.setText(Path(f["path"]).name)
        self.sub = sub = ElidedLabel()
        sub.setObjectName("hstatus")
        if f["kind"] is None:
            sub.setText(t("cv_row_bad"))
            sub.setProperty("error", True)
        texts.addWidget(name)
        texts.addWidget(sub)
        lay.addLayout(texts, 1)

        self.cut_btn = None
        if f["kind"] in ("video", "audio") and f.get("fmt") != "frame":  # a frame is one moment, nothing to cut
            self.cut_btn = icon_button("cut.svg", t("cut_btn_tip"))
            self.cut_btn.setCheckable(True)
            self.cut_btn.setChecked(bool(f.get("cut_open")))
            self.cut_btn.toggled.connect(self._toggle_cut)
            lay.addWidget(self.cut_btn)
        self.x = QPushButton("✕")
        self.x.setObjectName("clearX")
        self.x.setFixedSize(28, 28)
        self.x.setCursor(Qt.PointingHandCursor)
        self.x.setFocusPolicy(Qt.TabFocus)
        self.x.setToolTip(t("cv_row_remove"))
        self.x.setAccessibleName(t("cv_row_remove"))
        self.x.clicked.connect(lambda: self.remove_clicked.emit(self))
        lay.addWidget(self.x)

        # "Keep from [ ] to [ ]": only this part of the file is converted
        self.cut_panel = QWidget()
        cp = QHBoxLayout(self.cut_panel)
        cp.setContentsMargins(140, 0, 0, 0)  # lines up under the file name, past the format menu
        cp.setSpacing(8)
        self.cut_from, self.cut_to = QLineEdit(), QLineEdit()
        lab_from, lab_to = muted(), muted()
        lab_from.setText(t("cut_keep_from"))
        lab_to.setText(t("cut_to"))
        self.cut_from.setPlaceholderText("0:00")
        self.cut_to.setPlaceholderText(engine.fmt_duration(f.get("dur")) or t("cut_end"))
        speak(self.cut_from, t("cut_keep_from"), t("cut_tip"))
        speak(self.cut_to, t("cut_keep_from") + " … " + t("cut_to"), t("cut_tip"))
        for e, key in ((self.cut_from, "cut_from"), (self.cut_to, "cut_to")):
            e.setObjectName("cutField")
            e.setFixedWidth(86)
            e.setText(f.get(key, ""))
            e.textChanged.connect(lambda text, k=key: self._cut_edited(k, text))
        whole = QPushButton(t("cut_whole"))
        whole.setObjectName("link")
        whole.setCursor(Qt.PointingHandCursor)
        whole.clicked.connect(lambda: self.cut_btn.setChecked(False))
        for w in (lab_from, self.cut_from, lab_to, self.cut_to):
            cp.addWidget(w)
        cp.addStretch(1)
        cp.addWidget(whole)
        self.cut_panel.setVisible(bool(f.get("cut_open")) and f.get("fmt") != "frame")
        outer.addWidget(self.cut_panel)

        # PNG frame: "Frame at [ 1:23 ]" and that frame, so you see what you'll get before saving
        self.frame_panel = QWidget()
        fp = QHBoxLayout(self.frame_panel)
        fp.setContentsMargins(140, 0, 0, 0)  # under the file name, like the cut fields
        fp.setSpacing(16)
        self.frame_pv = QLabel()
        self.frame_pv.setObjectName("hthumb")
        self.frame_pv.setFixedSize(*self.FRAME_PV)
        self.frame_pv.setAlignment(Qt.AlignCenter)
        fp.addWidget(self.frame_pv)
        side = QVBoxLayout()
        side.setSpacing(6)
        lab = muted()
        lab.setText(t("cv_frame_at"))
        self.frame_at = QLineEdit()
        self.frame_at.setObjectName("cutField")
        self.frame_at.setFixedWidth(96)
        self.frame_at.setPlaceholderText("0:00")
        self.frame_at.setText(f.get("frame_at", ""))
        speak(self.frame_at, t("cv_frame_at"), t("cut_tip"))
        self.frame_at.textChanged.connect(self._frame_edited)
        tip = muted()
        tip.setObjectName("tiny")
        tip.setWordWrap(True)
        tip.setText(t("cv_frame_tip"))
        tip.setFixedWidth(260)
        side.addStretch(1)
        side.addWidget(lab)
        side.addWidget(self.frame_at)
        side.addWidget(tip)
        side.addStretch(1)
        fp.addLayout(side)
        fp.addStretch(1)
        self.frame_panel.setVisible(f.get("fmt") == "frame")
        outer.addWidget(self.frame_panel)
        self.refresh_info()
        if f.get("frame_pv"):
            self.set_frame_preview(f["frame_pv"])

    def refresh_info(self):
        """Picture, length and the 'to' hint: filled in once the background probe is back."""
        f, t = self.f, self.t
        pm = f.get("thumb")
        if pm is not None:
            self.pic.setPixmap(pm)
        else:
            icon = "alert_circle.svg" if f["kind"] is None else KIND_ICONS.get(f["kind"], "convert.svg")
            self.pic.setPixmap(QIcon(asset(icon)).pixmap(18, 18))
        if f["kind"]:
            bits = [t(f"h_{f['kind']}"), engine.fmt_size(f.get("size")), engine.fmt_duration(f.get("dur"))]
            self.sub.setText("  ·  ".join(b for b in bits if b))
        if f["kind"] in ("video", "audio"):
            self.cut_to.setPlaceholderText(engine.fmt_duration(f.get("dur")) or t("cut_end"))

    def _toggle_cut(self, on: bool):
        self.f["cut_open"] = on
        if not on:
            self.cut_from.clear()
            self.cut_to.clear()
        self.cut_panel.setVisible(on)
        if on:
            self.cut_from.setFocus(Qt.TabFocusReason)
        self.cut_changed.emit(self)

    def _frame_edited(self, text: str):
        self.f["frame_at"] = text
        self.frame_changed.emit(self)

    def set_frame_preview(self, data: Optional[bytes]):
        pm = pixmap_from_bytes(data, *self.FRAME_PV, 8) if data else None
        if pm:
            self.frame_pv.setPixmap(pm)

    def set_frame_error(self, bad: bool):
        self.frame_at.setProperty("bad", bad)
        repolish(self.frame_at)

    def _cut_edited(self, key: str, text: str):
        self.f[key] = text
        self.cut_changed.emit(self)

    def set_cut_error(self, which: str):
        """'from' / 'to' / '' : red outline on the box that's wrong."""
        for e, k in ((self.cut_from, "from"), (self.cut_to, "to")):
            e.setProperty("bad", which in (k, "both"))
            repolish(e)

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Up, Qt.Key_Down):
            self.step.emit(self, -1 if k == Qt.Key_Up else 1)
        elif k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.combo.isEnabled():
            self.combo.setFocus(Qt.TabFocusReason)
            self.combo.showPopup()
        elif k in (Qt.Key_Delete, Qt.Key_Backspace):
            self.remove_clicked.emit(self)
        else:
            super().keyPressEvent(ev)


class FileList(QWidget):
    """The files you dropped, one row each."""
    format_picked = Signal(object, object)   # file dict, fmt
    remove_clicked = Signal(object)           # file dict
    cut_changed = Signal(object)              # file dict
    frame_changed = Signal(object)            # file dict
    exit_up = Signal()
    exit_down = Signal()

    def __init__(self):
        super().__init__()
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(0, 0, 0, 0)
        self.v.setSpacing(6)
        self.rows: list[FileRow] = []

    def rebuild(self, files: list[dict], t: Tr, choices_for: Callable[[dict], list]):
        fw = QApplication.focusWidget()
        focus_i = next((i for i, r in enumerate(self.rows) if fw is not None and (fw is r or r.isAncestorOf(fw))),
                       None)
        for r in self.rows:
            r.hide()
            r.setParent(None)
            r.deleteLater()
        self.rows = []
        for f in files:
            r = FileRow(f, t, choices_for(f))
            r.format_picked.connect(lambda row, fmt: self.format_picked.emit(row.f, fmt))
            r.remove_clicked.connect(lambda row: self.remove_clicked.emit(row.f))
            r.step.connect(self._step)
            r.cut_changed.connect(lambda row: self.cut_changed.emit(row.f))
            r.frame_changed.connect(lambda row: self.frame_changed.emit(row.f))
            self.v.addWidget(r)
            self.rows.append(r)
        self.setVisible(bool(files))
        if focus_i is not None:  # removing or changing a row keeps you in the list
            if self.rows:
                self.rows[min(focus_i, len(self.rows) - 1)].setFocus(Qt.TabFocusReason)
            else:
                self.exit_up.emit()

    def enter(self, last: bool = False) -> bool:
        if not self.rows:
            return False
        self.rows[-1 if last else 0].setFocus(Qt.TabFocusReason)
        return True

    def _step(self, row: FileRow, d: int):
        i = self.rows.index(row) + d
        if i < 0:
            self.exit_up.emit()
        elif i >= len(self.rows):
            self.exit_down.emit()
        else:
            self.rows[i].setFocus(Qt.TabFocusReason)


class Banner(QWidget):
    """A channel's banner: fills the width, cropped to the middle like YouTube does, rounded corners."""

    def __init__(self, height: int = 84):
        super().__init__()
        self.img: Optional[QImage] = None
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_image(self, data: Optional[bytes]):
        img = QImage.fromData(data or b"")
        if img.isNull() and data:
            try:
                from PIL import Image
                with Image.open(io.BytesIO(data)) as im:
                    buf = io.BytesIO()
                    im.convert("RGB").save(buf, "PNG")
                img = QImage.fromData(buf.getvalue())
            except Exception:
                img = QImage()
        self.img = None if img.isNull() else img
        self.setVisible(self.img is not None)
        self.update()

    def paintEvent(self, e):
        if not self.img:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 10, 10)
        p.setClipPath(path)
        W, H = self.width(), self.height()
        scale = max(W / self.img.width(), H / self.img.height())
        w, h = self.img.width() * scale, self.img.height() * scale
        p.drawImage(QRectF((W - w) / 2, (H - h) / 2, w, h), self.img)
        p.end()


class PlaylistPicker(QFrame):
    """Every video in the playlist with a checkbox: pick one, all, or all-but-some. Rows can show their
    thumbnail with a button to save it. For a channel: Videos / Shorts / Live, more on request, nothing
    ticked at first, and a click on a title opens that video on its own."""
    changed = Signal()
    thumb_clicked = Signal(dict)   # save this row's thumbnail
    open_clicked = Signal(dict)    # channel: open this video on its own
    more_clicked = Signal(dict)    # channel: load the next batch of this tab
    THUMB = (64, 36)

    def __init__(self):
        super().__init__()
        self.setObjectName("plist")
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(6)
        head = QHBoxLayout()
        self.tabs_seg: Optional[Segmented] = None
        self.tabs_slot = QHBoxLayout()
        self.tabs_slot.setContentsMargins(0, 0, 0, 0)
        head.addLayout(self.tabs_slot)
        self.count = QLabel()
        self.count.setObjectName("htitle")
        self.all_btn = QPushButton()
        self.none_btn = QPushButton()
        for b in (self.all_btn, self.none_btn):
            b.setObjectName("link")
            b.setCursor(Qt.PointingHandCursor)
        self.all_btn.clicked.connect(lambda: self._set_all(True))
        self.none_btn.clicked.connect(lambda: self._set_all(False))
        head.addWidget(self.count)
        head.addStretch(1)
        head.addWidget(self.all_btn)
        head.addWidget(self.none_btn)
        v.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("hlist")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(200)
        inner = QWidget()
        inner.setObjectName("hinner")
        self.rows = QVBoxLayout(inner)
        self.rows.setContentsMargins(0, 0, 6, 0)
        self.rows.setSpacing(2)
        self.scroll.setWidget(inner)
        v.addWidget(self.scroll)
        self.more_btn = QPushButton()
        self.more_btn.setObjectName("link")
        self.more_btn.setCursor(Qt.PointingHandCursor)
        self.more_btn.clicked.connect(self._more)
        self.more_btn.hide()
        v.addWidget(self.more_btn, 0, Qt.AlignHCenter)
        self.boxes: list[tuple[int, QCheckBox]] = []
        self.entries: list[dict] = []
        self.t: Optional[Tr] = None
        self.channel_tabs: list[dict] = []   # channel: [{key, url, entries, more}]
        self.tab = ""
        self.loading = ""   # the tab whose next batch is on its way
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _v: self._load_visible())
        self._pics: list[tuple[str, QLabel]] = []  # row thumbnails, in list order (loaded as they scroll in)
        self._row_h = 27
        # load_thumb(url, done) fetches a small picture in the background and calls done(bytes or None)
        self.load_thumb: Optional[Callable[[str, Callable], None]] = None
        self._pix: dict[str, QPixmap] = {}
        self._labels: dict[str, list[QLabel]] = {}
        self._queue: list[str] = []
        self._loading_thumbs = 0
        self._gen = 0

    # ------------------------------------------------------------ filling
    def set_entries(self, entries: list[dict], t: Tr):
        """An ordinary playlist."""
        self.channel_tabs, self.tab = [], ""
        self._set_tabs([], t)
        self._fill(entries, t)

    def set_channel(self, tabs: list[dict], t: Tr):
        self.channel_tabs = tabs
        self.tab = tabs[0]["key"] if tabs else ""
        self._set_tabs([x["key"] for x in tabs], t)
        self._fill(self._tab()["entries"] if tabs else [], t)

    def append(self, tab_key: str, rows: list[dict], more: bool):
        """The next batch of a channel tab arrived."""
        if self.loading == tab_key:
            self.loading = ""
        for x in self.channel_tabs:
            if x["key"] == tab_key:
                seen = {e.get("id") for e in x["entries"]}
                x["entries"] += [r for r in rows if r.get("id") not in seen]
                x["more"] = more and bool(rows)
        if tab_key == self.tab:
            keep = self.scroll.verticalScrollBar().value()
            self._fill(self._tab()["entries"], self.t)
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(keep))
        elif self.t:
            self.retranslate(self.t)

    def more_failed(self):
        self.loading = ""
        if self.t:
            self.retranslate(self.t)

    def _tab(self) -> dict:
        return next((x for x in self.channel_tabs if x["key"] == self.tab), {"entries": [], "more": False})

    def _set_tabs(self, keys: list[str], t: Tr):
        if self.tabs_seg:
            self.tabs_seg.hide()
            self.tabs_seg.setParent(None)
            self.tabs_seg.deleteLater()
            self.tabs_seg = None
        if len(keys) > 1:  # only the tabs the channel has, and only if there's a choice
            self.tabs_seg = Segmented(keys)
            self.tabs_seg.changed.connect(self._switch_tab)
            self.tabs_slot.addWidget(self.tabs_seg)

    def _switch_tab(self, key: str):
        self.tab = key
        self._fill(self._tab()["entries"], self.t)
        self.scroll.verticalScrollBar().setValue(0)
        self._load_visible()

    def _fill(self, entries: list[dict], t: Tr):
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._gen += 1
        self._labels, self._queue, self._pics = {}, [], []
        self.boxes, self.entries = [], entries
        channel = bool(self.channel_tabs)
        thumbs = any(e.get("thumb") for e in entries)
        for e in entries:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(4, 2, 4, 2)
            h.setSpacing(8)
            title = e["title"] if len(e["title"]) <= 95 else e["title"][:93] + "…"
            cb = QCheckBox("" if channel else f"{e['index']}.  {title}")
            cb.setToolTip(e["title"])
            cb.setAccessibleName(e["title"])  # a channel's title is the link next to it
            cb.setChecked(e.get("checked", e["available"]) and e["available"])
            cb.setEnabled(e["available"])
            cb.toggled.connect(lambda on, e=e: self._toggled(e, on))
            h.addWidget(cb, 0 if channel else 1)
            if thumbs:
                pic = QLabel()
                pic.setObjectName("hthumb")
                pic.setFixedSize(*self.THUMB)
                if e.get("thumb"):
                    self._pics.append((e["thumb"], pic))
                else:
                    self._pics.append(("", pic))
                h.addWidget(pic)
            if channel:  # the title opens that video on its own (cut, subtitles, custom name)
                link = QPushButton(title)
                link.setObjectName("rowLink")
                link.setCursor(Qt.PointingHandCursor)
                link.setToolTip(e["title"])
                link.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                link.clicked.connect(lambda _=False, e=e: self.open_clicked.emit(e))
                h.addWidget(link, 1)
            d = muted()
            d.setText(engine.fmt_duration(e.get("duration")))
            h.addWidget(d)
            if e.get("thumb") or e.get("thumbnails") or channel:
                b = QPushButton()
                b.setObjectName("rowIcon")
                b.setCursor(Qt.PointingHandCursor)
                b.setIcon(QIcon(asset("image.svg")))
                b.setIconSize(QSize(16, 16))
                b.setFixedSize(28, 28)
                b.clicked.connect(lambda _=False, e=e: self.thumb_clicked.emit(e))
                b.setProperty("thumbBtn", True)
                b.setToolTip(t("thumb_save"))
                b.setAccessibleName(t("thumb_save"))
                h.addWidget(b)
            self.rows.addWidget(row)
            self.boxes.append((e["index"], cb))
        self.rows.addStretch(1)
        self._row_h = row_h = 42 if thumbs else 27
        self.scroll.setFixedHeight(min(300 if thumbs else 220, 8 + row_h * max(1, len(entries))))
        self.retranslate(t)
        QTimer.singleShot(0, self._load_visible)

    # ------------------------------------------------------------ row thumbnails (4 at a time)
    def _load_visible(self):
        """Only the rows you can see (and a few more): a 2000-video playlist doesn't fetch 2000 pictures."""
        if not self._pics:
            return
        top = self.scroll.verticalScrollBar().value()
        first = max(0, top // self._row_h - 2)
        last = (top + self.scroll.viewport().height()) // self._row_h + 8
        for url, label in self._pics[first:last]:
            if url and not label.property("asked"):
                label.setProperty("asked", True)
                self._want(url, label)

    def _want(self, url: str, label: QLabel):
        if url in self._pix:
            label.setPixmap(self._pix[url])
            return
        self._labels.setdefault(url, []).append(label)
        if url not in self._queue:
            self._queue.append(url)
        self._pump()

    def _pump(self):
        while self.load_thumb and self._queue and self._loading_thumbs < 4:
            url = self._queue.pop(0)
            self._loading_thumbs += 1
            self.load_thumb(url, lambda data, url=url, gen=self._gen: self._got(url, data, gen))

    def _got(self, url: str, data: Optional[bytes], gen: int):
        self._loading_thumbs -= 1
        pm = pixmap_from_bytes(data, *self.THUMB, 6) if data else None
        if pm:
            self._pix[url] = pm
            if gen == self._gen:
                for l in self._labels.get(url, []):
                    l.setPixmap(pm)
        self._pump()

    # ------------------------------------------------------------ picking
    def _toggled(self, e: dict, on: bool):
        e["checked"] = on
        self._changed()

    def _set_all(self, on: bool):
        for (_, cb), e in zip(self.boxes, self.entries):
            if cb.isEnabled():
                cb.blockSignals(True)
                cb.setChecked(on)
                cb.blockSignals(False)
                e["checked"] = on
        self._changed()

    def _more(self):
        if self.channel_tabs and not self.loading:
            self.loading = self.tab
            self.retranslate(self.t)
            self.more_clicked.emit(self._tab())

    def _changed(self):
        if self.t:
            self._count(self.t)  # just the number: a tick shouldn't walk through every row
        self.changed.emit()

    def has_videos(self) -> bool:
        """Anything at all to tick (a new channel or an emptied playlist has nothing)."""
        if self.channel_tabs:
            return any(e["available"] for x in self.channel_tabs for e in x["entries"])
        return any(cb.isEnabled() for _, cb in self.boxes)

    def selected(self) -> list:
        """Playlist: the ticked positions. Channel: the links of the ticked videos, in every tab."""
        if self.channel_tabs:
            return [e["url"] for x in self.channel_tabs for e in x["entries"] if e.get("checked") and e["available"]]
        return [i for i, cb in self.boxes if cb.isChecked() and cb.isEnabled()]

    def _count(self, t: Tr):
        if self.channel_tabs:  # ticks can be in several tabs, so only how many
            self.count.setText(t("ch_selected", n=len(self.selected())))
        else:
            avail = sum(1 for _, cb in self.boxes if cb.isEnabled())
            self.count.setText(t("pl_selected", k=len(self.selected()), n=avail))
        loading = self.loading == self.tab and bool(self.loading)
        self.more_btn.setVisible(bool(self.channel_tabs) and bool(self._tab().get("more")))
        self.more_btn.setEnabled(not loading)
        self.more_btn.setText(t("ch_loading") if loading else t("ch_more", n=engine.CHANNEL_BATCH))

    def retranslate(self, t: Tr):
        self.t = t
        self._count(t)
        self.all_btn.setText(t("pl_all"))
        self.none_btn.setText(t("pl_none"))
        if self.tabs_seg:
            self.tabs_seg.set_texts({k: t("ch_" + k) for k in self.tabs_seg.btns})
        for b in self.findChildren(QPushButton):
            if b.property("thumbBtn"):
                b.setToolTip(t("thumb_save"))
                b.setAccessibleName(t("thumb_save"))


# --------------------------------------------------------------------------- status panel

class StatusPanel(Card):
    cancel_clicked = Signal()
    show_clicked = Signal()
    WARNING_SECONDS = 4.5

    def __init__(self, t: Callable[[], Tr]):
        super().__init__((22, 16, 22, 16), 10)
        self.t = t
        self.state = ("ready", 0, "", False)
        self._glow = 0.0
        self._glow_anim = QVariantAnimation(self)
        self._glow_anim.setDuration(1500)
        self._glow_anim.setStartValue(1.0)
        self._glow_anim.setEndValue(0.0)
        self._glow_anim.setEasingCurve(QEasingCurve.InQuad)
        self._glow_anim.valueChanged.connect(self._set_glow)
        self._flash_token = 0
        self._before: Optional[tuple] = None
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(self.status, 1)
        self.queue_label = muted()
        self.queue_label.hide()
        row.addWidget(self.queue_label)
        self.cancel_btn = QPushButton()
        self.cancel_btn.setObjectName("secondary")
        self.cancel_btn.clicked.connect(self.cancel_clicked)
        self.cancel_btn.hide()
        self.show_btn = QPushButton()
        self.show_btn.setObjectName("primarySmall")  # the next thing you want after "Done!": make it obvious
        self.show_btn.setIcon(QIcon(asset("folder_dark.svg")))
        self.show_btn.setIconSize(QSize(16, 16))
        self.show_btn.clicked.connect(self.show_clicked)
        self.show_btn.hide()
        self.details_btn = QPushButton()
        self.details_btn.setObjectName("ghost")
        self.details_btn.setCheckable(True)
        self.details_btn.toggled.connect(self._toggle)
        for b in (self.cancel_btn, self.show_btn, self.details_btn):
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b)
        self.lay.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.setRange(0, 1000)
        self._bar_anim = QPropertyAnimation(self.bar, b"value", self)
        self._bar_anim.setDuration(260)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.lay.addWidget(self.bar)
        self.help = QLabel()  # plain-language explanation for errors that aren't Kutu's fault
        self.help.setObjectName("helpNote")
        self.help.setWordWrap(True)
        self.help.setTextFormat(Qt.RichText)
        self.help.hide()
        self._help_key = ""
        self.lay.addWidget(self.help)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        self.log.setFixedHeight(170)  # fixed: an expanding log squeezed the cards above it
        self.log.hide()
        self.lay.addWidget(self.log)
        self.retranslate()

    # ------------------------------------------------------------ attention
    def _set_glow(self, v):
        self._glow = float(v)
        self.update()

    def pulse(self):
        """Red tint over the whole card that fades out, so a new message can't be missed."""
        self._glow_anim.stop()
        self._glow_anim.start()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._glow > 0.01:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 107, 107, int(70 * self._glow)))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 18, 18)

    def flash(self, key: str):
        """A short-lived warning (e.g. 'pick a file first'): pulses, then puts back what was there."""
        if self._before is None:
            self._before = (self.state, self.show_btn.isVisible())
        self._flash_token += 1
        token = self._flash_token
        self._showing_warning = True
        self.set(key, self._before[0][1], error=True)
        self._showing_warning = False
        self.pulse()
        QTimer.singleShot(int(self.WARNING_SECONDS * 1000), lambda: self._expire(token, key))

    def _expire(self, token: int, key: str):
        if token != self._flash_token or self.state[0] != key or self._before is None:
            return
        (state, show_visible), self._before = self._before, None
        was_shown = self.show_btn.isVisible()
        self.set(*state)
        if state[0] in ("done_one", "done_many", "done_partial"):
            self.show_btn.setVisible(show_visible or was_shown)

    def set_temporary(self, key: str, seconds: float = 5.0):
        """e.g. 'Cancelled.': shown for a few seconds, then back to 'Ready.'"""
        self.set(key, 0)
        self._flash_token += 1
        token = self._flash_token
        QTimer.singleShot(int(seconds * 1000), lambda: token == self._flash_token and self.state[0] == key
                          and self.reset())

    def reset(self):
        """Back to a clean 'Ready.' (used when you come back to a page or clear what you picked)."""
        self._before = None
        self._flash_token += 1
        self.set("ready", 0)
        self.show_btn.hide()
        self.cancel_btn.hide()
        self.log.clear()
        self.set_help("")

    def dismiss(self):
        """Drop a short warning early (the user already fixed what it was about)."""
        if self._before is not None:
            self._expire(self._flash_token, self.state[0])

    def set_help(self, key: str):
        self._help_key = key
        self.help.setText(self.t()(key) if key else "")
        self.help.setVisible(bool(key))

    def _toggle(self, on: bool):
        self.log.setVisible(on)
        self.retranslate()

    def retranslate(self):
        t = self.t()
        self.cancel_btn.setText(t("cancel"))
        self.show_btn.setText(" " + t("show_folder"))
        self.details_btn.setText(t("details") + (" ▾" if self.details_btn.isChecked() else " ▸"))
        if getattr(self, "_help_key", ""):
            self.help.setText(t(self._help_key))
        self._render()

    # job lifecycle
    def start(self):
        self._before = None  # a real job replaces any pending warning
        self._flash_token += 1
        self.log.clear()  # each job gets a fresh log
        self.set_help("")
        self.cancel_btn.show()
        self.show_btn.hide()
        self.set("st_starting", None)

    def finish(self):
        self.cancel_btn.hide()

    def set_queue(self, n: int):
        self.queue_label.setText(self.t()("queue_n", n=n) if n else "")
        self.queue_label.setVisible(n > 0)

    def append(self, line: str):
        self.log.appendPlainText(line)

    def set(self, key: str, pct=0, extra: str = "", error: bool = False):
        if self._before is not None and not getattr(self, "_showing_warning", False):
            # a warning is on screen: keep it readable. Remember the newest status for when it ends,
            # but let the progress bar keep moving underneath.
            self._before = ((key, pct, extra, error), self._before[1])
            self._render_bar(pct)
            return
        self.state = (key, pct, extra, error)
        if key not in ("done_one", "done_many", "done_partial"):
            self.show_btn.hide()  # only offer "Show file" right after something was saved
        self._render()

    def _render(self):
        key, pct, extra, error = self.state
        t = self.t()
        if key == "done_one":
            text = t("done_one", name=extra)
        elif key == "done_many":
            text = t("done_many", n=extra)
        elif key == "done_partial":
            a, b = (extra.split("|") + ["0"])[:2]
            text = t("done_partial", n=a, m=b)
        else:
            text = t(key)
            if pct is not None and pct >= 1 and key != "st_done":  # the whole job's progress, so it never goes back
                text += f"  {pct:.0f}%"
            if extra:
                text += f"   {extra}"
        self.status.setText(text)
        self.status.setProperty("error", error)
        self.status.setProperty("ok", key in ("done_one", "done_many", "st_done"))
        repolish(self.status)
        self._render_bar(pct)

    def _render_bar(self, pct):
        if pct is None:
            self._bar_anim.stop()
            self.bar.setRange(0, 0)
        else:
            target = int(pct * 10)
            if self.bar.maximum() == 0:
                self.bar.setRange(0, 1000)
            self._bar_anim.stop()
            if target < self.bar.value():  # new phase / new job: jump back, don't animate backwards
                self.bar.setValue(target)
            else:
                self._bar_anim.setStartValue(self.bar.value())
                self._bar_anim.setEndValue(target)
                self._bar_anim.start()


# --------------------------------------------------------------------------- history

class LogDialog(QDialog):
    def __init__(self, parent, t: Tr, title: str, text: str):
        super().__init__(parent)
        self.setWindowTitle(f"{t('log_title')} · {title}")
        self.resize(760, 460)
        lay = QVBoxLayout(self)
        box = QPlainTextEdit(text)
        box.setObjectName("log")
        box.setReadOnly(True)
        lay.addWidget(box)
        row = QHBoxLayout()
        row.addStretch(1)
        copy = QPushButton(t("copy"))
        copy.setObjectName("secondary")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(text))
        close = QPushButton(t("close"))
        close.setObjectName("secondary")
        close.clicked.connect(self.accept)
        row.addWidget(copy)
        row.addWidget(close)
        lay.addLayout(row)


class HistoryRow(QFrame):
    show_clicked = Signal(dict)
    log_clicked = Signal(dict)
    remove_clicked = Signal(dict)
    pressed = Signal(object)          # single click: the list marks it selected
    double_clicked = Signal(object)   # double click / Enter: show the file in Explorer
    menu_requested = Signal(object, QPoint)
    step = Signal(object, int)        # Up/Down from the keyboard: -1 / +1

    KIND_ICON = {"video": "video.svg", "audio": "audio.svg", "convert": "convert.svg"}

    def __init__(self, e: dict, t: Tr, thumb: Optional[Path]):
        super().__init__()
        self.e = e
        self.setObjectName("hrow")
        self.setProperty("selected", False)
        self.setProperty("missing", False)
        self.setFocusPolicy(Qt.ClickFocus)  # arrows bring you here; Tab keeps going through buttons
        self.btns: list[QPushButton] = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 7, 10, 7)
        lay.setSpacing(14)
        pic = QLabel()
        pic.setFixedSize(88, 50)
        pic.setAlignment(Qt.AlignCenter)
        pm = None
        if thumb and thumb.exists():
            pm = cached_thumb(thumb, 88, 50, 8)
        if pm:
            pic.setPixmap(pm)
        else:
            pic.setObjectName("hthumb")
            pic.setPixmap(QIcon(asset(self.KIND_ICON.get(e.get("kind"), "convert.svg"))).pixmap(22, 22))
        lay.addWidget(pic)

        texts = QVBoxLayout()
        texts.setSpacing(2)
        title = ElidedLabel()
        title.setObjectName("htitle")
        conv = e.get("kind") == "convert"
        src_ext = Path(e.get("source") or e.get("title") or "").suffix.lstrip(".").upper()
        # conversions: no source extension in the title, the direction goes in the line below (MP4 → GIF)
        title.setText((Path(e.get("title") or "?").stem if conv else e.get("title")) or "?")
        texts.addWidget(title)
        meta = ElidedLabel()
        meta.setObjectName("muted")
        bits = [t({"video": "h_video", "audio": "h_audio", "convert": "h_convert"}.get(e.get("kind"), "h_convert"))]
        if (e.get("count") or 0) > 1:
            bits.append(t("n_videos", n=e["count"]))
        q = t("q_best") if e.get("quality") == "best" else e.get("quality")
        fmt = (e.get("format") or "").upper()
        if conv and src_ext and fmt:
            fmt = f"{src_ext} → {fmt}"
        bits += [b for b in (q, ("✂ " + e["cut"] if e.get("cut") else ""),
                             (f"≤ {e['fit']:g} MB" if e.get("fit") else ""),
                             (f"{e['speed']:g}×" if e.get("speed", 1) != 1 else ""), fmt) if b]
        bits.append(_event_time(e, t))
        meta.setText("  ·  ".join(bits))
        texts.addWidget(meta)
        if e.get("orig_title"):  # saved under a custom name: where it came from gets its own line
            orig = ElidedLabel()
            orig.setObjectName("horig")
            orig.setText(t("h_orig", title=e["orig_title"]))
            texts.addWidget(orig)
            title.setToolTip(f"{e['orig_title']}\n{e.get('source') or ''}".strip())
        st = e.get("status")
        if st == "ok" and e.get("skipped"):
            s = ElidedLabel()
            s.setObjectName("hstatus")
            s.setText("⚠ " + t("h_skipped", n=e["skipped"]))
            texts.addWidget(s)
        if st in ("failed", "cancelled", "running", "queued"):
            s = ElidedLabel()
            s.setObjectName("hstatus")
            if st == "failed":
                s.setText(f"✕ {t('h_failed')}: {t(e.get('error') or 'err_generic')}")
                s.setProperty("error", True)
            elif st == "cancelled":
                s.setText(t("h_cancelled"))
            elif st == "queued":
                s.setText("⏳ " + t("h_queued"))
            else:
                s.setText(t("h_running"))
            texts.addWidget(s)
        lay.addLayout(texts, 1)
        status = [w.text() for w in self.findChildren(ElidedLabel) if w.objectName() == "hstatus"]
        orig = [w.text() for w in self.findChildren(ElidedLabel) if w.objectName() == "horig"]
        speak(self, title.text(), ", ".join([meta.text().replace("  ·  ", ", ")] + orig + status))

        files = [f for f in e.get("files", []) if Path(f).exists()]
        if st == "ok":
            b = icon_button("folder.svg", t("h_show") if files else t("h_missing"))
            b.setEnabled(bool(files))
            b.clicked.connect(lambda: self.show_clicked.emit(self.e))
            lay.addWidget(b)
        if st == "queued":
            rm = icon_button("xsmall.svg", t("h_remove"))
            rm.clicked.connect(lambda: self.remove_clicked.emit(self.e))
            lay.addWidget(rm)
        self.more = icon_button("more.svg", t("h_more"))
        self.more.clicked.connect(self._menu_from_button)
        lay.addWidget(self.more)
        self.btns = [b for b in self.findChildren(QPushButton)]
        for b in self.btns:
            b.installEventFilter(self)

    def _menu_from_button(self):
        self.pressed.emit(self)
        self.menu_requested.emit(self, self.more.mapToGlobal(QPoint(0, self.more.height() + 4)))

    def _usable_btns(self) -> list:
        return [b for b in self.btns if b.isEnabled() and b.isVisible()]

    def keyPressEvent(self, ev):
        k = ev.key()
        if k in (Qt.Key_Up, Qt.Key_Down):
            self.step.emit(self, -1 if k == Qt.Key_Up else 1)
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            self.double_clicked.emit(self)
        elif k == Qt.Key_Right and self._usable_btns():
            self._usable_btns()[0].setFocus(Qt.TabFocusReason)
        elif k == Qt.Key_Menu or (k == Qt.Key_F10 and ev.modifiers() & Qt.ShiftModifier):
            self._menu_from_button()
        else:
            super().keyPressEvent(ev)

    def eventFilter(self, obj, ev):
        # arrows inside the row's buttons: Left/Right walk them, Up/Down go to the next entry
        if ev.type() == ev.Type.KeyPress and obj in self.btns:
            k, btns = ev.key(), self._usable_btns()
            if k in (Qt.Key_Left, Qt.Key_Right) and obj in btns:
                i = btns.index(obj) + (1 if k == Qt.Key_Right else -1)
                if i < 0:
                    self.setFocus(Qt.TabFocusReason)  # Left from the first button: back to the entry
                elif i < len(btns):
                    btns[i].setFocus(Qt.TabFocusReason)
                return True
            if k in (Qt.Key_Up, Qt.Key_Down):
                self.step.emit(self, -1 if k == Qt.Key_Up else 1)
                return True
        return super().eventFilter(obj, ev)

    def focusInEvent(self, ev):
        self.pressed.emit(self)  # keyboard focus = selected
        super().focusInEvent(ev)

    def files(self) -> list[str]:
        return [f for f in self.e.get("files", []) if Path(f).exists()]

    def set_selected(self, on: bool):
        self.setProperty("selected", on)
        repolish(self)

    def flash_missing(self):
        """Double-clicked but there's nothing to show: a short red blink instead of a message."""
        self.setProperty("missing", True)
        repolish(self)
        QTimer.singleShot(450, self._unflash)

    def _unflash(self):
        try:
            self.setProperty("missing", False)
            repolish(self)
        except RuntimeError:  # row was rebuilt meanwhile
            pass

    def mousePressEvent(self, ev):
        if ev.button() in (Qt.LeftButton, Qt.RightButton):
            self.pressed.emit(self)
            ev.accept()  # stop here: a press bubbling up to the list would count as 'clicked empty space'
            return
        super().mousePressEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.double_clicked.emit(self)
        else:
            super().mouseDoubleClickEvent(ev)

    def contextMenuEvent(self, ev):
        if ev.reason() == ev.Reason.Keyboard:
            self._menu_from_button()
        else:
            self.menu_requested.emit(self, ev.globalPos())


def _event_time(e: dict, t: Tr) -> str:
    ts = e.get("time", 0)
    status = e.get("status")
    if status not in ("running", "queued", "ok", "failed", "cancelled") or e.get("error") == "err_interrupted":
        return _when(ts, t)
    minutes = max(0, int((time.time() - ts) / 60))
    when = _when(ts, t) if minutes >= 60 else t("event_minutes", n=minutes) if minutes else t("event_now")
    return t("event_" + status, when=when)


def _when(ts: float, t: Tr) -> str:
    d = dt.datetime.fromtimestamp(ts or 0)
    today = dt.date.today()
    if d.date() == today:
        day = t("today")
    elif d.date() == today - dt.timedelta(days=1):
        day = t("yesterday")
    else:
        day = d.strftime("%d.%m.%Y")
    if t.lang == "en":
        if d.date() in (today, today - dt.timedelta(days=1)):
            return f"{day.lower()} at {d:%H:%M}"
        return f"on {day} at {d:%H:%M}"
    return f"{day} {d:%H:%M}"


class HistoryList(QScrollArea):
    show_clicked = Signal(dict)
    log_clicked = Signal(dict)
    remove_clicked = Signal(dict)   # queued: take it out of the queue
    forget_clicked = Signal(dict)   # finished: drop the entry from history (files stay)
    exit_up = Signal()              # Up on the first entry: back to whatever is above the list

    def __init__(self):
        super().__init__()
        self.setObjectName("hlist")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.inner.setObjectName("hinner")
        self.v = QVBoxLayout(self.inner)
        self.v.setContentsMargins(0, 0, 6, 0)
        self.v.setSpacing(2)
        self.setWidget(self.inner)
        self.selected_id: Optional[str] = None
        self.rows: list[HistoryRow] = []
        self.t: Optional[Tr] = None

    _key = None

    def rebuild(self, entries: list[dict], t: Tr, thumb_for: Callable[[str], Path], limit: int = 100,
                fit: bool = False, key=None):
        if key is not None and key == self._key and self.rows:
            return  # nothing changed since the last build: skip re-creating 100 rows
        self._key = key
        # Reuse rows whose entry didn't change: a job finishing used to re-create all 100 rows
        # (~0.3 s frozen). Now only the row that changed is rebuilt.
        cache = getattr(self, "_cache", {})
        new_cache, rows = {}, []
        for e in entries[:limit]:
            thumb = thumb_for(e["id"])
            sig = (repr(sorted(e.items())), t.lang, _event_time(e, t), thumb.exists())
            old = cache.get(e["id"])
            row = old[1] if old and old[0] == sig else None
            if row is None:
                row = HistoryRow(e, t, thumb)
                row.show_clicked.connect(self.show_clicked)
                row.log_clicked.connect(self.log_clicked)
                row.remove_clicked.connect(self.remove_clicked)
                row.pressed.connect(self.select)
                row.double_clicked.connect(self._open_row)
                row.menu_requested.connect(self._menu)
                row.step.connect(self._step)
            new_cache[e["id"]] = (sig, row)
            rows.append(row)
        keep = {id(r) for r in rows}
        fw = QApplication.focusWidget()
        had_focus = fw is not None and self.isAncestorOf(fw)
        while self.v.count():
            w = self.v.takeAt(0).widget()
            if w and id(w) not in keep:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._cache = new_cache
        if not entries:
            empty = muted()
            empty.setText(t("no_history"))
            empty.setAlignment(Qt.AlignCenter)
            empty.setMinimumHeight(60)
            self.v.addWidget(empty)
        self.t = t
        for row in rows:
            if row.property("selected") != (row.e["id"] == self.selected_id):
                row.set_selected(row.e["id"] == self.selected_id)
            self.v.addWidget(row)
        self.rows = rows
        if had_focus:  # a job finished while you were arrowing through the list: stay where you were
            sel = next((r for r in rows if r.e["id"] == self.selected_id), None)
            if sel:
                sel.setFocus(Qt.TabFocusReason)
            else:  # your entry is gone: nothing selected, nothing focused
                self.selected_id = None
                self.window().setFocus(Qt.OtherFocusReason)
        self.v.addStretch(1)
        if fit:  # exactly as tall as its rows: the page scrolls, not this list
            h = sum(r.sizeHint().height() for r in rows) + self.v.spacing() * max(0, len(rows) - 1) + 2
            self.setFixedHeight(max(h, 10))

    def enter(self) -> bool:
        """Down from the control above: focus the first entry."""
        if not self.rows or not self.isVisible():
            return False
        self.focus_row(self.rows[0])
        return True

    def focus_row(self, row: HistoryRow):
        row.setFocus(Qt.TabFocusReason)
        w = self.parentWidget()
        self.ensureWidgetVisible(row, 0, 8)
        while w is not None:  # the 15-minute list sits inside the page's own scroll area
            if isinstance(w, QScrollArea):
                w.ensureWidgetVisible(row, 0, 24)
            w = w.parentWidget()

    def _step(self, row: HistoryRow, d: int):
        if row not in self.rows:
            return
        i = self.rows.index(row) + d
        if i < 0:
            self.select(None)
            self.exit_up.emit()
        elif i < len(self.rows):
            self.focus_row(self.rows[i])

    def select(self, row: Optional[HistoryRow]):
        self.selected_id = row.e["id"] if row else None
        for r in self.rows:
            r.set_selected(r is row)

    def _open_row(self, row: HistoryRow):
        self.select(row)
        if row.e.get("status") == "ok" and row.files():
            self.show_clicked.emit(row.e)
        else:
            row.flash_missing()

    def _menu(self, row: HistoryRow, pos: QPoint):
        t, e = self.t, row.e
        st, files = e.get("status"), row.files()
        src = e.get("source") or ""
        m = QMenu(self)
        a = m.addAction(QIcon(asset("folder.svg")), t("show_folder"), lambda: self.show_clicked.emit(e))
        a.setEnabled(st == "ok" and bool(files))
        a = m.addAction(t("h_open"), lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(files[0])))
        a.setEnabled(st == "ok" and bool(files))
        m.addSeparator()
        if src.startswith(("http://", "https://")):
            m.addAction(QIcon(asset("link.svg")), t("h_copy_link"), lambda: QApplication.clipboard().setText(src))
        if files:
            m.addAction(t("h_copy_path"), lambda: QApplication.clipboard().setText(
                "\n".join(str(Path(f)) for f in files)))
        if st != "queued":
            m.addAction(QIcon(asset("doc.svg")), t("h_view_log"), lambda: self.log_clicked.emit(e))
        m.addSeparator()
        if st == "queued":
            m.addAction(t("h_remove"), lambda: self.remove_clicked.emit(e))
        else:
            a = m.addAction(t("h_forget"), lambda: self.forget_clicked.emit(e))
            a.setEnabled(st != "running")
        self.exec_menu(m, pos)

    @staticmethod
    def exec_menu(m: QMenu, pos: QPoint):
        m.exec(pos)


# --------------------------------------------------------------------------- confetti

def animations_on() -> bool:
    """Windows' 'Animation effects' setting (Accessibility > Visual effects). Off means no confetti."""
    if not engine.IS_WIN:
        return True
    try:
        import ctypes
        on = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # SPI_GETCLIENTAREAANIMATION
        return bool(on.value)
    except Exception:
        return True


class Confetti(QWidget):
    """A small fan of gold flecks emerging from the middle of the result card."""
    COLORS = ("#FFAC25", "#FFCA32", "#FFDA42", "#FFE372", "#FFD027")
    LIFE = 2.05

    def __init__(self, parent: QWidget, box: QRect, count: int = 40):
        super().__init__(parent)
        import random
        from PySide6.QtCore import QElapsedTimer

        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        spread = box.width() * 0.39
        headroom = min(96.0, max(0.0, box.top() - 6.0), box.width() * 0.16)
        if headroom < 12:
            self.deleteLater()
            return
        # Limit repaints to the burst, including a little room below the card.
        self.setGeometry(box.adjusted(0, -int(headroom) - 6, 0, 48))
        self.box = QRectF(box.translated(-self.pos()))
        card = QPainterPath()
        card.addRoundedRect(self.box, 16, 16)
        bounds = QPainterPath()
        bounds.addRect(QRectF(self.rect()))
        self.outside = bounds.subtracted(card)

        self.bits = []
        for i in range(count):
            # Stratify the fan so both sides fill out even in a small burst.
            lane = 2 * (i + random.random()) / count - 1
            height = headroom * random.uniform(0.43, 1.0) * (1 - 0.38 * lane ** 2)
            self.bits.append({
                "offset": random.uniform(-0.035, 0.035) * box.width(),
                "reach": lane * spread,
                "height": height,
                "peak": 0.29 + 0.002 * height + random.uniform(-0.06, 0.06),
                "delay": random.uniform(0, 0.095),
                "phase": random.uniform(0, 6.28),
                "spin": random.uniform(-230, 230),
                "size": random.uniform(3.0, 5.2),
                "length": random.uniform(1.5, 2.1) if i % 4 == 0 else 1.0,
                "color": QColor(random.choice(self.COLORS)),
                "end": random.uniform(1.42, 1.93),
            })
        self.t = 0.0
        self.clock = QElapsedTimer()
        self.clock.start()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)
        self.show()
        self.raise_()

    def _tick(self):
        self.t = self.clock.elapsed() / 1000
        if self.t >= self.LIFE:
            self.timer.stop()
            self.hide()
            self.deleteLater()
        else:
            self.update()

    def paintEvent(self, event):
        import math

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for b in self.bits:
            age = self.t - b["delay"]
            if not 0 < age < b["end"]:
                continue
            # Fast initial spread, then air resistance and a gentle sideways flutter.
            fall = max(0.0, age - b["peak"])
            spread = 1 - math.exp(-3.2 * age)
            drift = 9 * math.sin(7 * age + b["phase"]) * min(1.0, fall * 2)
            x = self.box.center().x() + b["offset"] + b["reach"] * spread + drift
            y = self.box.top() - b["height"]
            if fall:
                # Accelerate into a slow terminal speed instead of plunging off screen.
                y += (self.box.height() + b["height"] + 34) * (fall - 0.18 * (1 - math.exp(-fall / 0.18)))
            else:
                y += (b["height"] + 8) * (1 - age / b["peak"]) ** 2

            p.save()
            # Switch layers at the apex, while the piece is clear of the card.
            if not fall:
                p.setClipPath(self.outside)
            p.setOpacity(min(1.0, (b["end"] - age) / 0.46))
            p.translate(x, y)
            p.rotate(b["phase"] * 57.3 + b["spin"] * age)
            size = b["size"]
            width = size * b["length"]
            height = size * (0.55 + 0.45 * abs(math.cos(age * 8 + b["phase"])))
            p.setBrush(b["color"])
            p.drawRoundedRect(QRectF(-width / 2, -height / 2, width, height), height / 2, height / 2)
            p.restore()
        p.end()
