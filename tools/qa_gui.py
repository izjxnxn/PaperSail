"""Offscreen smoke test. Only the isolated child may connect to this synthetic server."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_core import Harness
from zotero_mineru.config import Config


def run(packaged=False):
    with tempfile.TemporaryDirectory(prefix="ZoteroMinerU-QA-") as directory:
        root = Path(directory)
        home = root / "config"
        service = Harness(root)
        try:
            service.state["protocol"] = 5
            service.state["bridge_version"] = "2.3.6"
            service.paper("PARENT01", "模拟文献 · 断裂模型")
            service.pdf("PDFKEY01", "PARENT01", "test.pdf")
            config = Config(home)
            config.pairing["token"] = service.state["bridge_token"]
            config.data.update(service.settings)
            config.data.update(research_enabled=False, summary_auto=False, research_roots=["COLLECT1"])
            config.save()
            env = dict(os.environ, MINERU_ZOTERO_HOME=str(home), QT_QPA_PLATFORM="offscreen",
                       NO_PROXY="127.0.0.1,localhost", USERPROFILE=directory, LOCALAPPDATA=directory,
                       APPDATA=directory, TMP=directory, TEMP=directory, PYTHONDONTWRITEBYTECODE="1")
            env.pop("MINERU_ZOTERO_TRANSLATOR", None)
            image = root / "preview.png"
            cmd = [str(ROOT / "dist/PaperSail.exe")] if packaged else [sys.executable, "-B", str(ROOT / "main.py")]
            subprocess.run([*cmd, "--data-dir", str(home), "--smoke-test", str(image),
                            "--test-port", str(service.server.server_port)], env=env, check=True, timeout=60, cwd=root)
            result = json.loads(image.with_suffix(".json").read_text(encoding="utf-8"))
            assert result["packaged_executable"] == packaged
            assert result["bridge_version"] == "2.3.6" and "已匹配" in result["bridge_status"]
            assert not packaged or result["embedded_xpi"]
            assert result["token_masked"] == "Password" and result["pdf_rows"] == 1
            assert not service.state["uploads"] and not service.state["attach_requests"]
            assert len([p for p in root.glob("preview*.png") if p.stat().st_size > 1000]) == 6
            if os.environ.get("PAPERSAIL_QA_PREVIEW"):
                Path(os.environ["PAPERSAIL_QA_PREVIEW"]).write_bytes((root/"preview-updates.png").read_bytes())
            print(json.dumps(result, ensure_ascii=False))
        finally:
            service.close()


if __name__ == "__main__":
    run()
