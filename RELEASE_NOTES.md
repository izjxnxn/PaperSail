# 文舟 PaperSail 2.8.14 · Zotero 11 与完整分组扫描

[下载安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.14/PaperSail-2.8.14-Setup-x64.exe) · [下载便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.14/PaperSail-2.8.14-Portable-x64.zip) · [桥接 2.3.6](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.14/mineru-zotero-bridge.xpi) · [SHA-256](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.14/SHA256SUMS.txt)

## 这次更新了什么

- 支持 Zotero 11。勾选一个或多个分类和“包含子分类”，不用等右侧列表加载，点“立即扫描”即可核对缺少 Markdown 全文的全部条目。
- 右侧未勾选论文时，“双语 PDF”和“AI 总结”也会扫描左侧全部勾选分类。跨分类去重，弹窗列出可处理项及跳过原因，确认后才执行。手动勾选具体论文时仍可只处理选中的论文。
- 总结以 `SUM_*.md` 附件保存到原论文下。只有 PDF 的论文，可单独同意先上传至 MinerU 转为 Markdown 再总结。独立 PDF 仅支持转换。

## 如何升级

1. 文舟 2.8.8、2.8.9、2.8.13 正式版可从“设置 → 关于与更新 → 检查更新”直接下载 2.8.14。安装前等任务结束并备份数据，使用原 Windows 账户和原数据目录。2.8.5 用户可从托盘退出旧版后直接运行安装包。便携版请解压到新目录。
2. 桥接 2.3.4、2.3.5 正式版已带在线更新地址，允许插件自动更新时由 Zotero 检查并升级。要立即检查，请打开 Zotero 的“工具 → 插件”，从齿轮菜单检查更新。首次安装、无有效更新地址或旧插件未自动升级时，请从文件安装随包 XPI。
3. 在文舟“设置 → 关于与更新”重新检测，确认显示桥接 2.3.6。BabelDocWorker 沿用 2.8.8，已启用的用户无需重装。

适用于 Windows 10 / 11 x64 和 Zotero 个人文库。安装版与便携版均包含桥接和翻译引擎包，任选其一。Windows 程序未数字签名。

[完整使用手册](https://github.com/izjxnxn/PaperSail/blob/v2.8.14/使用说明.md) · [旧版升级与数据备份](https://github.com/izjxnxn/PaperSail/blob/v2.8.14/README.md#upgrade-285)
