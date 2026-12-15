"""Kutu's look. Dark, warm, calm: orange is reserved for the brand mark, icons and the one
action that matters on each screen. Everything else is neutral."""
from pathlib import Path

BG = "#0F0F11"
SURFACE = "#17171A"
RAISED = "#1F1F23"
RAISED_HI = "#28282D"
LINE = "rgba(255,255,255,0.07)"
TEXT = "#EDEDEF"
MUTED = "#8E8E99"
FAINT = "#5E5E68"      # disabled things and hairlines only
SUBTLE = "#85858F"     # small secondary text: ≥4.5:1 on every surface we use
ACCENT = "#FF9F1C"
ACCENT_HI = "#FFB24A"
ACCENT_LO = "#F28A00"
TINT = "rgba(255,159,28,0.11)"
GREEN = "#5FD49A"
RED = "#FF6B6B"


def load_fonts(assets: str):
    from PySide6.QtGui import QFontDatabase
    for f in sorted((Path(assets) / "fonts").glob("*.otf")):
        QFontDatabase.addApplicationFont(str(f))


def use_clear_letters(app):
    """Inter's capital I with small serifs (OpenType cv08), so I, l and 1 look different: "Illinois", "İptal".
    Set on the app's font, it reaches every widget through the stylesheet, titles included."""
    from PySide6.QtGui import QFont
    f = QFont(app.font())
    f.setFeature(QFont.Tag("cv08"), 1)
    app.setFont(f)


def dark_palette():
    """Qt's own default colours are light; anything Qt paints itself before our styles apply
    (snapshots, new windows for a frame) should be dark too."""
    from PySide6.QtGui import QColor, QPalette
    p = QPalette()
    for role, c in ((QPalette.Window, BG), (QPalette.Base, SURFACE), (QPalette.AlternateBase, RAISED),
                    (QPalette.Button, RAISED), (QPalette.WindowText, TEXT), (QPalette.Text, TEXT),
                    (QPalette.ButtonText, TEXT), (QPalette.ToolTipBase, RAISED), (QPalette.ToolTipText, TEXT),
                    (QPalette.Highlight, ACCENT), (QPalette.HighlightedText, "#111111")):
        p.setColor(role, QColor(c))
    return p


def build_qss(assets: str) -> str:
    a = assets.replace("\\", "/")
    return f"""
* {{ font-family: "Inter", "Segoe UI", sans-serif; font-size: 10pt; color: {TEXT}; }}
QMainWindow, #root, QDialog, QMessageBox {{ background: {BG}; }}
#root {{
    background: qradialgradient(cx:0.12, cy:-0.15, radius:1.1, fx:0.12, fy:-0.15,
                                stop:0 #22190F, stop:0.45 #131215, stop:1 {BG});
}}
QToolTip {{ background: {RAISED_HI}; color: {TEXT}; border: none; padding: 6px 8px; border-radius: 6px; }}

/* ---------- type ---------- */
#wordmark {{ font-family: "Inter Display"; font-size: 19pt; font-weight: 800; color: {TEXT}; }}
#pageTitle {{ font-family: "Inter Display"; font-size: 17pt; font-weight: 700; }}
#bigTitle {{ font-family: "Inter Display"; font-size: 17pt; font-weight: 700; }}
#sectionTitle {{ font-size: 10.5pt; font-weight: 600; color: {TEXT}; }}
#fieldLabel {{ font-size: 7.5pt; font-weight: 600; color: {SUBTLE}; letter-spacing: 0.8px; }}
#muted {{ color: {MUTED}; }}
#tiny {{ font-size: 8.5pt; color: {SUBTLE}; }}
#note {{ font-size: 8.5pt; color: {ACCENT_HI}; background: {TINT}; border-radius: 8px; padding: 8px 10px; }}

/* ---------- surfaces ---------- */
#card {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 18px; }}
#preview {{ background: {RAISED}; border: none; border-radius: 14px; }}
#plist {{ background: {RAISED}; border: none; border-radius: 14px; }}
#plist QComboBox, #plist QLineEdit {{ background: {RAISED_HI}; }}
#plist QComboBox:hover, #plist QLineEdit:hover {{ background: #303036; }}
#plist QLineEdit {{ min-height: 36px; border-radius: 10px; }}
#banner {{ background: {TINT}; border: 1px solid rgba(255,159,28,0.22); border-radius: 14px; }}
#bannerUrl {{ color: {ACCENT_HI}; font-weight: 600; }}
#hthumb {{ background: {RAISED_HI}; border-radius: 8px; }}

/* ---------- inputs ---------- */
QLineEdit {{
    background: {RAISED}; border: 1px solid transparent; border-radius: 12px;
    padding: 0 12px; min-height: 44px; selection-background-color: {ACCENT}; selection-color: #111;
}}
QLineEdit:hover {{ background: {RAISED_HI}; }}
QLineEdit:focus {{ border-color: rgba(255,159,28,0.55); background: {RAISED}; }}
#urlField {{ font-size: 10.5pt; min-height: 50px; border-radius: 14px; }}

QComboBox {{
    background: {RAISED}; border: none; border-radius: 10px; padding: 8px 12px; min-width: 70px;
}}
QComboBox:hover {{ background: {RAISED_HI}; }}
QComboBox:disabled {{ color: {FAINT}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{a}/arrow.svg"); width: 10px; height: 6px; }}
QComboBox QAbstractItemView {{
    background: {RAISED_HI}; border: 1px solid {LINE}; border-radius: 10px; padding: 4px; outline: none;
    selection-background-color: rgba(255,255,255,0.08); selection-color: {TEXT};
}}
#avCombo {{ combobox-popup: 0; }}
#avCombo QAbstractItemView::item {{ min-height: 26px; padding: 0 8px; border-radius: 6px; }}
#avCombo QAbstractItemView::item:selected {{ background: rgba(255,255,255,0.08); color: {TEXT}; }}

QCheckBox {{ spacing: 9px; }}
QCheckBox::indicator {{ width: 17px; height: 17px; border-radius: 5px; border: 1px solid {FAINT}; background: transparent; }}
QCheckBox::indicator:hover {{ border-color: {MUTED}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{a}/check.svg"); }}
QCheckBox:disabled {{ color: {FAINT}; }}

/* ---------- buttons ---------- */
QPushButton {{ border: none; border-radius: 10px; padding: 8px 14px; background: transparent; }}
QPushButton#primary {{
    border-radius: 14px; min-height: 52px; padding: 0 18px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {ACCENT_HI}, stop:1 {ACCENT_LO});
}}
QPushButton#primary {{ color: #1A1206; font-size: 11pt; font-weight: 700; }}  /* plain-text ones (setup) */
QPushButton#primary:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #FFC067, stop:1 #FF9A1A); }}
QPushButton#primary:pressed {{ background: {ACCENT_LO}; }}
QPushButton#primary:disabled {{ background: {RAISED_HI}; color: {MUTED}; }}
QPushButton#primary[done="true"] {{ background: {RAISED}; border: 1px solid rgba(95,212,154,0.35); }}
QPushButton#primary[done="true"]:hover {{ background: {RAISED_HI}; }}
QPushButton#primary[done="true"] QLabel#primaryMain {{ color: {GREEN}; }}
QPushButton#primary[done="true"] QLabel#primaryDetail {{ color: {MUTED}; }}
QPushButton#primary[warn="true"] {{ background: #4A2222; border: 1px solid rgba(255,107,107,0.6); }}
QPushButton#primary[warn="true"] QLabel#primaryMain {{ color: #FFB4B4; }}
#primaryMain {{ color: #1A1206; font-size: 11pt; font-weight: 700; background: transparent; }}
#primaryMain:disabled {{ color: {FAINT}; }}
#primaryDetail {{ color: rgba(26,18,6,0.62); font-size: 10pt; font-weight: 600; background: transparent; }}
#primaryDetail:disabled {{ color: {FAINT}; }}
QPushButton#primarySmall {{
    background: {ACCENT}; color: #1A1206; font-weight: 700; padding: 8px 16px;
}}
QPushButton#primarySmall:hover {{ background: {ACCENT_HI}; }}
QPushButton#primarySmall:disabled {{ background: {RAISED_HI}; color: {FAINT}; }}
QPushButton#secondary {{ background: {RAISED}; font-weight: 600; padding: 9px 16px; }}
QPushButton#secondary:hover {{ background: {RAISED_HI}; }}
QPushButton#secondary:disabled {{ color: {FAINT}; }}
QPushButton#ghost {{ color: {MUTED}; padding: 8px 8px; }}
QPushButton#ghost:hover {{ color: {TEXT}; }}
QPushButton#link {{ color: {MUTED}; padding: 2px 2px; }}
QPushButton#link:hover, QPushButton#link:checked {{ color: {ACCENT_HI}; background: transparent; }}
QPushButton#link:disabled {{ color: {FAINT}; }}
QPushButton#rowLink {{ color: {TEXT}; background: transparent; border: none; padding: 2px 0; text-align: left; }}
QPushButton#rowLink:hover {{ color: {ACCENT_HI}; }}
QPushButton#rowIcon {{ background: transparent; border: none; border-radius: 7px; padding: 0; }}
QPushButton#rowIcon:hover {{ background: {RAISED_HI}; }}
QPushButton#supportLink {{ color: {SUBTLE}; background: transparent; border: none; padding: 2px 8px; font-size: 9pt; }}
QPushButton#supportLink:hover {{ color: {ACCENT_HI}; }}
#updBar {{ background: rgba(255,159,28,0.08); border: 1px solid rgba(255,159,28,0.28); border-radius: 10px; }}
#updDot {{ color: {ACCENT}; font-size: 8pt; }}
#updText {{ color: {TEXT}; font-weight: 600; }}
QPushButton#updGo {{ background: {ACCENT}; color: #1A1206; font-weight: 700; border: none; border-radius: 7px; padding: 5px 14px; }}
QPushButton#updGo:hover {{ background: {ACCENT_HI}; }}
QPushButton#updGo:disabled {{ background: rgba(255,159,28,0.25); color: {MUTED}; }}
QPushButton#chip {{
    background: {RAISED}; border-radius: 14px; padding: 5px 13px; font-size: 8.5pt; font-weight: 700; color: {MUTED};
}}
QPushButton#chip:hover {{ color: {TEXT}; background: {RAISED_HI}; }}
QPushButton#back {{ background: {RAISED}; border-radius: 12px; padding: 0; min-width: 38px; max-width: 38px; min-height: 38px; max-height: 38px; }}
QPushButton#back:hover {{ background: {RAISED_HI}; }}
QPushButton#iconBtn {{ background: transparent; border-radius: 9px; padding: 0; min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; }}
QPushButton#iconBtn:hover {{ background: {RAISED_HI}; }}
QPushButton#iconBtn:disabled {{ background: transparent; }}
QPushButton#iconBtn:checked {{ background: {TINT}; }}
#fitCustom {{ min-height: 0px; max-height: 34px; height: 34px; border-radius: 10px; padding: 0 10px; }}
#cutField {{ min-height: 34px; border-radius: 9px; background: {RAISED_HI}; }}
#cutField[bad="true"], #plist QLineEdit[bad="true"] {{ border-color: rgba(255,107,107,0.85); }}
QPushButton#clearX {{ background: {RAISED_HI}; color: {MUTED}; border-radius: 15px; padding: 0; font-size: 9pt; font-weight: 700; }}
QPushButton#clearX:hover {{ background: #34343A; color: {TEXT}; }}
QScrollArea#page, #pageInner {{ background: transparent; border: none; }}

QPushButton#format {{ background: {RAISED}; font-weight: 600; min-width: 56px; padding: 9px 12px; }}
QPushButton#format:hover {{ background: {RAISED_HI}; }}
QPushButton#format:disabled {{ color: {FAINT}; }}
QPushButton#format:checked {{ background: {RAISED_HI}; color: {ACCENT_HI}; }}

/* segmented control */
#seg {{ background: {RAISED}; border-radius: 12px; }}
QPushButton#segBtn {{ color: {MUTED}; font-weight: 600; padding: 7px 18px; border-radius: 9px; }}
QPushButton#segBtn:hover {{ color: {TEXT}; }}
QPushButton#segBtn:checked {{ background: {RAISED_HI}; color: {TEXT}; }}

/* tiles */
QPushButton#tile {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 18px; padding: 0; }}
QPushButton#tile:hover {{ background: #1C1A18; border-color: rgba(255,159,28,0.35); }}
QPushButton#tile:pressed {{ background: #221E19; }}
#tileChip {{ background: {TINT}; border-radius: 13px; }}
#tileTitle {{ font-size: 10.5pt; font-weight: 700; background: transparent; }}
#tileDesc {{ font-size: 8.5pt; color: {MUTED}; background: transparent; }}

/* history */
QScrollArea#hlist, #hinner {{ background: transparent; border: none; }}
#hrow {{ background: transparent; border-radius: 14px; }}
#hrow {{ border: 1px solid transparent; }}
#hrow:hover {{ background: {SURFACE}; }}
#hrow[selected="true"] {{ background: rgba(255,159,28,0.07); border-color: rgba(255,159,28,0.40); }}
#hrow[missing="true"] {{ background: rgba(255,107,107,0.10); border-color: rgba(255,107,107,0.55); }}
QMenu {{ background: {RAISED_HI}; border: 1px solid rgba(255,255,255,0.10); border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 6px; color: {TEXT}; }}
QMenu::item:selected {{ background: rgba(255,159,28,0.16); }}
QMenu::item:disabled {{ color: {FAINT}; }}
QMenu::icon {{ padding-left: 8px; }}
QMenu#langMenu::item {{ padding: 7px 26px 7px 30px; }}
QMenu#langMenu::indicator {{ width: 14px; height: 14px; left: 10px; }}
QMenu::separator {{ height: 1px; background: rgba(255,255,255,0.08); margin: 5px 6px; }}
#htitle {{ font-weight: 600; }}
#hstatus {{ color: {MUTED}; font-size: 8.5pt; }}
#horig {{ color: {SUBTLE}; font-size: 8.5pt; }}  /* "Original: …" under a custom-named download */
#hstatus[error="true"] {{ color: {RED}; }}
#state {{ color: {MUTED}; font-weight: 600; }}  /* "Not installed": calm grey, nothing has gone wrong yet */
#state[ok="true"] {{ color: {GREEN}; }}
#state[now="true"] {{ color: {ACCENT_HI}; }}

/* drop zone */
#dropzone {{ background: transparent; border: 1.5px dashed rgba(255,255,255,0.12); border-radius: 16px; }}
#dropzone[hover="true"] {{ border-color: rgba(255,159,28,0.6); background: rgba(255,159,28,0.05); }}
#dropTitle {{ font-weight: 600; font-size: 10.5pt; }}

/* status */
#status {{ font-weight: 600; }}
#status[error="true"] {{ color: {RED}; }}
#status[ok="true"] {{ color: {GREEN}; }}
QProgressBar {{ background: {RAISED}; border: none; border-radius: 2px; }}
QProgressBar::chunk {{
    border-radius: 2px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {ACCENT_LO}, stop:1 {ACCENT_HI});
}}
#log {{
    background: #0B0B0D; border: none; border-radius: 10px; padding: 6px;
    font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace; font-size: 8.5pt; color: #A9A9B3;
}}

/* keyboard focus (buttons only take focus from Tab/arrows, never from a mouse click).
   outline: none drops Qt's own square focus rectangle, which Windows adds behind our rounded ring
   as soon as you use the keyboard. */
* {{ outline: none; }}
QPushButton#tile:focus {{ border: 1.5px solid rgba(255,159,28,0.8); background: #1C1A18; }}
QPushButton#format:focus, QPushButton#secondary:focus, QPushButton#segBtn:focus, QPushButton#iconBtn:focus,
QPushButton#chip:focus, QPushButton#back:focus, QPushButton#clearX:focus, QPushButton#primarySmall:focus,
QPushButton#link:focus, QPushButton#ghost:focus {{ border: 1px solid rgba(255,159,28,0.8); }}
QPushButton#primary:focus {{ border: 2px solid rgba(255,255,255,0.85); }}
QComboBox:focus {{ border: 1px solid rgba(255,159,28,0.8); }}
#dropzone:focus {{ border-color: rgba(255,159,28,0.8); }}
#settingRow {{ background: {RAISED}; border-radius: 14px; }}
#toast {{ background: {RAISED_HI}; border: 1px solid rgba(255,255,255,0.10); border-radius: 16px; }}
#frow {{ background: {RAISED}; border: 1px solid transparent; border-radius: 12px; }}
#frow:focus {{ border-color: rgba(255,159,28,0.6); }}
#frow[bad="true"] {{ background: rgba(255,107,107,0.06); }}
#frow QComboBox {{ background: {RAISED_HI}; }}
#frow QComboBox:hover {{ background: #303036; }}
#frow QComboBox[unset="true"] {{ color: {ACCENT}; }}
#frow QComboBox:focus {{ border: 1px solid rgba(255,159,28,0.8); }}
#helpDot {{ color: {MUTED}; border: 1px solid {FAINT}; border-radius: 9px; font-size: 8pt; font-weight: 700; }}
#helpDot:hover {{ color: {TEXT}; border-color: {MUTED}; }}
#helpNote {{ background: rgba(255,159,28,0.06); border: 1px solid rgba(255,159,28,0.22); border-radius: 12px;
    padding: 12px 14px; color: #C9C9D1; font-size: 9pt; }}
#toastMeta {{ color: {ACCENT}; font-size: 8pt; font-weight: 600; letter-spacing: 0.3px; background: transparent; }}
QPushButton#activity {{ background: {RAISED}; border: 1px solid rgba(255,159,28,0.28); border-radius: 12px; padding: 0; }}
QPushButton#activity:hover {{ background: {RAISED_HI}; border-color: rgba(255,159,28,0.5); }}
#activityText {{ font-size: 9pt; font-weight: 600; color: {TEXT}; background: transparent; }}
QProgressBar#miniBar {{ background: rgba(255,255,255,0.08); border: none; border-radius: 1px; }}
QProgressBar#miniBar::chunk {{ background: {ACCENT}; border-radius: 1px; }}

/* Windows dialogs (quit, clear history): real buttons, not transparent text */
QMessageBox QLabel {{ font-size: 10pt; }}
QMessageBox QPushButton {{ background: {RAISED_HI}; font-weight: 600; padding: 8px 18px; min-width: 96px; }}
QMessageBox QPushButton:hover {{ background: #34343A; }}
QMessageBox QPushButton:focus {{ border: 1px solid rgba(255,159,28,0.8); }}
QPushButton#danger {{ background: rgba(255,107,107,0.14); color: #FFA3A3; font-weight: 600; padding: 8px 18px; }}
QPushButton#danger:hover {{ background: rgba(255,107,107,0.24); }}
#settingRow QPushButton#secondary {{ background: {RAISED_HI}; }}
#settingRow QPushButton#secondary:hover {{ background: #34343A; }}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,0.10); border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: rgba(255,255,255,0.18); }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
QScrollBar:horizontal {{ height: 0; }}
"""
