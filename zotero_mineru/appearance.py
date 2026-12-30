"""Shared colour roles for native Qt controls and custom-painted surfaces."""
from string import Template

# Layout, type scale and focus affordances are identical across appearances.
_ROLES = {
    "canvas": ("#f5f5f7", "#1c1c1e"),
    "surface": ("#ffffff", "#2c2c2e"),
    "field": ("#f6f6f8", "#39393c"),
    "hover": ("#ebebef", "#414145"),
    "pressed": ("#e2e2e7", "#49494e"),
    "hairline": ("#e6e6e9", "#404044"),
    "outline": ("#dcdce0", "#505054"),
    "track": ("#c8c8ce", "#626268"),
    "ink": ("#1d1d1f", "#f5f5f7"),
    "secondary": ("#3a3a3c", "#dddddf"),
    "muted": ("#6e6e73", "#aeaeb4"),
    "icon": ("#636369", "#c3c3c8"),
    "placeholder": ("#86868b", "#a1a1a6"),
    "faded": ("#99999f", "#89898f"),
    "blue": ("#007aff", "#0a84ff"),
    "action": ("#006ad9", "#66b3ff"),
    "hoverBlue": ("#0071e3", "#0077ed"),
    "selection": ("#dfedff", "#193c62"),
    "rowHover": ("#eaf3ff", "#25364a"),
    "danger": ("#c63631", "#ff817c"),
    "warning": ("#fff0ee", "#502d2e"),
    # Work list status backgrounds and text, paired for the two appearances.
    "doneBg": ("#d8f5e4", "#183f33"),
    "doneText": ("#10653e", "#83e7b5"),
    "activeBg": ("#c3e0ff", "#104d86"),
    "activeText": ("#08489c", "#c7e4ff"),
    "queuedBg": ("#ffedc2", "#523b14"),
    "queuedText": ("#844500", "#ffcf77"),
    "waitingBg": ("#ede3ff", "#432e61"),
    "waitingText": ("#6331a2", "#dabeff"),
    "idleBg": ("#edf0f4", "#393b42"),
    "idleText": ("#535e70", "#c5ccd9"),
    "errorBg": ("#ffe0dd", "#5b272d"),
    "errorText": ("#ab2527", "#ffaaa8"),
}

LIGHT_COLORS = {name: pair[0] for name, pair in _ROLES.items()}
DARK_COLORS = {name: pair[1] for name, pair in _ROLES.items()}

_SHEET = Template("""
QWidget {
    font-family:"SF Pro Text","Inter","Segoe UI","Microsoft YaHei UI","Microsoft YaHei";
    font-size:13px; color:$ink; selection-background-color:$blue; selection-color:white;
}
QMainWindow, QFrame#shell, QWidget#workspace, QWidget#settingsPage, QScrollArea,
QStackedWidget, QStatusBar, QDialog { background:$canvas; }
QLabel, QCheckBox, QFrame#side, QFrame#panel, QFrame#navigation { background:transparent; }
QFrame#nav { background:$surface; border:0; border-bottom:1px solid $hairline; }
QLabel#brand { font-size:19px; font-weight:700; }
QLabel#wordmark { font-size:16px; font-weight:600; }
QLabel#crumb { color:$muted; font-size:14px; }
QLabel#muted, QLabel#monitor, QStatusBar, QStatusBar QLabel { color:$muted; font-size:12px; }
QLabel#section { font-size:25px; font-weight:700; }
QLabel#sideTitle { font-size:12px; font-weight:600; color:$muted; padding:0 6px; }
QLabel#emptyTitle { font-size:17px; font-weight:600; }
QLabel#count { font-size:12px; font-weight:600; color:$muted; background:$hover; border-radius:11px; padding:0 9px; }
QLabel#connection { background:$field; color:$muted; border-radius:14px; padding:5px 12px; font-size:12px; }
QLabel#connection[alert="true"] { color:$danger; background:$warning; }
QLabel#divider { background:$hairline; }
QTabWidget::pane { border:0; background:transparent; }
QGroupBox { background:transparent; font-size:17px; font-weight:600; border:0; padding:45px 15px 14px; }
QGroupBox::title { subcontrol-origin:margin; subcontrol-position:top left; left:24px; top:15px; color:$ink; }
QPushButton {
    background:$surface; color:$secondary; min-height:20px; padding:5px 11px;
    border:1px solid $outline; border-radius:8px;
}
QPushButton:hover { background:$field; border-color:$track; }
QPushButton:pressed { background:$pressed; }
QPushButton#primary, QPushButton#danger { color:white; background:$blue; border-color:$blue; font-weight:600; padding:6px 14px; }
QPushButton#primary:hover { background:$hoverBlue; border-color:$hoverBlue; }
QPushButton#primary:pressed { background:#005ebd; }
QPushButton#danger { background:#ce3732; border-color:#ce3732; }
QPushButton#danger:hover { background:#b12c28; }
QPushButton#scan, QPushButton#ghost, QPushButton#flat, QPushButton#navItem, QPushButton#sideItem, QPushButton#circle {
    background:transparent; color:$secondary; border:1px solid transparent;
}
QPushButton#scan { padding:3px 5px; font-size:12px; color:$action; }
QPushButton#flat { padding:4px 6px; }
QPushButton#circle { padding:0; border-radius:16px; background:$field; }
QPushButton#navItem, QPushButton#sideItem { text-align:left; padding:7px 10px; }
QPushButton#navItem { font-size:14px; font-weight:500; }
QPushButton#sideItem { padding:5px 10px; }
QPushButton#navItem:hover, QPushButton#flat:hover, QPushButton#ghost:hover, QPushButton#sideItem:hover,
QPushButton#circle:hover, QPushButton#scan:hover { background:$rowHover; }
QPushButton#navItem:checked, QPushButton#sideItem:checked, QPushButton#flat:checked, QPushButton#circle:checked {
    background:$selection; color:$action; border-color:$blue; font-weight:600;
}
QPushButton#iconOnly { padding:5px 8px; }
QPushButton::menu-indicator { width:0; height:0; }
QPushButton:disabled, QPushButton#primary:disabled, QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {
    color:$faded; background:$field; border-color:$hairline;
}
QLineEdit, QComboBox, QSpinBox, QTextEdit {
    background:$field; color:$ink; border:1px solid $hairline; border-radius:7px; padding:5px 9px; min-height:20px;
}
QLineEdit#search { padding:5px 4px; border-radius:9px; }
QFrame#side QLineEdit#search { background:$hover; border-color:transparent; }
QComboBox, QSpinBox { padding-right:24px; }
QComboBox::drop-down { border:0; width:27px; }
QComboBox::down-arrow, QSpinBox::down-arrow { image:url(papersail:down.svg); width:13px; height:13px; }
QSpinBox::up-arrow { image:url(papersail:up.svg); width:13px; height:13px; }
QSpinBox { padding-left:9px; padding-top:4px; padding-bottom:4px; }
QSpinBox::up-button, QSpinBox::down-button { width:24px; border:0; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background:$hover; }
QComboBox QAbstractItemView { background:$surface; selection-background-color:$selection; selection-color:$action; outline:0; }
QLineEdit, QTextEdit, QSpinBox, QComboBox { selection-background-color:$selection; selection-color:$ink; }
QLineEdit:hover, QComboBox:hover, QSpinBox:hover { border-color:$outline; }
QLineEdit:focus, QLineEdit#search:focus, QFrame#side QLineEdit#search:focus, QComboBox:focus, QSpinBox:focus, QTextEdit:focus {
    background:$surface; border-color:$blue;
}
QComboBox QLineEdit, QSpinBox QLineEdit { background:transparent; padding:0; min-height:0; border:0; }
QPushButton:focus, QPushButton#navItem:focus, QPushButton#sideItem:focus, QPushButton#circle:focus, QPushButton#scan:focus {
    border-color:$blue;
}
QCheckBox { spacing:7px; }
QCheckBox::indicator, QTreeView::indicator { width:13px; height:13px; border-radius:4px; border:1px solid $track; background:$surface; }
QCheckBox::indicator:hover, QCheckBox::indicator:focus, QTreeView::indicator:hover { border-color:$blue; }
QCheckBox::indicator:checked, QTreeView::indicator:checked { image:url(papersail:checked.svg); background:$blue; border-color:$blue; }
QCheckBox::indicator:disabled { background:$hover; border-color:$outline; }
QCheckBox::indicator:checked:disabled { background:$track; }
QTreeView { background:$surface; border:0; outline:0; alternate-background-color:$field; selection-background-color:transparent; selection-color:$action; }
QTreeView::item { background:transparent; border:0; padding:4px 2px; min-height:26px; }
QTreeView::item:selected { background:transparent; color:$action; }
QTreeView#papers::item { border-bottom:1px solid $hairline; padding:0 2px; }
QTreeView#papers::item:selected { border-color:transparent; }
QTreeView#folders { background:transparent; }
QTreeView#folders::item { border-radius:7px; color:$secondary; }
QTreeView#folders::item:selected { color:$action; font-weight:600; }
QHeaderView { background:$field; }
QHeaderView::section { background:$field; border:0; border-bottom:1px solid $hairline; padding:8px; color:$muted; font-size:12px; font-weight:600; }
QHeaderView::section:hover { background:$hover; }
QSplitter::handle { background:transparent; }
QStatusBar::item { border:0; }
QMenu { background:$surface; border:1px solid $outline; padding:5px; border-radius:8px; }
QMenu::item { padding:7px 21px 7px 17px; border-radius:5px; }
QMenu::item:selected { color:$action; background:$selection; }
QMenu::item:disabled { color:$faded; }
QMenu::separator { height:1px; background:$hairline; margin:5px; }
QToolTip { border:1px solid $outline; background:$surface; color:$ink; padding:5px; }
QTextBrowser#help { padding:4px 10px; background:$surface; border:0; }
QTextEdit#logs { background:$field; font-size:12px; border:0; }
QScrollBar:vertical { background:transparent; width:8px; margin:0; }
QScrollBar:horizontal { background:transparent; height:8px; margin:0; }
QScrollBar::handle { background:$track; min-height:26px; min-width:26px; border-radius:4px; }
QScrollBar::handle:hover { background:$faded; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }
QProgressBar { background:$hover; border:0; border-radius:6px; text-align:center; }
QProgressBar::chunk { background:$blue; border-radius:6px; }
""")

STYLE = _SHEET.substitute(LIGHT_COLORS)
DARK = _SHEET.substitute(DARK_COLORS)
