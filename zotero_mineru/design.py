"""PaperSail visual identity and reusable Qt components. No system font or theme changes."""
from __future__ import annotations

import struct
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QDir, QEvent, QIODevice, QPersistentModelIndex, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPalette
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QFormLayout, QFrame, QGroupBox, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeView,
                               QTreeWidget, QVBoxLayout, QWidget)

from .appearance import DARK, DARK_COLORS, LIGHT_COLORS, STYLE

NAME = "文舟 PaperSail"
_dark = False


def color(role):
    return (DARK_COLORS if _dark else LIGHT_COLORS)[role]


QDir.addSearchPath("papersail", str(Path(__file__).resolve().parent))

# A folded page, a second sail and a two-tone paper hull. Keep the silhouette clear down to 16 px.
MARK = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="512" height="512">
<defs><linearGradient id="sea" x1="0" y1="0" x2="0.94" y2="1">
<stop stop-color="#50b5ff"/><stop offset="0.55" stop-color="#007aff"/><stop offset="1" stop-color="#0057ce"/>
</linearGradient></defs>
<rect x="3" y="3" width="122" height="122" rx="30" fill="url(#sea)"/>
<path d="M21 78 L68 18 Q70 15 70 20 L70 67 Z" fill="#ffffff"/>
<path d="M21 78 L51 59 L70 67 Z" fill="#b5dcff"/>
<path d="M77 36 L104 72 L77 67 Z" fill="#d5ebff"/>
<path d="M16 85 L69 74 L112 81 L88 104 L41 104 Z" fill="white"/>
<path d="M16 85 L69 91 L112 81 L88 104 L41 104 Z" fill="#98ccff"/>
<path d="M69 91 L112 81 L88 104 Z" fill="#d6edff"/>
</svg>"""

STROKES = {
    "moon": "M21 13a9 9 0 0 1-10-10 9 9 0 1 0 10 10Z",
    "sun": "M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M19 5l-1.4 1.4M6.4 17.6L5 19",
    "terminal": "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM6 9l3 3-3 3m6 0h5",
    "books": "M4 4v16m4-16v16m4-14v14M15 4l5 15",
    "map": "M4 7l5-3 6 3 5-3v13l-5 3-6-3-5 3z M9 4v13m6-10v13",
    "help": "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9.6 9a2.6 2.6 0 1 1 4 2.2Q12 12 12 13.5M12 17h.01",
    "settings": "M3 6h4m4 0h10M3 12h10m4 0h4M3 18h3m4 0h11M7 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0M13 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
    "refresh": "M20 4v5h-5M4 20v-5h5M20 9a8.5 8.5 0 0 0-16 0m0 6a8.5 8.5 0 0 0 16 0",
    "search": "M16.5 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0M15.3 15.3L21 21",
    "folder": "M3 6Q3 4 5 4h5l2.5 3H19Q21 7 21 9v9q0 2-2 2H5q-2 0-2-2zM3 10h18",
    "summary": "M10 4Q10.8 11.3 18 12Q10.8 12.7 10 20Q9.2 12.7 2 12Q9.2 11.3 10 4ZM18 2v6m-3-3h6M19 16v4m-2-2h4",
    "translate": "M3 6h12M9 3v3m3 0q-1 8-9 11m2-8q2.5 4 6 5M12 21l5-12 5 12m-8-4h6",
    "play": "M6 4L20 12 6 20Z",
    "pause": "M8 5v14M16 5v14",
    "stop": "M5 5h14v14H5z",
    "columns": "M3 5h18v14H3zM9 5v14m6-14v14",
    "more": "M5 12h.1M12 12h.1M19 12h.1",
    "file": "M5 3h9l5 5v13H5zM14 3v6h5M8.5 13h7m-7 3h5",
    "export": "M13 4h7v7m0-7-9 9M9 5H4v15h15v-5",
    "trash": "M3 6h18m-12 0V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
    "log": "M3 12h5l3-8 3 16 3-8h4",
    "save": "M4 3h13l4 4v14H4zM8 3v6h8V3M8 21v-7h9v7",
    "cloud": "M7 18a5 5 0 0 1-1-10 6.5 6.5 0 0 1 12 1 4.5 4.5 0 0 1 0 9z",
    "link": "M9 15l6-6M8 10l-3 3a4.3 4.3 0 0 0 6 6l3-3M10 8l3-3a4.3 4.3 0 0 1 6 6l-3 3",
    "tick": "M5 12l4 4L19 6",
    "down": "M6 9l6 6 6-6",
}


def raster(svg, size):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("Invalid vector icon")
    painter = QPainter(pix)
    renderer.render(painter)
    painter.end()
    return pix


@lru_cache(maxsize=1)
def app_icon():
    icon = QIcon()
    for n in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256, 512):
        icon.addPixmap(raster(MARK, n))
    return icon


def write_brand(folder: Path):
    """Make a Windows ICO containing PNG frames for both Explorer and the small tray icon."""
    (folder / "PaperSail.svg").write_text(MARK, encoding="utf-8")
    if not raster(MARK, 512).save(str(folder / "PaperSail.png")):
        raise OSError("Cannot save PaperSail.png")
    sizes = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
    header = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    frames = bytearray()
    for n in sizes:
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not raster(MARK, n).save(buf, "PNG"):
            raise OSError("Cannot create ICO frame")
        png = bytes(buf.data())
        header += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(png),
                              6 + 16 * len(sizes) + len(frames))
        frames.extend(png)
    (folder / "app.ico").write_bytes(header + frames)


def icon(name, stroke=None):
    return _icon(name, stroke or color("icon"), color("action"))


@lru_cache(maxsize=128)
def _icon(name, normal, selected):
    image = QIcon()
    for state, stroke in ((QIcon.State.Off, normal), (QIcon.State.On, selected)):
        width = 3.6 if name in ("more", "pause") else 1.8
        fill = stroke if name == "play" else "none"
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">'
               f'<path d="{STROKES[name]}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        for size in (16, 17, 18, 20, 21, 24, 26, 30, 32, 34, 40, 43, 48, 51, 60, 68):
            image.addPixmap(raster(svg, size), QIcon.Mode.Normal, state)
    return image


def label(text, role="muted"):
    widget = QLabel(text)
    widget.setObjectName(role)
    return widget


def button(text, glyph, slot=None, role="", hint=""):
    btn = QPushButton(text)
    btn.setObjectName(role)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    stroke = {"primary": "#ffffff", "scan": color("action")}.get(role)
    btn.setProperty("glyph", glyph)
    btn.setIcon(icon(glyph, stroke))
    btn.setIconSize(QSize(17, 17))
    if slot:
        btn.clicked.connect(slot)
    if hint:
        btn.setToolTip(hint)
        btn.setAccessibleName(hint)
    return btn


def search_box(hint, slot):
    edit = QLineEdit()
    edit.setObjectName("search")
    edit.addAction(icon("search", "#929297"), QLineEdit.ActionPosition.LeadingPosition)
    edit.setPlaceholderText(hint)
    edit.setClearButtonEnabled(True)
    edit.textChanged.connect(slot)
    return edit


def _paint_card(widget):
    # Two soft edges below the surface. Never rasterize the enclosed tree or form.
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    rect = QRectF(widget.rect()).adjusted(3.5, 2.5, -3.5, -4.5)
    painter.setPen(Qt.PenStyle.NoPen)
    for spread, alpha in ((1.5, 5), (0.5, 9)):
        painter.setBrush(QColor(0, 0, 0, alpha * (3 if _dark else 1)))
        painter.drawRoundedRect(rect.adjusted(-spread, 1-spread, spread, 1+spread), 14, 14)
    painter.setBrush(QColor(color("surface")))
    painter.setPen(QPen(QColor(color("hairline")), 1))
    painter.drawRoundedRect(rect, 13, 13)
    painter.end()


class Card(QFrame):
    def paintEvent(self, event):
        _paint_card(self)


class SettingsGroup(QGroupBox):
    """Draw dividers from the actual layout, including dynamically hidden fields."""
    def paintEvent(self, event):
        _paint_card(self)
        super().paintEvent(event)
        form = self.layout()
        painter = QPainter(self)
        painter.setPen(QColor(color("hairline")))
        previous = None
        for row in range(form.rowCount()):
            items = [form.itemAt(row, slot) for slot in QFormLayout.ItemRole]
            visible = [item.geometry() for item in items if item and not item.isEmpty()]
            if not visible:
                continue
            top = min(r.top() for r in visible)
            label = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            standalone = any(i and isinstance(i.widget(), Switch) for i in items)
            if previous is not None and top - previous >= 10 and (standalone or (label and not label.isEmpty())):
                y = (previous + top) // 2
                painter.drawLine(24, y, self.width()-24, y)
            previous = max(r.bottom() for r in visible)
        painter.end()


class Switch(QCheckBox):
    """A labelled, keyboard-accessible on/off setting. Lists still use square checkboxes."""
    def __init__(self, text):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 50, max(24, self.fontMetrics().height()+4))

    def minimumSizeHint(self):
        return self.sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.5)
        painter.setPen(QColor(color("ink")))
        painter.drawText(self.rect().adjusted(0, 0, -42, 0), Qt.AlignmentFlag.AlignVCenter, self.text())
        track = QRectF(self.width()-36, (self.height()-20)/2, 34, 20)
        if self.hasFocus():
            painter.setPen(QColor(color("blue")))
            painter.drawRoundedRect(track.adjusted(-1.5, -1.5, 1.5, 1.5), 12, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color("blue" if self.isChecked() else "track")))
        painter.drawRoundedRect(track, 10, 10)
        painter.setBrush(Qt.GlobalColor.white)
        painter.drawEllipse(QRectF(track.left() + (16 if self.isChecked() else 2), track.top()+2, 16, 16))
        painter.end()


def panel(name="panel", margins=(18, 16, 18, 16)):
    widget = Card() if name == "panel" else QFrame()
    widget.setObjectName(name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(12)
    return widget, layout


class SettingsPage(QWidget):
    def ensureWidgetVisible(self, widget, xmargin=50, ymargin=50):
        self.scroll.ensureWidgetVisible(widget, xmargin, ymargin)


class SailMark(QWidget):
    """Select a fresh resolution from the icon every time the display DPI changes."""
    def __init__(self, size):
        super().__init__()
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        app_icon().paint(painter, self.rect())
        painter.end()


class HighlightRows:
    """Draw one rounded outline across columns, including the tree indentation."""
    def __init__(self):
        self._hover = QPersistentModelIndex()
        super().__init__()
        self.setMouseTracking(True)

    def viewportEvent(self, event):
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.Leave):
            hit = QPersistentModelIndex()
            if event.type() == QEvent.Type.MouseMove:
                hit = QPersistentModelIndex(self.indexAt(event.position().toPoint()).siblingAtColumn(0))
            if hit != self._hover:
                self._hover = hit
                self.viewport().update()
        return super().viewportEvent(event)

    def drawRow(self, painter, option, index):
        selected = self.selectionModel().isSelected(index)
        if selected or index == self._hover:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor(color("selection" if selected else "rowHover")))
            painter.setPen(Qt.PenStyle.NoPen)
            rect = QRectF(.5, option.rect.top()+.5, self.viewport().width()-1, option.rect.height()-1)
            painter.drawRoundedRect(rect, 8, 8)
            painter.restore()
        super().drawRow(painter, option, index)
        if selected:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(color("blue")), 1))
            painter.drawRoundedRect(rect, 8, 8)
            painter.restore()


class CollectionTitle(QLabel):
    """Keep the full name available to the layout, tooltip and accessibility tools."""
    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("section")
        self.setTextFormat(Qt.TextFormat.PlainText)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, rect.width())
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(rect, self.alignment(), text)


class ItemTree(HighlightRows, QTreeWidget):
    pass


class PaperTable(HighlightRows, QTreeView):
    """Show a useful empty state in the table viewport, leaving the header available."""
    def __init__(self):
        super().__init__()
        self.empty = QWidget(self.viewport())
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        stack = QVBoxLayout(self.empty)
        stack.setSpacing(9)
        stack.addStretch()
        image = SailMark(48)
        self.empty_title = label("选择一个文献分类", "emptyTitle")
        self.empty_hint = label("在左侧勾选分类，即可查看论文与附件。")
        for w in (image, self.empty_title, self.empty_hint):
            stack.addWidget(w, alignment=Qt.AlignmentFlag.AlignHCenter)
        stack.addStretch()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.viewport().rect())

    def show_placeholder(self, count, total, scoped):
        self.empty.setVisible(count == 0)
        if not count:
            title, hint = ("没有匹配的论文", "更换关键词或清除状态筛选。") if total else (
                ("这里还没有论文", "检查 Zotero 连接或尝试其他分类。") if scoped else
                ("选择一个文献分类", "点分类名浏览论文，勾选方框可批量处理。"))
            self.empty_title.setText(title)
            self.empty_hint.setText(hint)
            self.empty.setGeometry(self.viewport().rect())


def status_tone(text):
    """Use the same colour for the same state across conversion, summary and translation."""
    if any(word in text for word in ("失败", "不可用", "移除")):
        return "error"
    if text.startswith(("已有", "已完成")):
        return "done"
    if "排队" in text:
        return "queued"
    if text.startswith(("等待", "待更新", "已暂停", "暂停")):
        return "waiting"
    if text.startswith(("未", "暂无", "已勾选")):
        return "idle"
    return "active"


class PaperDelegate(QStyledItemDelegate):
    """Use a two-line title and restrained status indicators without changing the model or its roles."""
    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 38 if index.internalId() else 60)

    def paint(self, painter, option, index):
        column = index.column()
        if column not in (1, 6, 7, 8) or index.internalId():
            return super().paint(painter, option, index)
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        text, option.text = option.text, ""
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect
        painter.setClipRect(rect)
        font = option.font
        if column == 1:
            title = rect.adjusted(9, 6, -12, -29)
            meta = rect.adjusted(9, 30, -12, -6)
            subtitle = "  ·  ".join(filter(None, (index.siblingAtColumn(c).data() for c in (2, 3))))
            font.setPixelSize(14)
            font.setWeight(font.Weight.DemiBold)
            painter.setFont(font)
            selected = option.state & QStyle.StateFlag.State_Selected
            painter.setPen(QColor(color("action" if selected else "ink")))
            if not subtitle:
                title = rect.adjusted(9, 0, -12, 0)
            painter.drawText(title, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, title.width()))
            font.setPixelSize(12)
            font.setWeight(font.Weight.Normal)
            painter.setFont(font)
            painter.setPen(QColor(color("muted")))
            painter.drawText(meta, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
                subtitle, Qt.TextElideMode.ElideRight, meta.width()))
        else:
            self.paint_status(painter, rect, text, index.data(Qt.ItemDataRole.UserRole + 2))
        painter.restore()

    @staticmethod
    def paint_status(painter, rect, text, percent):
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        if not text or text == "—":
            painter.setPen(QColor(color("muted")))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            return
        tone = status_tone(text)
        bg = color(tone + "Bg")
        fg = color(tone + "Text")
        complete = tone == "done"
        if text == "已勾选":
            text = "已勾选 · 未开始"
        width = min(rect.width() - 6, painter.fontMetrics().horizontalAdvance(text) + (34 if complete else 20))
        pill = QRectF(rect.center().x() - width/2, rect.center().y() - 12, width, 25)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(pill, 7, 7)
        if percent is not None:
            painter.setBrush(QColor(color("blue")))
            painter.drawRoundedRect(QRectF(pill.left()+4, pill.bottom()-3, (width-8)*min(100,max(0,percent))/100, 3), 1, 1)
        if complete:
            painter.setPen(QPen(QColor(fg), 1.4))
            x, y = pill.left()+9, pill.center().y()
            painter.drawLine(x, y, x+3, y+3)
            painter.drawLine(x+3, y+3, x+9, y-3)
            pill.adjust(14, 0, 0, 0)
        painter.setPen(QColor(fg))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter,
                         painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(0, int(pill.width())-6)))


def apply_theme(app, dark):
    global _dark
    if _dark == dark and app.property("paperSailTheme") == ("dark" if dark else "light"):
        return
    _dark = dark
    app.setProperty("paperSailTheme", "dark" if dark else "light")
    palette = app.style().standardPalette()
    roles = QPalette.ColorRole
    for role, key in (
        (roles.Window, "canvas"), (roles.WindowText, "ink"), (roles.Base, "surface"),
        (roles.Text, "ink"), (roles.Button, "surface"), (roles.ButtonText, "secondary"),
        (roles.Link, "action"), (roles.Highlight, "blue"), (roles.PlaceholderText, "placeholder")):
        palette.setColor(role, QColor(color(key)))
    palette.setColor(roles.HighlightedText, QColor("white"))
    app.setPalette(palette)
    app.setStyleSheet(DARK if dark else STYLE)
