# 文舟 PaperSail V2.8.9

[下载安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/PaperSail-2.8.9-Setup-x64.exe) · [下载便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/PaperSail-2.8.9-Portable-x64.zip) · [SHA-256 校验值](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/SHA256SUMS.txt)

**本次修复了滚动页面时意外更改设置的问题。** 鼠标停在解析模型、文档语言、保存方式、服务商或端口等控件上，即使刚点击过，滚轮也只滚动页面。展开菜单后可以滚动查看列表，再单击选项。键盘选择、手动输入和数值微调按钮保持可用。

适用 Windows 10 / 11 x64。安装版与便携版任选其一，均包含桥接插件和独立引擎包，无需 Python。程序未数字签名，请从本仓库下载并核对 SHA-256。

## 从 V2.8.8 正式版升级

1. **先备份。** 等当前任务结束，从托盘退出文舟。建议复制整个 `%LOCALAPPDATA%\ZoteroMinerU` 目录，并单独备份文库及外部输出。若使用自定义路径，请备份实际数据目录。
2. **检查更新。** 重新打开 V2.8.8，进入“设置 → 关于与更新”，点击“检查更新”。默认每天首次启动时自动检查。若已勾选“自动下载新版安装包，安装前仍需确认”，发现新版后会自动下载并校验安装包。
3. **安装版**可点击“下载更新”，校验通过后选择“退出并安装”或“任务结束后安装”，按向导使用原安装位置。**便携版**请点击“便携版”，下载后退出旧程序，完整解压到新目录再运行 `PaperSail.exe`。
4. **核对数据。** 沿用同一台电脑、同一 Windows 账户和同一数据目录，无需卸载旧版。保留原来的 `MINERU_ZOTERO_HOME` 或 `--data-dir` 参数。首次迁移会在数据目录的 `backups\before-2.8.9-*` 下创建配置和任务库快照。启动后核对模型、输出目录、自动任务及历史记录。

## 旧版本与组件

- **V2.8.5** 可以直接安装本版。请先备份并从托盘退出，使用独立安装目录，避免覆盖旧便携版文件夹。随后在 Zotero 的“工具 → 插件 → 齿轮 → 从文件安装插件”中选择 [mineru-zotero-bridge.xpi](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/mineru-zotero-bridge.xpi)，手动升级一次。
- **仓库更名前的 2.8.7、2.8.8 测试包**若出现大小限制或插件清单地址错误，请直接下载本页安装版手动升级。
- 桥接插件仍为 **2.3.4**，翻译引擎仍为 **BabelDocWorker 2.8.8 / BabelDOC 0.8.2**。已安装对应版本的用户无需重复操作。旧引擎可在“设置 → 关于与更新”中选择“升级至 2.8.8”。

若升级后看不到历史记录，先退出，核对实际数据目录和 Windows 账户，保留原备份。详见[完整升级指南](https://github.com/izjxnxn/PaperSail/blob/v2.8.9/README.md)和[使用手册](https://github.com/izjxnxn/PaperSail/blob/v2.8.9/使用说明.md)。
