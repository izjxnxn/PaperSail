"""Desktop review of structured paper blocks. Network operations are explicit, exports are offline."""

import copy
import threading
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QEvent, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .design import label
from .markdown import fingerprint
from .studio_model import (
    KINDS,
    atomic,
    cache,
    load_project,
    local_pdf,
    parse_parts,
    project,
    save_project,
)
from .studio_translate import (
    client_for,
    correct,
    editable,
    read_terms,
    revise,
    selected,
    terms_dict,
    translate,
    undo,
    write_terms,
)
from .translation import GLOSSARY, translation_display


def warn(parent, message):
    QMessageBox.warning(parent, "翻译编辑与导出", str(message))


def btn(text, action, primary=False):
    w = QPushButton(text)
    w.setAutoDefault(False)
    if primary:
        w.setObjectName("primary")
    w.clicked.connect(lambda checked=False: action())
    return w


def add_line(parent, *items):
    line = QHBoxLayout()
    for item in items:
        if item is None:
            line.addStretch()
        else:
            line.addWidget(item)
    parent.addLayout(line)


class Glossary(QDialog):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self.setWindowTitle("翻译术语库")
        self.resize(670, 510)
        layout = QVBoxLayout(self)
        self.find = QLineEdit()
        self.find.setPlaceholderText("搜索原词或译词")
        self.grid = QTableWidget(0, 2)
        self.grid.setHorizontalHeaderLabels(["英文原词", "中文译词"])
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.find.textChanged.connect(self.filter)
        add_line(layout, self.find, btn("新增", self.add), btn("删除所选", self.remove))
        layout.addWidget(self.grid)
        layout.addWidget(QLabel("与双语 PDF 共用。保存后对新翻译和重译生效，已保存的译文保持不变。"))
        add_line(
            layout,
            btn("导入 CSV", self.load_csv),
            btn("导出 CSV", self.export_csv),
            None,
            btn("取消", self.reject),
            btn("保存术语库", self.commit, True),
        )
        try:
            self.fill(read_terms(path))
        except Exception as e:
            warn(self, e)

    def fill(self, terms):
        self.grid.setRowCount(0)
        self.find.clear()
        for a, b in terms.items():
            self.add(a, b)

    def add(self, a="", b=""):
        self.find.clear()
        r = self.grid.rowCount()
        self.grid.insertRow(r)
        for i, value in enumerate((a, b)):
            self.grid.setItem(r, i, QTableWidgetItem(value))
        if not a:
            self.grid.setCurrentCell(r, 0)
            self.grid.editItem(self.grid.item(r, 0))

    def remove(self):
        for r in sorted(
            {i.row() for i in self.grid.selectedIndexes() if not self.grid.isRowHidden(i.row())}, reverse=True
        ):
            self.grid.removeRow(r)

    def filter(self, text):
        for i in range(self.grid.rowCount()):
            self.grid.setRowHidden(
                i, not any(text.casefold() in self.grid.item(i, j).text().casefold() for j in range(2))
            )

    def values(self):
        return terms_dict(
            [[self.grid.item(r, j).text() for j in range(2)] for r in range(self.grid.rowCount())]
        )

    def load_csv(self):
        s, _ = QFileDialog.getOpenFileName(self, "合并术语表", "", "CSV (*.csv)")
        if s:
            try:
                merged = [*self.values().items(), *read_terms(Path(s)).items()]
                self.fill(terms_dict(merged))
            except Exception as e:
                warn(self, e)

    def export_csv(self):
        s, _ = QFileDialog.getSaveFileName(self, "导出术语表", "术语表.csv", "CSV (*.csv)")
        if s:
            try:
                write_terms(Path(s), self.values())
            except Exception as e:
                warn(self, e)

    def commit(self):
        try:
            write_terms(self.path, self.values())
            self.accept()
        except Exception as e:
            warn(self, e)


class Task(QThread):
    status = Signal(str)

    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.cancel = threading.Event()
        self.error = None
        self.value = None

    def run(self):
        try:
            self.value = self.operation(self.cancel, self.status.emit)
        except InterruptedError:
            self.error = "已停止本地处理。已完成的译段已保存，云端已接收的任务可能继续执行。"
        except Exception as e:
            self.error = str(e)


class Studio(QDialog):
    def __init__(self, config, path, parent=None):
        super().__init__(parent)
        import pymupdf as pdf

        self.config, self.path = config, Path(path)
        self.work = config.work_dir
        self.terms = config.home / GLOSSARY
        self.task = None
        self.current = None
        self.shown = None
        self.setWindowTitle("翻译编辑与导出  ·  " + self.path.name)
        self.resize(1260, 805)
        with pdf.open(path) as d:
            if d.needs_pass or not len(d):
                raise ValueError("请先打开无密码的有效 PDF。")
            self.total = len(d)
        self.sha = fingerprint(path)
        self.doc = load_project(self.work, self.path)
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(16, 14, 16, 14)
        self.controls = QWidget()
        self.root.addWidget(self.controls, 1)
        layout = QVBoxLayout(self.controls)
        layout.setContentsMargins(0, 0, 0, 0)
        self.overview = label("", "section")
        self.menu = QMenu(self)
        for text, method in (
            ("MinerU 结构化解析", "cloud"),
            ("扫描件识别 · MinerU OCR", "scan"),
            ("导入 MinerU ZIP / JSON…", "file"),
            ("本地提取文字 · 无图表分类", "local"),
        ):
            self.menu.addAction(text, lambda checked=False, m=method: self.analyze(m))
        parse = btn("解析原文", lambda: None)
        parse.setMenu(self.menu)
        add_line(
            layout,
            self.overview,
            None,
            parse,
            btn("术语库", lambda: Glossary(self.terms, self).exec()),
            btn("翻译未译段落", lambda: self.start_translation("missing"), True),
        )
        self.split = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(self.split, 1)
        side, middle, right = QWidget(), QWidget(), QWidget()
        for child in (side, middle, right):
            self.split.addWidget(child)
        sl, ml, rl = QVBoxLayout(side), QVBoxLayout(middle), QVBoxLayout(right)
        for line in (sl, ml, rl):
            line.setContentsMargins(3, 5, 3, 3)
        self.kind = QComboBox()
        self.kind.addItem("全文索引", "")
        self.kind.addItem("未译段落", "missing")
        for key, desc in KINDS.items():
            self.kind.addItem(desc, key)
        self.index = QListWidget()
        self.index.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.index.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索原文、译文或编号")
        sl.addWidget(self.kind)
        sl.addWidget(self.query)
        sl.addWidget(self.index)
        self.page = QSpinBox()
        self.page.setRange(1, self.total)
        self.page.setSuffix(f" / {self.total}")
        self.zoom = QComboBox()
        self.zoom.addItems(["适宽", "125%", "175%", "250%"])
        self.viewer = QScrollArea()
        self.canvas = QLabel()
        self.viewer.setWidget(self.canvas)
        self.viewer.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        add_line(ml, QLabel("原文页"), self.page, None, self.zoom, btn("外部打开", self.open_page))
        ml.addWidget(self.viewer)
        self.where = label("", "section")
        self.source = QPlainTextEdit()
        self.source.setReadOnly(True)
        self.target = QPlainTextEdit()
        self.target.setPlaceholderText("在此编辑译文。公式 $…$ 将在导出时排版。")
        self.correction = btn("校正识别", self.correct_source)
        add_line(rl, self.where, None, self.correction)
        rl.addWidget(self.source, 2)
        self.owner = QLabel()
        self.owner.setTextFormat(Qt.TextFormat.PlainText)
        self.owner.setWordWrap(True)
        rl.addWidget(self.owner)
        rl.addWidget(self.target, 3)
        self.savebtn = btn("保存译文", self.commit, True)
        self.undobtn = btn("撤销", self.rollback)
        self.retranslate = btn("重译本段", lambda: self.start_translation("one"))
        add_line(rl, self.undobtn, self.savebtn, None, self.retranslate)
        self.split.setSizes([244, 580, 386])
        self.split.setChildrenCollapsible(False)
        self.point = QSpinBox()
        self.point.setRange(8, 18)
        self.point.setValue(10)
        self.point.setSuffix(" pt")
        self.fmt = QComboBox()
        for mode, text in (
            ("html", "双语网页 HTML"),
            ("docx", "可编辑 Word"),
            ("dual", "重排双语 PDF"),
            ("pdf", "重排中文 PDF"),
            ("md", "双语 Markdown"),
            ("txt", "纯文本 TXT"),
            ("json", "结构与修订 JSON"),
        ):
            self.fmt.addItem(text, mode)
        self.fmt.currentIndexChanged.connect(
            lambda: self.point.setEnabled(self.fmt.currentData() in ("html", "docx", "dual", "pdf"))
        )
        self.pagebtn = btn("重译本页", lambda: self.start_translation("page"))
        self.outbtn = btn("离线排版并导出", self.publish, True)
        add_line(
            layout,
            self.pagebtn,
            QLabel("保留手动修订"),
            None,
            QLabel("字号"),
            self.point,
            self.fmt,
            self.outbtn,
        )
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.stop = btn("停止", self.cancel)
        self.stop.hide()
        add_line(self.root, self.status, self.stop)
        self.index.currentItemChanged.connect(self.choose)
        self.kind.currentIndexChanged.connect(self.populate)
        self.query.textChanged.connect(self.populate)
        self.page.valueChanged.connect(self.go_page)
        self.zoom.currentIndexChanged.connect(self.display)
        self.populate()
        self.status.setText(
            "选择左侧内容定位原文。扫描件请选「解析原文 → 扫描件识别」。"
            if not self.doc
            else "已载入本地项目。重排与导出无需模型。"
        )
        self.fit_timer = QTimer(self, singleShot=True)
        self.fit_timer.timeout.connect(self.display)
        self.viewer.viewport().installEventFilter(self)
        self.fit_timer.start(0)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and obj is self.viewer.viewport():
            self.fit_timer.start(100)
        return super().eventFilter(obj, event)

    def open_page(self):
        url = QUrl.fromLocalFile(str(self.path))
        url.setFragment(f"page={self.page.value()}")
        QDesktopServices.openUrl(url)

    def cancel(self):
        if self.task:
            self.task.cancel.set()
            self.status.setText("等待当前请求结束…")

    def reject(self):
        if not self.task and self.leave():
            super().reject()

    def closeEvent(self, event):
        if self.task or not self.leave():
            event.ignore()
        else:
            event.accept()

    def leave(self):
        if not self.target.document().isModified() or not self.current:
            return True
        answer = QMessageBox.question(
            self,
            "尚未保存",
            "保存当前段落的修改？",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            return self.commit()
        self.target.setPlainText(self.current["target"])
        return True

    def begin(self, fn, finish, can_stop=True):
        self.controls.setDisabled(True)
        self.stop.setVisible(can_stop)
        self.status.setText("正在处理…")
        self.task = Task(fn)
        self.finish = finish
        self.task.status.connect(self.status.setText)
        self.task.finished.connect(self.done)
        self.task.start()

    def done(self):
        task, self.task = self.task, None
        self.controls.setEnabled(True)
        self.stop.hide()
        try:
            if task.error:
                self.status.setText("本次操作未全部完成")
                if self.doc:
                    self.populate()
                warn(self, task.error)
            else:
                self.finish(task.value)
        except Exception as e:
            warn(self, e)
        task.deleteLater()

    def analyze(self, method):
        if not self.leave():
            return
        if (
            self.doc
            and QMessageBox.question(
                self, "重新解析", "成功后将切换到新解析结果，旧译稿另存为本地备份。继续吗？"
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        source = None
        if method == "file":
            name, _ = QFileDialog.getOpenFileName(
                self, "选择与当前原文对应的解析结果", "", "MinerU (*.zip *.json)"
            )
            if not name:
                return
            source = Path(name)
        if (
            method in ("cloud", "scan")
            and QMessageBox.question(
                self,
                "MinerU 云端解析",
                f"将此 PDF（{self.total} 页）上传到配置的 MinerU 账号并消耗解析额度。继续吗？",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def run(cancel, progress):
            from .studio_cloud import retrieve

            if fingerprint(self.path) != self.sha:
                raise ValueError("原文已变更，请重新打开。")
            if method == "local":
                return local_pdf(self.path)
            with TemporaryDirectory(prefix="PaperSail-") as temp:
                if source:
                    parts = [dict(zip=source, first=1, last=self.total)]
                else:
                    options = dict(self.config.data, ocr=method == "scan" or self.config.data["ocr"])
                    parts = retrieve(self.path, Path(temp), self.config.token, options, cancel, progress)
                rows = parse_parts(parts, self.path)
                return project(self.path, rows, "MinerU OCR" if method == "scan" else "MinerU", self.sha)

        def finish(data):
            if self.doc:
                atomic(cache(self.work, self.sha, str(time.time_ns())), self.doc)
            atomic(cache(self.work, self.sha, "structure"), data)
            save_project(self.work, data)
            self.doc = data
            self.kind.setCurrentIndex(0)
            self.query.clear()
            self.populate()
            missing = sorted(set(range(1, self.total + 1)) - {b["page"] for b in data["blocks"]})
            self.status.setText(
                "已保存结构索引。请检查图表、公式与识别结果。" + (f" 无文字块页 {missing}" if missing else "")
            )

        self.begin(run, finish, method in ("cloud", "scan"))

    def populate(self, *_):
        if not self.leave():
            return
        from .studio_export import index_label

        rows = self.doc["blocks"] if self.doc else []
        counts = Counter(b["kind"] for b in rows)
        self.overview.setText(
            f"{self.doc['method']}　{len(rows)} 块　图 {counts['figure']}　表 {counts['table']}　公式 {counts['equation']}"
            if self.doc
            else "等待解析"
        )
        self.index.blockSignals(True)
        self.index.clear()
        select = 0
        for i, b in enumerate(rows):
            kind = self.kind.currentData()
            if kind == "missing":
                if (
                    not editable(b)
                    or b["target"]
                    or b["kind"] == "reference"
                    and self.config.data["translate_keep_refs"]
                ):
                    continue
            elif kind and kind != b["kind"]:
                continue
            label_text = (
                index_label(rows, i)
                if b["kind"] in ("figure", "equation", "table")
                else b["target"] or b["source"]
            )
            if (
                self.query.text().casefold()
                not in (" ".join((b["source"], b["id"], label_text, b["target"]))).casefold()
            ):
                continue
            mark = "✓ " if b["target"] else ""
            item = QListWidgetItem(f"{b['id']}　{KINDS[b['kind']]}　{mark}{' '.join(label_text.split())[:35]}")
            item.setData(Qt.ItemDataRole.UserRole, i)
            item.setToolTip(label_text[:400])
            if b is self.current:
                select = self.index.count()
            self.index.addItem(item)
        self.index.blockSignals(False)
        self.pagebtn.setEnabled(bool(rows))
        self.outbtn.setEnabled(bool(rows))
        if self.index.count():
            self.index.setCurrentRow(select)
        else:
            self.set_row(None)

    def choose(self, item, previous):
        if not self.leave():
            self.index.blockSignals(True)
            self.index.setCurrentItem(previous)
            self.index.blockSignals(False)
            return
        self.set_row(self.doc["blocks"][item.data(Qt.ItemDataRole.UserRole)] if item else None)

    def set_row(self, row):
        self.current = row
        if row:
            self.page.blockSignals(True)
            self.page.setValue(row["page"])
            self.page.blockSignals(False)
        self.where.setText(f"{row['id']}  {KINDS[row['kind']]}" if row else "原文")
        self.source.setPlainText(row.get("input", row["source"]) if row else "")
        self.target.setPlainText(row["target"] if row else "")
        self.owner.setText(
            "译文　" + (row.get("by") or "尚未翻译") if row and editable(row) else "原图或公式保留在原页"
        )
        for w in (self.target, self.savebtn, self.retranslate):
            w.setEnabled(bool(row and editable(row)))
        self.undobtn.setEnabled(bool(row and row.get("history")))
        self.correction.setEnabled(bool(row and row["kind"] not in ("figure", "table")))
        self.display()

    def go_page(self, n):
        if not self.leave():
            if self.current:
                self.page.blockSignals(True)
                self.page.setValue(self.current["page"])
                self.page.blockSignals(False)
            return
        for i in range(self.index.count()):
            b = self.doc["blocks"][self.index.item(i).data(Qt.ItemDataRole.UserRole)]
            if b["page"] == n:
                self.index.setCurrentRow(i)
                self.display()
                return
        self.index.setCurrentRow(-1)
        self.set_row(None)

    def display(self, *_):
        import pymupdf as pdf

        pno = self.page.value()
        width = max(320, self.viewer.viewport().width() - 22)
        if self.zoom.currentIndex():
            width = int(width * int(self.zoom.currentText()[:-1]) / 100)
        ratio = self.devicePixelRatioF()
        if self.shown != (pno, width, ratio):
            with pdf.open(self.path) as src:
                p = src[pno - 1]
                scale = min(ratio * width / p.rect.width, 5000 / max(p.rect.width, p.rect.height))
                px = p.get_pixmap(matrix=pdf.Matrix(scale, scale), annots=False)
                self.original = QPixmap()
                self.original.loadFromData(px.tobytes("png"))
            self.shown = (pno, width, ratio)
        img = self.original.copy()
        pos = (0, 0)
        if self.current and self.current["box"]:
            a, b, c, d = self.current["box"]
            painter = QPainter(img)
            painter.setPen(QPen(QColor("#196BE6"), 2 * ratio))
            painter.setBrush(QColor(42, 128, 241, 32))
            x, y, w, h = (
                int(a * img.width()),
                int(b * img.height()),
                int((c - a) * img.width()),
                int((d - b) * img.height()),
            )
            painter.drawRect(x, y, w, h)
            painter.end()
            pos = int((x + w // 2) / ratio), int((y + h // 2) / ratio)
        img.setDevicePixelRatio(ratio)
        self.canvas.setPixmap(img)
        self.canvas.resize(img.deviceIndependentSize().toSize())
        self.viewer.ensureVisible(*pos, 100, 120)

    def persist(self, action):
        old = copy.deepcopy(self.current)
        try:
            action()
            save_project(self.work, self.doc)
        except Exception as e:
            self.current.clear()
            self.current.update(old)
            warn(self, e)
            return False
        self.set_row(self.current)
        item = self.index.currentItem()
        if item and self.current:
            b = self.current
            mark = "✓ " if b["target"] else ""
            item.setText(f"{b['id']}　{KINDS[b['kind']]}　{mark}" + (b["target"] or b["source"])[:35])
        self.status.setText("修改已保存。可直接重新导出。")
        return True

    def commit(self):
        return self.persist(lambda: revise(self.current, self.target.toPlainText(), "手动"))

    def rollback(self):
        if self.leave():
            self.persist(lambda: undo(self.current))

    def correct_source(self):
        if not self.leave():
            return
        row = self.current
        dialog = QDialog(self)
        dialog.setWindowTitle("校正识别 · " + row["id"])
        dialog.resize(680, 560)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("仅修改本地项目，不改原 PDF。请与高亮原文核对。"))
        source = QPlainTextEdit()
        target = QPlainTextEdit()
        source.setPlainText(row.get("input", row["source"]))
        target.setPlainText(row["target"])
        layout.addWidget(source)
        if row["kind"] != "equation":
            layout.addWidget(QLabel("同步校正译文中的公式，或清空译文以便重新翻译。"))
            layout.addWidget(target)

        def save():
            if self.persist(lambda: correct(row, source.toPlainText(), target.toPlainText())):
                dialog.accept()

        add_line(layout, None, btn("取消", dialog.reject), btn("保存校正", save, True))
        dialog.exec()

    def start_translation(self, mode):
        if not self.leave() or not self.doc:
            return
        rows = selected(
            self.doc, mode, self.current or {"page": self.page.value()}, self.config.data["translate_keep_refs"]
        )
        if not rows:
            self.status.setText("没有符合条件的文字段落。")
            return
        try:
            if fingerprint(self.path) != self.sha:
                raise ValueError("原文已变化，请重新打开。")
            terms = read_terms(self.terms)
            model = translation_display(self.config.data, api_only=True)
        except Exception as e:
            warn(self, e)
            return
        if (
            QMessageBox.question(
                self,
                "调用翻译 API",
                f"使用 {model} 处理 {len(rows)} 段，发送所选内容、相邻短句及命中术语。"
                "可能产生 API 费用，旧译文可逐段撤销。继续吗？",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def run(cancel, progress):
            client = client_for(self.config, cancel, progress)
            translate(self.doc, rows, client, terms, cancel, progress, lambda d: save_project(self.work, d))

        def finish(_):
            self.populate()
            self.status.setText(f"已保存 {len(rows)} 段译文。可手动编辑或离线排版。")

        self.begin(run, finish)

    def publish(self):
        if not self.leave():
            return
        from .studio_export import export

        mode = self.fmt.currentData()
        ext = "pdf" if mode == "dual" else mode
        point = self.point.value()
        dest, _ = QFileDialog.getSaveFileName(
            self, "导出译稿", self.path.stem + "-" + mode + "." + ext, f"{ext.upper()} (*.{ext})"
        )
        if not dest:
            return

        def finish(warnings):
            self.status.setText("已导出到 " + dest)
            if warnings:
                QMessageBox.information(self, "以下内容请放大核对", "\n".join(warnings[:15]))

        self.begin(lambda cancel, progress: export(self.doc, self.path, Path(dest), mode, point), finish, False)
