# 文舟 PaperSail 3.9.1

适用于 Windows 10 / 11 x64 和 Zotero 个人文库。首次使用推荐安装版，已有便携版用户也可以解压到新目录运行。

[安装版](https://github.com/izjxnxn/PaperSail/releases/download/v3.9.1/PaperSail-3.9.1-Setup-x64.exe) · [便携版](https://github.com/izjxnxn/PaperSail/releases/download/v3.9.1/PaperSail-3.9.1-Portable-x64.zip) · [桥接插件 2.4.0](https://github.com/izjxnxn/PaperSail/releases/download/v3.9.1/mineru-zotero-bridge.xpi) · [SHA-256](https://github.com/izjxnxn/PaperSail/releases/download/v3.9.1/SHA256SUMS.txt)

## 论文总结

- 详细连贯总结成为默认阅读方式。按研究问题组织过程、比较条件、主要发现与局限，区分作者明示、依据原文归纳和未知。可添加自定义研究要求。
- 默认纳入全部识别到的图表，区分直接引用与按图号匹配的线索，保留图文冲突提示。接纳的章节补读内容同步进入研究正文和索引，无需再发一次润色请求。
- 普通总结跳过已有附件。选择“重新总结”可先生成本地候选，打开“更多操作 → 审核总结候选”对照原稿和 PDF，再确认写回。支持按需精审、逐条纠错和再验收。

## 检索与用量

- 支持九类研究内容筛选、中英文同义词扩展和本地词表。按修订版读取一个研究项、一条成果或一张图页，核对原文后再引用。
- DeepSeek 总结推理强度默认选“高”。分段、读图、补读与精审可能增加费用。自动总结默认关闭，使用前请确认资料发送权限和服务额度。

## 升级

从系统托盘退出旧版，备份配置、文库与输出目录。使用原 Windows 账户和数据目录。安装版和便携版均包含桥接插件 2.4.0 与 BabelDocWorker 2.9.1 引擎包。请更新 Zotero 插件并在“设置 → 关于与更新”确认版本。升级不会批量重新总结论文。

Windows 程序未签名。下载后可用 PowerShell 的 `Get-FileHash -Algorithm SHA256` 对照校验值。详见[使用手册](https://github.com/izjxnxn/PaperSail/blob/v3.9.1/使用说明.md)。
