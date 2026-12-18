# 文舟 PaperSail V2.8.13

[下载安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.13/PaperSail-2.8.13-Setup-x64.exe) · [下载便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.13/PaperSail-2.8.13-Portable-x64.zip) · [Zotero 桥接 2.3.5](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.13/mineru-zotero-bridge.xpi) · [SHA-256](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.13/SHA256SUMS.txt)

适用于 Windows 10 / 11 x64。安装版和便携版任选一个，均包含桥接插件及翻译引擎包。Windows 程序未数字签名。GitHub 自动生成的 Source code 压缩包仅供开发。

## V2.8.5 可以直接升级

1. 等任务结束，从系统托盘退出旧版。备份 `%LOCALAPPDATA%\ZoteroMinerU` 和外部输出。使用过自定义数据目录时，备份实际目录。
2. 用同一台电脑、同一个 Windows 账户运行安装版，使用默认安装位置。旧版解压目录会保留，无需先卸载或逐版升级。不要将安装位置选成旧版 dist、文库或数据目录。
3. 继续使用原数据目录。用过 `MINERU_ZOTERO_HOME` 或 `--data-dir` 的用户请在首次启动前恢复原路径。新版会在迁移前创建快照。打开后核对配置、历史任务和输出路径。原有自动任务可能恢复。
4. 旧版用户请在 Zotero 的“工具 → 插件 → 齿轮 → 从文件安装插件”选择随包的 `mineru-zotero-bridge.xpi`。回到文舟的“设置 → 关于与更新”重新检测，确认桥接 2.3.5 已生效。

已有文舟安装版可通过“检查更新”下载，或退出后运行安装包升级。便携版请解压到新目录。翻译引擎仍为 BabelDocWorker 2.8.8 / BabelDOC 0.8.2，已启用该版本的用户无需重装。使用旧引擎时可在“关于与更新”单独升级。

## 从 V2.8.9 更新后有哪些变化

- **分类浏览与批量操作分开。** 点分类名称只看该类论文，点方框调整批量范围。勾选多个分类后仍可浏览其他分类，点“查看已勾选”回到合并列表。
- **增加“立即扫描”按钮。** 大分类先显示首批标题，再补充附件和任务状态。快速切换时列表跟随最后一次点击。勾选全库后正式扫描仍需读取完整任务信息，可能比浏览用时更长。
- **支持独立 PDF 转换。** 桥接 2.3.5 支持将 Markdown 导入或链接到原分类，保留原 PDF 并检测重复写回。使用旧桥接时，独立 PDF 的 Markdown 仅写入本机输出目录。独立 PDF 暂不支持 AI 总结或双语翻译。
- **支持三种主题。** 在设置左侧切换亮色 Light、暗夜黑色 Dark 或跟随系统。切换后立即预览，保存设置即可记住选择。

[完整使用手册](https://github.com/izjxnxn/PaperSail/blob/v2.8.13/使用说明.md) · [升级、插件与引擎说明](https://github.com/izjxnxn/PaperSail/blob/v2.8.13/README.md#upgrade-285)
