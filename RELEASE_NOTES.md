# 文舟 PaperSail V2.8.8

[下载安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/PaperSail-2.8.8-Setup-x64.exe) · [下载便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/PaperSail-2.8.8-Portable-x64.zip) · [桥接插件](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/mineru-zotero-bridge.xpi) · [SHA-256 校验值](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/SHA256SUMS.txt)

Windows 10 / 11 x64。安装版和便携版任选其一，都包含 **文舟桥接 2.3.4** 和 **BabelDocWorker 2.8.8（BabelDOC 0.8.2）**。无需安装 Python。请从本仓库下载，程序未数字签名。

## V2.8.5 用户可以直接升级

1. 在原电脑、原 Windows 账户下，等任务结束，右击托盘图标退出。按 `Win + R` 打开 `%LOCALAPPDATA%\ZoteroMinerU`，备份整个目录，另行备份文库和外部输出。使用自定义路径的用户备份实际数据目录。
2. 运行 `PaperSail-2.8.8-Setup-x64.exe`，使用默认程序目录。**无需卸载旧版或逐版升级，不要覆盖旧便携目录或删除数据目录。** 选择便携版时解压至新目录，运行 `PaperSail.exe`。
3. 从开始菜单打开文舟。若旧版使用 `MINERU_ZOTERO_HOME` 或 `--data-dir`，首次打开前继续指定同一路径。安装器会预检，首次迁移会在原数据目录的 `backups\before-2.8.8-*` 中备份配置、配对、术语表及任务数据库。
4. 核对服务配置、历史任务、输出路径和自动任务，再开始批量处理。若出现空白配置，先退出并核对账户及数据目录。不要用旧备份覆盖已产生新任务的数据库。换电脑或账户后可能需要重新输入密钥。

## 两个组件请分别确认

- **Zotero 桥接插件**　V2.8.5 用户须手动更新一次。在 Zotero 的“工具 → 插件 → 齿轮 → 从文件安装插件”中选择随包的 [mineru-zotero-bridge.xpi](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/mineru-zotero-bridge.xpi)，无需先卸载。按提示重启，回文舟“设置 → 关于与更新”点“重新检测”，确认 2.3.4 已匹配。此后 Zotero 可按插件更新设置检查新版。
- **翻译引擎**　在“设置 → 关于与更新”点“升级至 2.8.8”或“启用 2.8.8”。缺包时可导入[独立引擎 ZIP](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.8/BabelDocWorker-2.8.8-Windows-x64.zip)。完成后点“检查翻译引擎”。缺失的模型和字体首次按需下载，约 300 MB。只转换 Markdown 或总结可跳过。
- **自动更新和回退**　主程序与引擎各自每日检查，自动下载或切换默认关闭。需要自动升级引擎时勾选“空闲时自动下载、校验并切换”并保存。翻译结束后可回退到上一个校验通过的受管理引擎，回退后会暂停自动重装该版本。

## 相比 V2.8.5

- 新增文舟界面、图标、按用户安装和便携发行，改进任务恢复、数据迁移与备份。
- 更新入口迁至 PaperSail，新增安装包、插件与独立引擎的版本及完整性检查。主程序安装仍需用户确认。
- 更新双语 PDF 排版引擎，改进编号参考文献页处理。复杂公式、插图和混排页面仍需对照原文检查。

使用早期 2.8.8 测试包时请手动安装本次正式版一次，同版本不会自动覆盖。详见[完整升级指南](https://github.com/izjxnxn/PaperSail/blob/v2.8.8/README.md)和[使用手册](https://github.com/izjxnxn/PaperSail/blob/v2.8.8/使用说明.md)。
