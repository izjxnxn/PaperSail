import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zotero_mineru.config import Config
from zotero_mineru.design import status_tone
from zotero_mineru.appearance import LIGHT_COLORS, DARK_COLORS


def luminance(value):
    def linear(c):
        return c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4
    return sum(linear(int(value[i:i+2],16)/255)*weight for i,weight in zip((1,3,5),(.2126,.7152,.0722)))


class WorkStateTests(unittest.TestCase):
    def test_cloud_queue_changes_label_without_changing_conversion_stage(self):
        from test_core import Harness
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        h = Harness(Path(temp.name))
        self.addCleanup(h.close)
        h.paper("PARENT01", "Pending paper")
        h.pdf("SOURCE01", "PARENT01", "example.pdf")
        h.select("PARENT01")
        h.engine.handle("start", ["PARENT01"])
        for detail, label in (("云端排队中 · 已完成 0/1 份", "云端排队中"),
                              ("云端解析中 · 已完成 0/1 份", "云端解析")):
            h.store.update("PARENT01", stage="parsing", progress=detail)
            h.engine.publish()
            row = h.rows()["PARENT01"]
            self.assertEqual((row["status"], row["conversion_stage"]), (label, "parsing"))

    def test_work_status_groups_and_contrast(self):
        states = {"done": ["已完成","已有 Markdown","已有总结","已有双语"],
                  "active": ["云端解析","下载结果","生成 Markdown","翻译中 45%","阅读中 20%"],
                  "idle": ["未开始","已勾选","未勾选","未总结","未翻译"],
                  "waiting": ["等待重试","待更新插件","等待 PDF"],
                  "queued": ["排队中","云端排队中"],
                  "error": ["失败，待重试","已完成（MD 附件已移除）","原文不可用"]}
        for tone,labels in states.items():
            for label in labels:
                self.assertEqual(status_tone(label), tone, label)
        for palette in (LIGHT_COLORS,DARK_COLORS):
            self.assertEqual(len({palette[s+"Bg"] for s in states}),len(states))
            for s in states:
                dark,light=sorted(luminance(palette[s+suffix]) for suffix in ("Bg","Text"))
                self.assertGreaterEqual((light+.05)/(dark+.05),4.5,s)

    def test_only_hidden_membership_preference_resets_once(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            for provider,agent,expected in [("kimi_code","",False),("deepseek","",True),("kimi_code","codex",True)]:
                old = dict(settings_version=3, llm_provider=provider,summary_agent=agent,summary_auto=True)
                (home/"settings.json").write_text(json.dumps(old),encoding="utf8")
                c = Config(home)
                self.assertEqual(c.data["summary_auto"],expected)
                c.data["summary_auto"]=True
                c.save()
                self.assertTrue(Config(home).data["summary_auto"])
