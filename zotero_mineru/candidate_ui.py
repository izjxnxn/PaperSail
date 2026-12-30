"""Compare local SUM bodies as plain text. Never render paper-provided HTML or remote images."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
                                QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout)

from .summary_refresh import digest


def compare(job):
    meta = job["meta"]
    def load(path, stamp):
        if not path or not Path(path).is_file() or digest(path) != stamp:
            raise ValueError("本地文件不可读或内容已改变。请重新扫描并重读。")
        value = Path(path).read_text(encoding="utf-8-sig")
        if value.startswith("---\n"):
            value = value.partition("\n---\n")[2] or value
        return value
    if meta.get("summary_pair"):
        old = "\n\n".join(load(path, item["sha256"]) for path, item in
                          zip(meta["previous_paths"], meta["refresh"]["previous"]))
        new = "\n\n".join(load(f["file"], f["sha256"]) for f in meta["summary_pair"])
        return old, new, ""
    old = load(meta.get("previous_path"), meta["refresh"]["sha256"]) if "refresh" in meta else ""
    new = load(job["file"], meta["candidate_sha256"])
    facts, issues = [], []
    byid = {r["id"]:r for r in job["card"]["records"]}
    for alert in byid.get("source",{}).get("visual_inventory",{}).get("visual_alerts",[]):
        issues.append(f"{alert['ref']} · 图文待核 · {alert['detail']}")
    for row in job["card"]["records"]:
        if row["kind"] == "result":
            source=row.get("attribution",{}).get("basis","")
            marker=f" · 归属 {source}" if source else ""
            facts.append(f"{row['id']} · {row['origin']}{marker} · {row['condition']}  {row['claim']}")
        if row["kind"] == "issue":
            severity = {"block":"阻止写回","warning":"原文差异","info":"已核对"}.get(row.get("severity"),"待检查")
            issues.append(f"{row['target']}  {severity} · 初审 {row['level']}  {row['detail']}")
            if check := row.get("verification"):
                issues.append(f"    原文回查 · {check['status']}  {check['finding']}  {' '.join(check['refs'])}")
            if decision := row.get("decision"):
                before = decision.get("before", {})
                if "claim" in before:
                    issues.append(f"    原句 · {before['origin']} · {before['condition']}  {before['claim']}  {before['refs']}")
                target = byid[row["target"]]
                state = {"corrected":"已修订","retained":"保留原句","held":"待核实"}[decision["state"]]
                if target["kind"] == "result":
                    refs = [byid[i]["ref"] for i in target["evidence_ids"]]
                    issues.append(f"    {state} · {target['origin']} · {target['condition']}  {target['claim']}  {refs}")
                else:
                    issues.append("    "+state)
                    for edit in decision.get("proposal",{}).get("edits",[]):
                        issues.append(f"    {edit['field']} · 建议  {edit['old']} → {edit['new']}")
                if proposal := decision.get("proposal"):
                    issues.append("    核对建议 · "+proposal["reason"])
                if audit := decision.get("audit"):
                    issues.append("    再验收 · "+audit["reason"])
                if proof := decision.get("attribution"):
                    issues.append(f"    独立归属 · {proof['basis']} · {proof['reason']}")
                    issues.extend(f"    {w['ref']}  {w['quote']}" for w in proof.get("witnesses",[]))
    def values(text):
        return set(re.findall(r"(?<![\w.])[+−-]?\d+(?:\.\d+)?\s*(?:%|[µμa-zA-Z]{1,6}\b|毫米|秒|小时|分钟)",text))
    diff = []
    if old:
        for prefix, items in (("旧稿独有", values(old)-values(new)), ("候选独有", values(new)-values(old))):
            diff.append(prefix + "的带单位数值（按字面比较，仅供排查）\n" + " · ".join(sorted(items)))
    report = "\n\n".join(["\n".join(issues) or "未标出冲突，仍需核对原文。", *diff, "\n".join(facts)])
    return old, new, report


class Candidates(QDialog):
    def __init__(self, parent, jobs, worker):
        super().__init__(parent)
        self.jobs, self.worker = jobs, worker
        self.setWindowTitle("审核总结候选")
        self.resize(1060, 740)
        box = QVBoxLayout(self)
        self.picker = QComboBox()
        self.picker.addItems([j["title"] for j in jobs])
        box.addWidget(self.picker)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        box.addWidget(self.status)
        split = QSplitter(Qt.Orientation.Vertical)
        self.report = QPlainTextEdit(readOnly=True)
        split.addWidget(self.report)
        pair = QSplitter()
        self.bodies = []
        for title in ("原总结", "候选总结"):
            body = QPlainTextEdit(readOnly=True)
            body.setPlaceholderText(title)
            pair.addWidget(body)
            self.bodies.append(body)
        split.addWidget(pair)
        split.setSizes([200,400])
        box.addWidget(split, 1)
        buttons = QHBoxLayout()
        box.addLayout(buttons)
        self.pdf = QPushButton("打开原 PDF")
        self.pdf.clicked.connect(self.open_pdf)
        buttons.addWidget(self.pdf)
        self.revise = QPushButton("逐条纠错并验收…")
        self.revise.clicked.connect(self.revise_one)
        buttons.addWidget(self.revise)
        buttons.addStretch()
        self.discard = QPushButton("放弃此候选")
        self.discard.clicked.connect(lambda: self.decide(False))
        buttons.addWidget(self.discard)
        self.accept_btn = QPushButton("确认此版本并写回")
        self.accept_btn.clicked.connect(lambda: self.decide(True))
        buttons.addWidget(self.accept_btn)
        later = QPushButton("稍后审核")
        later.clicked.connect(self.reject)
        buttons.addWidget(later)
        self.picker.currentIndexChanged.connect(self.show_job)
        self.show_job(0)

    def show_job(self, i):
        job = self.jobs[i]
        self.pdf.setEnabled(bool(job["meta"].get("pdf_path")))
        from .grounded import blocked
        pair = bool(job["meta"].get("summary_pair"))
        self.revise.setVisible(not pair)
        self.report.setVisible(not pair)
        locked = not pair and blocked(job["card"]["records"])
        self.revise.setEnabled(bool(not pair and job["meta"].get("reading_destination") and
                                    "blocking" in job["card"]["records"][0]))
        self.accept_btn.setEnabled(not locked)
        msg = "左侧为原总结，右侧为候选。关闭窗口可保留候选。"
        if pair:
            msg = "左侧为原总结，右侧依次为中英文候选。确认后同时写回两份 Markdown。"
        elif job["card"]["records"][0].get("coverage","").startswith("index_"):
            msg += "详细总结附带检索线索。需要引用时请打开原文或按条复核。"
        self.status.setText(job["error"] or ("仍有未通过验收的项目。可选择一条成果，提供原文线索后再次核验。"
                             if locked else msg))
        try:
            old, new, report = compare(job)
        except (OSError, ValueError) as exc:
            old, new, report = "", "", str(exc)
            self.accept_btn.setEnabled(False)
            self.revise.setEnabled(False)
        self.report.setPlainText(report)
        self.bodies[0].setPlainText(old)
        self.bodies[1].setPlainText(new)

    def revise_one(self):
        job = self.jobs[self.picker.currentIndex()]
        rows = [r for r in job["card"]["records"] if r["kind"] == "result"]
        rows.sort(key=lambda r:r.get("review") not in ("pending","source_conflict"))
        choices = [r["id"]+"  "+r["claim"][:60] for r in rows]
        choice, ok = QInputDialog.getItem(self, "逐条纠错", "待核成果优先，选择本次要复核的成果", choices, 0, False)
        if not ok:
            return
        rid = rows[choices.index(choice)]["id"]
        from .llm import DEEPSEEK_EFFORTS, effort_args
        settings = self.worker.settings
        effort_note = ""
        if settings["llm_provider"]=="deepseek":
            value = effort_args(settings,"deepseek","revision").get("deepseek_effort","")
            effort_note = "本次推理强度为"+DEEPSEEK_EFFORTS[value]+"。"
        note, ok = QInputDialog.getMultiLineText(self, "按原文重新验收 "+rid,
            "写明疑点，可补充已读证据编号，例如 L17、P3、I1。\n"
            + effort_note + "确认后将向原模型发送本条、相关材料和说明，可能产生费用。仅生成新候选。")
        if ok and note.strip():
            self.worker.command("revise_result", (job["key"], job["created"],
                                job["meta"]["candidate_sha256"], rid, note.strip()))
            self.accept()

    def open_pdf(self):
        path = Path(self.jobs[self.picker.currentIndex()]["meta"]["pdf_path"])
        if path.is_file() and path.suffix.lower()==".pdf":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def decide(self, approve):
        job = self.jobs[self.picker.currentIndex()]
        text = "放弃本篇候选，保留当前附件？"
        if approve:
            text = ("确认已核对所有结果及冲突，并替换当前 SUM？旧稿会备份，原笔记不变。"
                    if job["meta"].get("refresh") else "确认已核对所有结果及冲突，并加入 Zotero？")
        if approve and job["meta"].get("summary_pair"):
            text = "确认用两份中英文总结替换当前总结？旧稿将备份并移入 Zotero 回收站。"
        if QMessageBox.question(self, "审核总结", text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.worker.command("approve_summary" if approve else "discard_summary",
                                (job["key"], job["created"], job["meta"]["candidate_sha256"]))
            self.accept()
