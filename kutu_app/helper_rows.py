"""Responsive Settings rows. Only the explanatory column is optional."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .tools import HELPERS
from .widgets import muted


class HelperRow(QWidget):
    def __init__(self, name, callback):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.name = QLabel(HELPERS[name])
        self.name.setObjectName("htitle")
        self.version = muted()
        self.version.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail = muted()
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.dot = QFrame()
        self.dot.setFixedSize(8, 8)
        self.status = QLabel()
        self.status.setObjectName("htitle")
        self.action = QPushButton()
        self.action.setObjectName("secondary")
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.clicked.connect(lambda: callback(name))
        for widget in (self.name, self.version, self.detail, self.dot, self.status, self.action):
            layout.addWidget(widget, int(widget is self.detail))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        # Retain the flexible spacer even when the sentence won't fit.
        self.detail.setText(self.hint if self.detail.fontMetrics().horizontalAdvance(self.hint)
                            <= self.detail.contentsRect().width() else "")

    hint = ""

    def display(self, t, key, helper, state, enabled, managed):
        self.version.setText(helper.version)
        self.status.setText(t("setup_missing" if state == "missing" else "hs_" + state))
        color = {"ready": "#67d6ad", "fallback": "#67d6ad", "checking": "#93c5ff",
                 "updating": "#93c5ff", "broken": "#ff928b", "missing": "#a7a7b0"}.get(state, "#ffc06d")
        self.dot.setStyleSheet(f"background:{color};border-radius:4px")
        self.status.setStyleSheet(f"color:{color}")
        action = {"broken": "hs_repair", "missing": "hs_install", "unknown": "setup_retry",
                  "failed": "setup_retry"}.get(state)
        self.action.setVisible(bool(action and (managed or state in ("unknown", "failed"))))
        self.action.setEnabled(enabled)
        self.action.setText(t(action) if action else "")
        self.action.setAccessibleName(self.action.text() + " " + HELPERS[key])
        if state == "broken" and helper.missing_member:
            hint = t("hint_pair", name=helper.missing_member)
        elif state in ("unknown", "failed", "staged", "fallback", "broken"):
            hint = t("hint_" + state, v=helper.staged)
        elif state == "deferred":
            hint = t("helper_deferred")
        else:
            hint = t("setup_" + key.replace("-", ""))
        self.hint = hint
        self.setToolTip(hint)
        self.status.setAccessibleDescription(hint)
        self.fit()


class HelperRows(QWidget):
    def __init__(self, callback):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.rows = {}
        for key in HELPERS:
            if self.rows:
                divider = QFrame()
                divider.setFixedHeight(1)
                divider.setStyleSheet("background:rgba(255,255,255,23);border:none")
                layout.addWidget(divider)
            self.rows[key] = HelperRow(key, callback)
            layout.addWidget(self.rows[key])

    def align(self):
        rows = self.rows.values()
        height = max(max(r.action.sizeHint().height(), r.status.sizeHint().height()) for r in rows)
        left = max(r.name.sizeHint().width() + r.version.sizeHint().width() for r in rows) + 12
        right = max(r.status.sizeHint().width() + (0 if r.action.isHidden() else
                    9 + r.action.sizeHint().width()) for r in rows)
        for r in rows:
            r.setFixedHeight(height)
            r.version.setFixedWidth(left - r.name.sizeHint().width())
            r.status.setFixedWidth(right - (0 if r.action.isHidden() else 9 + r.action.sizeHint().width()))
            r.layout().activate()
            r.fit()
