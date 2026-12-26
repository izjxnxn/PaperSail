"""Passive, allow-listed Windows discovery. Never launch a candidate during a scan."""
from __future__ import annotations

import os
import re
from pathlib import Path
from dataclasses import dataclass

from .clients import ServiceError

NAMES = {"codex": "Codex", "doubao": "豆包工作 (Doubao CLI)", "dsh": "DeepSeek Harness"}
EFFORT_LABELS = {"off": "关闭", "none": "无", "minimal": "最低", "low": "低", "medium": "中",
                 "high": "高", "xhigh": "超高", "max": "最大", "ultra": "极高", "persistent": "持续"}
GUIDES = {"codex": "https://developers.openai.com/codex/cli/",
          "doubao": "https://www.doubao.com/work/docs/zh-cn/doubao-cli",
          "dsh": "https://github.com/deepseek-ai/deepseek-harness"}
DESKTOP = {"codex": ("OpenAI Codex", "Codex", "ChatGPT"), "doubao": ("豆包", "豆包工作", "Doubao", "DoubaoWork", "Doubao Work"),
           "dsh": ("DeepSeek Harness",)}
BUNDLED = {"codex": ("resources/codex.exe", "resources/codex-cli/bin/codex.exe", "app/resources/codex.exe"),
           "doubao": ("doubao_cli/doubao.exe",),
           "dsh": ("resources/runtime/cli/bin/dsh.cmd",)}


@dataclass(frozen=True)
class Installation:
    path: str
    source: str


def _installed_apps():
    if os.name != "nt":
        return
    import winreg
    # Store packages are per-user. WindowsApps itself is normally not enumerable.
    repo = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, repo) as packages:
            for index in range(winreg.QueryInfoKey(packages)[0]):
                try:
                    name = winreg.EnumKey(packages, index)
                    if name.startswith(("OpenAI.Codex_", "OpenAI.ChatGPT_")):
                        with winreg.OpenKey(packages, name) as package:
                            yield "codex", Path(winreg.QueryValueEx(package, "PackageRootFolder")[0])
                except OSError:
                    continue
    except OSError:
        pass
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for sub in (r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
                    r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
            try:
                with winreg.OpenKey(hive, sub) as apps:
                    for index in range(winreg.QueryInfoKey(apps)[0]):
                        try:
                            with winreg.OpenKey(apps, winreg.EnumKey(apps, index)) as app:
                                title = winreg.QueryValueEx(app, "DisplayName")[0]
                                for key, names in DESKTOP.items():
                                    if title.casefold() in {s.casefold() for s in names}:
                                        try:
                                            location = winreg.QueryValueEx(app, "InstallLocation")[0]
                                        except OSError:
                                            location = ""
                                        yield key, Path(location.strip('"'))
                        except OSError:
                            continue
            except OSError:
                continue


def valid_path(key, path):
    p = Path(path)
    names = {key, key + ".exe", key + ".cmd"}
    if key not in NAMES or not p.is_absolute() or p.name.lower() not in names or not p.is_file():
        return False
    # The Windows chat application and the CLI share the same executable name.
    if key == "doubao" and p.suffix.lower() == ".exe":
        return not any((folder / "DoubaoLinkRouter.exe").is_file() for folder in (p.parent, p.parent / "app"))
    return True


def discover():
    found = {k: [] for k in NAMES}
    desktop = set()
    seen = set()

    def add(key, path, source):
        if path not in seen and valid_path(key, path):
            found[key].append(Installation(str(path), source))
            seen.add(path)

    def bundle(key, root):
        if root.is_absolute():
            for item in BUNDLED[key]:
                add(key, root / item, "桌面版内置")

    for key, root in _installed_apps():
        desktop.add(key)
        bundle(key, root)
    add("codex", Path(os.getenv("CODEX_APP_RUNTIME_CLI_PATH", "")), "桌面版内置")
    if os.getenv("LOCALAPPDATA"):
        local = Path(os.environ["LOCALAPPDATA"])
        # The official Doubao npm launcher uses this runtime even if its shim isn't on PATH.
        add("doubao", local / "doubao_cli/app/current/doubao.exe", "豆包工作 CLI")
        if (local / "DoubaoWork/Application/DoubaoWork.exe").is_file():
            desktop.add("doubao")
    dirs = [(Path(v.strip('"')), "PATH") for v in os.get_exec_path()]
    for name, sub in (("APPDATA", "npm"), ("LOCALAPPDATA", "Microsoft/WindowsApps"),
                      ("USERPROFILE", ".local/bin"), ("USERPROFILE", "scoop/shims"),
                      ("LOCALAPPDATA", "doubao_cli")):
        if os.getenv(name):
            dirs.append((Path(os.environ[name]) / sub, sub))
    for root, source in dirs:
        if not root.is_absolute() or str(root).startswith("\\\\"):
            continue
        for key in NAMES:
            for ext in ((".exe", ".cmd") if os.name == "nt" else ("",)):
                candidate = root / (key + ext)
                origin = "桌面版内置" if "WindowsApps" in root.parts and "resources" in root.parts else source
                add(key, candidate, "npm" if root.name == "npm" else origin)
    for env in ("LOCALAPPDATA", "ProgramFiles"):
        if not os.getenv(env):
            continue
        root = Path(os.environ[env])
        for key, names in DESKTOP.items():
            for name in names:
                bundle(key, (root / "Programs" if env == "LOCALAPPDATA" else root) / name)
    return found, desktop


def spec(settings, task):
    key = settings.get(task + "_agent", "")
    if not key:
        return None
    if key not in NAMES:
        raise ServiceError("本地 Agent 选择无效，请重新选择。")
    def get(field):
        index = key if field == "paths" else task + ":" + key
        return settings.get("agent_" + field, {}).get(index, "").strip()
    return AgentSpec(key, get("paths"), get("models"), get("efforts"))


@dataclass(frozen=True)
class AgentSpec:
    key: str
    path: str
    model: str = ""
    effort: str = ""

    @property
    def destination(self):
        return ["local-agent", self.key, self.path, self.model, self.effort]

    @property
    def display(self):
        return f"{NAMES[self.key]} · {self.model or 'Agent 默认模型'}" + (f" · {self.effort}" if self.effort else "")

    def check(self):
        if not valid_path(self.key, self.path):
            raise ServiceError(f"请在设置中为 {NAMES[self.key]} 选择有效的 CLI 文件。")
        if self.model and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,159}", self.model):
            raise ServiceError("模型 ID 应为英文字母、数字及常用分隔符。")
        if self.effort and self.effort not in EFFORT_LABELS:
            raise ServiceError("不支持的推理强度。")
