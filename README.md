# 文舟 PaperSail

把 Zotero 个人文库里的论文整理成可检索的 Markdown、总结卡片和保留原文排版的双语 PDF。可以只处理一篇论文，也可以按分类批量处理、生成综述和追踪新文献。

**Windows 10 / 11 x64 · V2.8.9**　[下载安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/PaperSail-2.8.9-Setup-x64.exe) · [下载便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/PaperSail-2.8.9-Portable-x64.zip) · [SHA-256 校验值](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/SHA256SUMS.txt)

[使用手册](使用说明.md) · [本版变化](RELEASE_NOTES.md) · [全部版本](https://github.com/izjxnxn/PaperSail/releases) · [数据与安全](SECURITY.md)

| 选择 | 适合谁 | 如何启动 |
| --- | --- | --- |
| 安装版（推荐） | 首次使用、从 2.8.5 直接升级、已有安装版 | 运行 `PaperSail-2.8.9-Setup-x64.exe`，以后从开始菜单打开“文舟 PaperSail” |
| 便携版 | 不希望注册安装程序 | 将 `PaperSail-2.8.9-Portable-x64.zip` 完整解压到新文件夹，运行 `PaperSail.exe` |

二选一即可。两种包都带有桥接插件和翻译引擎压缩包，无需 Python。便携版也默认使用当前 Windows 账户的数据目录。GitHub 自动生成的 Source code 仅供开发。Windows 程序未签名，建议从本仓库下载并对照校验值。

## V2.8.9 修复了什么

浏览设置时，滚轮不再改变解析模型、文档语言、保存方式、端口或其他参数。文献状态筛选和研究综述设置也已覆盖。即使刚刚点过控件，滚轮仍会滚动页面。展开下拉框后可以滚动浏览，单击选项才会选中。可编辑模型仍可直接输入，数值框保留微调按钮和键盘操作。

## 从 V2.8.8 正式版更新

1. 在“设置 → 关于与更新”点击“检查更新”。默认每天首次启动时自动检查。若今天已经检查过，手动检查可立即获取新版本。
2. **使用安装版**时，点击“下载更新”。如希望发现新版后自动下载，请勾选“自动下载新版安装包，安装前仍需确认”并保存设置。程序会验证下载大小和 SHA-256。下载完成后，选择“退出并安装”或“任务结束后安装”，再按安装向导操作。可选择“下次退出时安装”或稍后处理。
3. **继续使用便携版**时，在更新页面下载便携 ZIP。退出旧程序后解压到新目录，启动新版 `PaperSail.exe`。开启自动下载安装包会获取安装版，便携 ZIP 需要单独选择。
4. 首次启动后，确认版本为 2.8.9，检查服务配置、历史任务和输出目录。桥接仍为 **2.3.4**，翻译引擎仍为 **BabelDocWorker 2.8.8 / BabelDOC 0.8.2**。已经使用这两个版本的用户无需重新安装组件。

**保留数据的条件**　使用同一台电脑、同一 Windows 账户和原数据目录。建议先从托盘退出并备份数据，尤其是使用自定义路径时。升级会保留原配置和任务库，并在首次迁移时创建快照。无需先卸载。安装仍由用户确认。

如果“检查更新”无法连接 GitHub，或使用仓库更名前的 2.8.7、2.8.8 测试包，请下载本页顶部的安装版手动更新一次。旧测试版可能因文件大小限制或插件地址校验失败而无法在线更新。

## 从 V2.8.5 直接升级并保留配置和历史任务

**可以从 V2.8.5 直接安装 V2.8.9，无需逐版升级。** V2.8.5 公开版为解压运行的程序。新版单独安装，启动时沿用旧数据。

1. **退出并备份。** 等转换、总结、综述与翻译结束。确认原有自动任务设置符合预期，再右击系统托盘图标退出。按 `Win + R`，输入 `%LOCALAPPDATA%\ZoteroMinerU`，把整个目录复制到安全位置。另行备份 Zotero 文库和链接附件、输出目录。保留旧程序文件夹。
2. **安装到独立位置。** 运行上方安装版，默认路径是 `%LOCALAPPDATA%\Programs\PaperSail`。不要指向旧版 `dist`、文库或数据目录。已有 PaperSail 安装版可使用原安装位置。安装器会先检查程序锁、配置解密与任务库。
3. **用同一份数据启动。** 默认用户直接从开始菜单打开文舟。旧版若用过 `MINERU_ZOTERO_HOME`，请继续让安装器、文舟及 Zotero 使用原路径。若用过 `--data-dir`，请在首次打开新版前给新快捷方式加回相同参数，默认快捷方式不会继承旧参数。
4. **核对后再批量运行。** 首次迁移会在原数据目录的 `backups\before-2.8.9-*` 下保存已有的设置、桥接配对、术语表及任务库快照。核对服务配置、输出路径、历史记录与待处理任务，再按下文更新插件和引擎。原有自动任务可能恢复。确认正常后可移除旧快捷方式。

> **如果打开后像全新安装**，先退出，不要重新配置或清空旧目录。核对 Windows 账户与自定义路径，确认原目录中有 `settings.json` 和 `jobs-v2.sqlite3`。升级检查报错时保留备份与报错信息。不要混用不同时点的数据库和 WAL 文件，也不要在新旧版本间交替写入。自动快照不含文库、外部输出、缓存或全部工作文件。换机或换账户可能需要重新填写受 Windows DPAPI 保护的密钥。

## 更新 Zotero 桥接插件

文舟通过本机桥接插件接收文献变化并写入附件。插件声明兼容 Zotero 7 至 10.0.x 的个人文库。请先在 Zotero 的高级设置中允许本机其他应用与 Zotero 通信。

1. **从 V2.8.5 升级的用户需要手动安装一次。** 在文舟设置中点“安装/更新 Zotero 插件…”，或单独下载 [mineru-zotero-bridge.xpi](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/mineru-zotero-bridge.xpi)。保留原文件名和扩展名。
2. 打开 Zotero → 工具 → 插件 → 齿轮 → 从文件安装插件，选择 XPI，按提示启用或重启。插件沿用原 ID，无需先删除旧插件。
3. 回到文舟“设置 → 关于与更新”，点“重新检测”，确认显示 **2.3.4 已匹配**，并刷新 Zotero 连接。更高的兼容版本可以保留。

此后 Zotero 可按插件更新设置读取 [更新清单](https://github.com/izjxnxn/PaperSail/releases/latest/download/updates.json)。禁用自动更新时可重复上述步骤。主程序安装器不会直接修改 Zotero 配置文件。

## 启用、升级与回退翻译引擎

- **首次使用或从旧版升级**　打开“设置 → 关于与更新”。有旧引擎时点“升级至 2.8.8”，新装点“启用 2.8.8”。目标为 **BabelDocWorker 2.8.8 / BabelDOC 0.8.2**。等待校验与自检完成，再点“检查翻译引擎”。缺少的版面模型和字体首次按需下载，约 300 MB。只做 Markdown 或总结可跳过。
- **离线导入**　如果随包资源缺失，使用“导入引擎包”选择 [BabelDocWorker-2.8.8-Windows-x64.zip](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.9/BabelDocWorker-2.8.8-Windows-x64.zip)，无需自行解压。模型和字体需另行准备，详见[资源说明](使用说明.md#engine-resources)。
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

## 开发与验证

开发使用 Windows x64、Python 3.12、Node.js 和 Inno Setup 7。详见[源码运行与构建](使用说明.md#developer)。隔离回归入口为 `python -I -B -X utf8 tools/test_isolated.py` 和 `node tests/test_bridge.js`。发布校验使用 `python tools/audit_release.py --with-worker`。

构建后，将 [V2.8.8 正式版](https://github.com/izjxnxn/PaperSail/releases/tag/v2.8.8) 的 `PaperSail-2.8.8-source.zip` 和安装版放在同一个文件夹，运行 `python -I -B tools/qa_upgrade.py <旧版源码包路径>`。该脚本在临时目录中校验版本与摘要，使用模拟配置和任务验证便携启动、安装版升级、重复启动、修复和卸载。

本项目采用 [GNU AGPL v3](LICENSE)。文舟 PaperSail 是独立社区项目，与 Zotero、MinerU 和 BabelDOC 的开发方无隶属关系。第三方名称用于说明兼容性或依赖。详见[第三方组件和许可](THIRD_PARTY_NOTICES.md)。
