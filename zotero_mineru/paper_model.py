"""Virtual paper/attachment tree. Models keep references to the current filtered rows."""
from __future__ import annotations

import re

from PySide6.QtCore import QAbstractItemModel, QModelIndex, QThreadPool, Qt, Signal
from PySide6.QtGui import QColor

from .design import color, icon

Role = Qt.ItemDataRole
NORMAL = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
CHECKABLE = NORMAL | Qt.ItemFlag.ItemIsUserCheckable
LEAF = NORMAL | Qt.ItemFlag.ItemNeverHasChildren
PAPER_ROLE = Role.UserRole
CHILD_ROLE = Role.UserRole + 1
PROGRESS_ROLE = Role.UserRole + 2
SUMMARY_COLUMN, TRANSLATION_COLUMN = 6, 7
HEADERS = ("全选", "论文标题", "作者", "所属分类", "PDF", "Markdown 文件", "AI 总结", "双语 PDF",
           "转换状态", "进度与说明")
KINDS = {"pdf": "PDF 原文", "translation": "译文/双语 PDF", "markdown": "Markdown 全文",
         "summary": "AI 总结卡片", "note": "笔记", "link": "网页链接", "other": "附件"}


def translation_percent(status: str) -> int | None:
    match = re.match(r"翻译中(?: (\d+)%)?", status)
    return int(match[1]) if match and match[1] else 2 if match else None


class PaperModel(QAbstractItemModel):
    """Root indexes have ID 0. A child's ID is its parent row plus one."""
    choice = Signal(str, bool)
    path_ready = Signal(int, int, int, str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.rows = []
        self.first_column = []
        self.positions = {}
        self.progress = {}
        self.paths = {}
        self.generation = 0
        self.path_pool = QThreadPool(self)
        self.path_pool.setMaxThreadCount(2)
        self.path_ready.connect(self._path_ready)

    def rowCount(self, parent=QModelIndex()):
        if not parent.isValid():
            return len(self.rows)
        if parent.column() or parent.internalId():
            return 0
        return len(self.rows[parent.row()].get("children", ()))

    def columnCount(self, parent=QModelIndex()):
        return len(HEADERS)

    def hasChildren(self, parent=QModelIndex()):
        if not parent.isValid():
            return bool(self.rows)
        return (not parent.column() and not parent.internalId()
                and bool(self.rows[parent.row()].get("children")))

    def index(self, row, column, parent=QModelIndex()):
        if not (0 <= column < len(HEADERS) and 0 <= row):
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, 0) if row < len(self.rows) else QModelIndex()
        return self.createIndex(row, column, parent.row() + 1) if row < self.rowCount(parent) else QModelIndex()

    def parent(self, index):
        owner = index.internalId()
        return self.createIndex(owner - 1, 0, 0) if owner else QModelIndex()

    def headerData(self, section, orientation, role=Role.DisplayRole):
        if orientation != Qt.Orientation.Horizontal or not 0 <= section < len(HEADERS):
            return None
        if role == Role.DisplayRole:
            return HEADERS[section]
        if role == Role.TextAlignmentRole and section != 1:
            return Qt.AlignmentFlag.AlignCenter
        if role == Role.ToolTipRole and section == 0:
            return "全选或取消当前筛选结果中的论文，包括滚动区下方的条目。"

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        if index.internalId():
            return LEAF
        return NORMAL if index.column() else self.first_column[index.row()]

    def setData(self, index, value, role=Role.EditRole):
        if role != Role.CheckStateRole or not (self.flags(index) & Qt.ItemFlag.ItemIsUserCheckable):
            return False
        paper = self.rows[index.row()]
        checked = Qt.CheckState(value) == Qt.CheckState.Checked
        if paper["selected"] != checked:
            paper["selected"] = checked
            self.dataChanged.emit(index, index, [role])
            self.choice.emit(paper["key"], checked)
        return True

    def _path(self, parent, row, child):
        if child["kind"] == "note":
            return "笔记（双击在 Zotero 中打开）"
        key = (parent, row)
        if key not in self.paths:
            self.paths[key] = "正在检查附件…"
            generation = self.generation
            resolve = self.window._child_path
            emit = self.path_ready.emit

            def check():
                path = resolve(child)
                emit(generation, parent, row, str(path) if path else "文件不在本机")

            self.path_pool.start(check)
        return self.paths[key]

    def _path_ready(self, generation, parent, row, path):
        if generation != self.generation:
            return
        self.paths[parent, row] = path
        index = self.index(row, 9, self.index(parent, 0))
        self.dataChanged.emit(index, index, [Role.DisplayRole, Role.ToolTipRole])

    def data(self, index, role=Role.DisplayRole):
        if not index.isValid():
            return None
        owner, row, col = index.internalId(), index.row(), index.column()
        if owner:
            child = self.rows[owner - 1]["children"][row]
            if role == CHILD_ROLE:
                return child
            if role == Role.DecorationRole and col == 1:
                return icon("file")
            if role == Role.ForegroundRole and col == 2:
                return QColor(color("muted"))
            if role in (Role.DisplayRole, Role.ToolTipRole):
                if col == 1:
                    name = child.get("filename") or child.get("title") or child["key"]
                    return name if role == Role.DisplayRole else KINDS[child["kind"]] + " · " + name
                if col == 2:
                    return KINDS[child["kind"]]
                if col == 9:
                    return self._path(owner - 1, row, child)
            return None
        paper = self.rows[row]
        if role == PAPER_ROLE:
            return paper["key"]
        if role == Role.CheckStateRole and col == 0 and self.first_column[row] == CHECKABLE:
            return Qt.CheckState.Checked if paper["selected"] else Qt.CheckState.Unchecked
        if role == PROGRESS_ROLE:
            if col == SUMMARY_COLUMN:
                return self.progress.get(paper["key"])
            if col == TRANSLATION_COLUMN:
                return translation_percent(paper.get("translation_status", ""))
        if role == Role.ForegroundRole and col == 5 and not paper["markdowns"] and paper["status"] != "已完成":
            return QColor(color("muted"))
        if role == Role.ToolTipRole:
            if col == 0:
                if paper.get("preview"):
                    return "请先勾选左侧分类"
                actions = self.window._actions(paper)
                if actions:
                    return "勾选后可以：" + "；".join(actions)
                return "已有 Markdown、AI 总结和双语 PDF，无需处理" if paper["markdowns"] else "没有 PDF，无法转换"
            if col == 1:
                return "\n".join(v for v in (paper["title"], paper["creator"], paper["collections"]) if v)
            detail = {6: "summary_detail", 7: "translation_detail", 8: "detail"}.get(col)
            if detail and paper.get(detail):
                return paper[detail]
        if role in (Role.DisplayRole, Role.ToolTipRole):
            if col == 4:
                return paper["pdf_name"] or "—"
            if col == SUMMARY_COLUMN and paper["key"] in self.progress:
                return f"阅读中 {self.progress[paper['key']]}%"
            field = ("", "title", "creator", "collections", "pdf_name", "md_display", "summary_status",
                     "translation_status", "status", "detail")[col]
            return paper.get(field, "")

    def column_flags(self, rows):
        if not rows or rows[0].get("preview"):
            return [NORMAL] * len(rows)
        return [CHECKABLE if self.window._checkable(p) else NORMAL for p in rows]

    def replace(self, rows, flags=None):
        """Update in place for progress-only publishes. Reset only for structural changes."""
        if self.rows is rows:
            return False
        if len(rows) == len(self.rows):
            first = last = None
            for n, (new, old) in enumerate(zip(rows, self.rows)):
                if new is old:
                    continue
                if new["key"] != old["key"] or new.get("children") != old.get("children"):
                    break
                if new != old:
                    if first is None:
                        first = n
                    last = n
            else:
                self.rows = rows
                self.first_column = flags if flags is not None else self.column_flags(rows)
                if first is not None:
                    self.dataChanged.emit(self.index(first, 0), self.index(last, len(HEADERS)-1))
                return False
        self.beginResetModel()
        self.path_pool.clear()
        self.generation += 1
        self.paths.clear()
        self.rows = rows
        self.first_column = flags if flags is not None else self.column_flags(rows)
        self.positions = {p["key"]: i for i, p in enumerate(rows)}
        self.endResetModel()
        return True

    def update_progress(self, key, percent):
        self.update_readings({key: percent} if percent is not None else {})

    def update_readings(self, readings):
        previous = self.progress
        self.progress = readings
        for changed in previous.keys() | self.progress.keys():
            if changed in self.positions and previous.get(changed) != self.progress.get(changed):
                index = self.index(self.positions[changed], SUMMARY_COLUMN)
                self.dataChanged.emit(index, index, [Role.DisplayRole, PROGRESS_ROLE])
