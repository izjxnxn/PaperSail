# 文舟 PaperSail

把 Zotero 个人文库里的论文整理成可检索的 Markdown、总结卡片和保留原文排版的双语 PDF。可以只处理一篇论文，也可以按分类批量处理、生成综述和追踪新文献。

**Windows 10 / 11 x64 · V2.8.8**　[下载安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/PaperSail-2.8.8-Setup-x64.exe) · [下载便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/PaperSail-2.8.8-Portable-x64.zip) · [桥接插件](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/mineru-zotero-bridge.xpi) · [SHA-256 校验值](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/SHA256SUMS.txt)

[使用手册](使用说明.md) · [本版变化](RELEASE_NOTES.md) · [全部版本](https://github.com/izjxnxn/PaperSail/releases) · [数据与安全](SECURITY.md)

| 选择 | 适合谁 | 如何启动 |
| --- | --- | --- |
| 安装版（推荐） | 首次使用、从 2.8.5 直接升级、已有安装版 | 运行 `PaperSail-2.8.8-Setup-x64.exe`，以后从开始菜单打开“文舟 PaperSail” |
| 便携版 | 不希望注册安装程序 | 将 `PaperSail-2.8.8-Portable-x64.zip` 完整解压到新文件夹，运行 `PaperSail.exe` |

二选一即可。两种包都带有桥接插件和翻译引擎压缩包，无需 Python。便携版也默认使用当前 Windows 账户的数据目录。GitHub 自动生成的 Source code 仅供开发。Windows 程序未签名，建议从本仓库下载并对照校验值。

## V2.8.5 如何直接升级并保留原配置和历史任务

**同一台电脑、同一 Windows 账户、同一数据目录下，可以直接装 V2.8.8。无需先装 2.8.6 或 2.8.7，也无需卸载旧版。** V2.8.5 公开版为解压运行的程序。新版单独安装，启动时沿用旧数据。

1. **退出并备份。** 等转换、总结、综述与翻译结束。确认原有自动任务设置符合预期，再右击系统托盘图标退出。按 `Win + R`，输入 `%LOCALAPPDATA%\ZoteroMinerU`，把整个目录复制到安全位置。另行备份 Zotero 文库和链接附件、输出目录。保留旧程序文件夹。
2. **安装到独立位置。** 运行上方安装版，默认路径是 `%LOCALAPPDATA%\Programs\PaperSail`。不要指向旧版 `dist`、文库或数据目录。已有 PaperSail 安装版可使用原安装位置。安装器会先检查程序锁、配置解密与任务库。
3. **用同一份数据启动。** 默认用户直接从开始菜单打开文舟。旧版若用过 `MINERU_ZOTERO_HOME`，请继续让安装器、文舟及 Zotero 使用原路径。若用过 `--data-dir`，请在首次打开新版前给新快捷方式加回相同参数，默认快捷方式不会继承旧参数。
4. **核对后再批量运行。** 首次迁移会在原数据目录的 `backups\before-2.8.8-*` 下保存已有的设置、桥接配对、术语表及任务库快照。核对服务配置、输出路径、历史记录与待处理任务，再按下文更新插件和引擎。原有自动任务可能恢复。确认正常后可移除旧快捷方式。

> **如果打开后像全新安装**，先退出，不要重新配置或清空旧目录。核对 Windows 账户与自定义路径，确认原目录中有 `settings.json` 和 `jobs-v2.sqlite3`。升级检查报错时保留备份与报错信息。不要混用不同时点的数据库和 WAL 文件，也不要在新旧版本间交替写入。自动快照不含文库、外部输出、缓存或全部工作文件。换机或换账户可能需要重新填写受 Windows DPAPI 保护的密钥。

## 更新 Zotero 桥接插件

文舟通过本机桥接插件接收文献变化并写入附件。插件声明兼容 Zotero 7 至 10.0.x 的个人文库。请先在 Zotero 的高级设置中允许本机其他应用与 Zotero 通信。

1. **从 V2.8.5 升级的用户需要手动安装一次。** 在文舟设置中点“安装/更新 Zotero 插件…”，或单独下载 [mineru-zotero-bridge.xpi](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/mineru-zotero-bridge.xpi)。保留原文件名和扩展名。
2. 打开 Zotero → 工具 → 插件 → 齿轮 → 从文件安装插件，选择 XPI，按提示启用或重启。插件沿用原 ID，无需先删除旧插件。
3. 回到文舟“设置 → 关于与更新”，点“重新检测”，确认显示 **2.3.4 已匹配**，并刷新 Zotero 连接。更高的兼容版本可以保留。

此后 Zotero 可按插件更新设置读取 [更新清单](https://github.com/izjxnxn/PaperSail/releases/latest/download/updates.json)。禁用自动更新时可重复上述步骤。主程序安装器不会直接修改 Zotero 配置文件。

## 启用、升级与回退翻译引擎

- **首次使用或从旧版升级**　打开“设置 → 关于与更新”。有旧引擎时点“升级至 2.8.8”，新装点“启用 2.8.8”。目标为 **BabelDocWorker 2.8.8 / BabelDOC 0.8.2**。等待校验与自检完成，再点“检查翻译引擎”。缺少的版面模型和字体首次按需下载，约 300 MB。只做 Markdown 或总结可跳过。
- **离线导入**　如果随包资源缺失，使用“导入引擎包”选择 [BabelDocWorker-2.8.8-Windows-x64.zip](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/BabelDocWorker-2.8.8-Windows-x64.zip)，无需自行解压。模型和字体需另行准备，详见[资源说明](使用说明.md#engine-resources)。
- **独立更新**　点“检查引擎”可手动检查。默认每日检查，自动切换默认关闭。希望自动更新时勾选“空闲时自动下载、校验并切换”，再保存设置。此开关与主程序分开。
- **回退**　结束翻译后点“回退至…”并确认。仅当上次受管理的引擎仍在且校验通过时可回退。回退后将暂停自动重装该版本。新装没有上一版可选。

## 第一次处理论文

打开 Zotero，选一篇已下载到本机的 PDF，连接插件，按需要配置服务并保存。先核对一个样例的附件、输出目录及费用，再扩大处理范围。

| 目标 | 需要准备 | 操作指南 |
| --- | --- | --- |
| PDF 转 Markdown | MinerU Token、可读取的 PDF | [转换与附件保存](使用说明.md#convert) |
| 总结、跨论文检索 | Markdown、大模型 API 或本地 Ollama | [论文总结](使用说明.md#summary) · [供 AI 助手检索](使用说明.md#ai-agent) |
| 双语 PDF | 带文字层的英文 PDF、翻译引擎、大模型 | [翻译与术语表](使用说明.md#translate) |
| 分类综述与新文献追踪 | Zotero 分类、大模型，按功能配置 OpenAlex 等接口 | [研究综述](使用说明.md#research) · [新文献追踪](使用说明.md#tracking) |

使用云端解析时 PDF 会上传至所选服务。使用远程模型时相关文本会发送到模型服务。请确认资料可外发并留意额度。公式、图表、双栏排版及模型生成的结论请对照原文复核。反馈问题时不要上传个人配置、密钥、数据库、备份、未脱敏日志或私人论文。

## 后续更新与开发

在“设置 → 关于与更新”点“检查更新”。默认每天首次启动检查正式版，自动下载默认关闭。安装版下载后需确认安装，便携版校验后请退出并解压到新目录。同版本不会重复提示，使用早期 2.8.8 测试包的用户请手动运行一次正式版安装包。

开发使用 Windows x64、Python 3.12、Node.js 和 Inno Setup 7。详见[源码运行与构建](使用说明.md#developer)。隔离回归入口为 `python -I -B -X utf8 tools/test_isolated.py` 和 `node tests/test_bridge.js`。发布校验使用 `python tools/audit_release.py --with-worker`。

本项目采用 [GNU AGPL v3](LICENSE)。文舟 PaperSail 是独立社区项目，与 Zotero、MinerU 和 BabelDOC 的开发方无隶属关系。第三方名称用于说明兼容性或依赖。详见[第三方组件和许可](THIRD_PARTY_NOTICES.md)。
