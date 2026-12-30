"""A batch review is built from one completed Zotero scan, independent of the table view."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from .design import ItemTree
from .store import ACTIVE


OUTPUT = {"markdown": "Markdown 全文", "translation": "双语 PDF", "summary": "AI 总结", "refresh": "重新总结"}
ACTION = {"markdown": "立即转换", "translation": "立即翻译", "summary": "立即总结", "refresh": "生成候选"}


@dataclass(frozen=True)
class Missing:
    paper: dict
    reason: str = ""
    convert_first: bool = False


def missing_items(kind, rows, *, watching, has_token):
    """Keep blocked papers in the report. Never treat a queued or failed job as an attachment."""
    if kind == "refresh":
        from .summary_refresh import summary_set
        result = []
        for row in rows:
            if row.get("standalone") or not row.get("summaries"):
                continue
            reason = ""
            if not summary_set(row["summaries"]):
                reason = "有多份总结，请核对"
            elif len(row.get("markdowns", [])) != 1:
                reason = "全文不唯一" if row.get("markdowns") else "缺少全文 Markdown"
            elif row.get("summary_stage") in ("queued", "review", "attach", "export"):
                reason = "任务正在处理"
            elif row.get("failed_tasks", {}).get("summaries") == "export" or (
                    row.get("failed_tasks", {}).get("summaries") == "attach" and not row.get("summary_refresh")):
                reason = "请重试未完成的写回"
            result.append(Missing(row, reason))
        return result
    field = {"markdown": "markdowns", "summary": "summaries", "translation": "translations"}[kind]
    result = []
    for row in rows:
        if row[field] or (kind != "markdown" and row.get("standalone")):
            continue
        reason = ""
        convert_first = kind == "summary" and not row["markdowns"]
        if kind == "summary" and row["summary_stage"] not in ("", "done", "removed"):
            reason = row["summary_status"]
        elif kind == "summary" and len(row["markdowns"]) > 1:
            reason = "有多份 Markdown 全文，请核对"
        elif kind == "translation":
            if row["translation_stage"] not in ("", "done"):
                reason = row["translation_status"]
            elif not row["original_pdf"]:
                reason = "缺少原文 PDF"
        elif kind == "markdown" or convert_first:
            if row.get("conversion_stage") == "failed":
                reason = "转换失败，待重试"
            elif not row["pdf_key"]:
                reason = "请重新指定原文" if row.get("original_pdf") else "缺少原文 PDF"
            elif watching:
                reason = "转换中" if row.get("conversion_stage") in ACTIVE else "请等当前批次结束"
            elif not has_token:
                reason = "请填写 MinerU Token"
        result.append(Missing(row, reason, convert_first))
    return result


class ReviewDialog(QDialog):
    def __init__(self, parent, kind, scope, total, missing, description, problem):
        super().__init__(parent)
        self.setWindowTitle("扫描结果 · " + OUTPUT[kind])
        area = parent.screen().availableGeometry()
        self.resize(min(area.width() - 48, 1050), min(area.height() - 64, 610))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(10)

        def paragraph(text):
            line = QLabel()
            line.setTextFormat(Qt.TextFormat.PlainText)
            line.setWordWrap(True)
            line.setText(text)
            layout.addWidget(line)
            return line

        refresh = kind == "refresh"
        heading = paragraph(f"已检查 {total} 项，其中 {len(missing)} 项已有总结。请勾选要替换的论文。" if refresh
                            else f"已检查 {total} 项，缺少 {OUTPUT[kind]} 的有 {len(missing)} 项")
        heading.setObjectName("section")
        folders = paragraph(scope)
        folders.setToolTip(scope)
        folders.setMaximumHeight(50)
        table = ItemTree()
        table.setRootIsDecorated(False)
        table.setUniformRowHeights(True)
        table.setHeaderLabels(["本次处理", "论文标题", "作者", "日期", "所属分类", "条目键"])
        table.header().setStretchLastSection(False)
        for col, size in ((0, 166), (2, 116), (3, 86), (4, 154), (5, 100)):
            table.setColumnWidth(col, size)
        if self.width() < 940:
            table.hideColumn(3)
            table.hideColumn(5)
            table.setColumnWidth(0, 132)
            table.setColumnWidth(4, 120)
        table.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setHorizontalScrollMode(QTreeWidget.ScrollMode.ScrollPerPixel)
        layout.addWidget(table, 1)
        direct = []
        pending = []
        choices = []
        for item in missing:
            row = item.paper
            state = item.reason
            if not state:
                if item.convert_first:
                    state = "待选 · 先转全文"
                else:
                    direct.append(row)
                    state = "继续转换" if kind == "markdown" and row.get("conversion_stage") in ACTIVE else ACTION[kind]
            values = [state, row["title"], row["creator"], row["date"], row["collections"], row["key"]]
            if kind == "translation" and len(row.get("pdfs", [])) > 1 and row.get("pdf_name"):
                values[1] += f"  ·  {row['pdf_name']} [{row['pdf_key']}]"
            node = QTreeWidgetItem(table, values)
            if refresh and not item.reason:
                choices.append((node, row))
                node.setCheckState(0, Qt.CheckState.Checked if row.get("selected") else Qt.CheckState.Unchecked)
                node.setText(0, "重读并审核")
            for i, text in enumerate(values):
                node.setToolTip(i, text)
            if refresh and not item.reason:
                node.setToolTip(0, row["summaries"][0].get("filename", ""))
            if item.convert_first and not item.reason:
                pending.append((node, row))
        table.setSortingEnabled(True)
        table.sortItems(1, Qt.SortOrder.AscendingOrder)
        detail = paragraph("")
        detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        table.currentItemChanged.connect(lambda node, _: detail.setText(
            "  ·  ".join(node.text(i) for i in (1, 2, 3, 4, 5) if node.text(i))) if node else detail.clear())
        detail.setMaximumHeight(72)
        if table.topLevelItemCount():
            table.setCurrentItem(table.topLevelItem(0))
        paragraph(description)
        if problem:
            paragraph(problem)
        self.convert = QCheckBox(f"另有 {len(pending)} 篇缺少全文 Markdown，允许上传 PDF 至 MinerU 转换后再总结（使用转换额度）", self)
        if pending:
            layout.addWidget(self.convert)
        else:
            self.convert.hide()
        actions = QHBoxLayout()
        layout.addLayout(actions)
        count = QLabel()
        actions.addWidget(count)
        if choices:
            def choose(state):
                table.blockSignals(True)
                for node, _ in choices:
                    node.setCheckState(0, state)
                table.blockSignals(False)
                update()
            for name, state in (("全选", Qt.CheckState.Checked), ("清空", Qt.CheckState.Unchecked)):
                pick = QPushButton(name)
                pick.setAutoDefault(False)
                pick.clicked.connect(lambda _, st=state: choose(st))
                actions.addWidget(pick)
        actions.addStretch()
        cancel = QPushButton("取消" if not problem else "关闭")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        confirm = QPushButton(ACTION[kind])
        confirm.setAutoDefault(False)
        confirm.clicked.connect(self.accept)
        actions.addWidget(confirm)
        cancel.setDefault(True)

        def update():
            self.direct = [row for node, row in choices if node.checkState(0) == Qt.CheckState.Checked] if refresh else direct
            self.first = [row for node, row in pending] if self.convert.isChecked() else []
            for node, row in pending:
                node.setText(0, "先转换再总结" if self.first else "待选 · 先转全文")
            n = len(self.direct) + len(self.first)
            count.setText(f"本次处理 {n} 项，跳过 {len(missing) - n} 项" if not problem else "本次未启动任务")
            confirm.setEnabled(bool(n) and not problem)
            confirm.setObjectName("primary" if confirm.isEnabled() else "")
            confirm.style().unpolish(confirm)
            confirm.style().polish(confirm)
            confirm.setText(f"{ACTION[kind]}（{n}）" if not problem else ACTION[kind])

        self.convert.toggled.connect(update)
        if refresh:
            table.itemChanged.connect(update)
        update()
