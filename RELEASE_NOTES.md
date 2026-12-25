# 文舟 PaperSail 2.8.15 · MinerU 批量上传与长文档拆分

[下载安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.15/PaperSail-2.8.15-Setup-x64.exe) · [下载便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.15/PaperSail-2.8.15-Portable-x64.zip) · [桥接 2.3.6](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.15/mineru-zotero-bridge.xpi) · [SHA-256](https://github.com/izjxnxn/PaperSail/releases/download/v2.8.15/SHA256SUMS.txt)

## 本版变化

- **批量并发上传**　在“设置 → MinerU 云端解析”中设置并发文献数，默认 20 篇，可选 1～50 篇。相同解析选项的文献一起申请上传链接，每批最多 50 份文件。云端排队和实际解析速度由 MinerU 决定。
- **长文档自动拆分**　PDF 超过 200 页或 200 MB 时，在本机拆成每份最多 160 页的独立文件。仍超限时继续按页拆分，原件保持不变。全部解析完成后，按原始页序合并成一个 Markdown 附件。跨段表格和公式请对照原文复核。
- **断点恢复与凭证提醒**　上传响应丢失时先核对云端进度。解析失败可单独重试失败分段。Token 过期时暂停提交并提示前往官网更换。请使用原账号的新 Token，保存后再继续。

## 从旧版本升级

1. 先等待任务结束，备份文舟数据目录和外部输出。请继续使用原 Windows 账户和原数据目录，以保留配置、密钥、插件配对和历史任务。
2. 有更新入口的版本可使用“设置 → 关于与更新 → 检查更新”。也可从托盘退出旧版后直接运行安装包。便携版请完整解压到新目录。无需逐版安装。
3. 首次迁移前自动备份，升级后请核对服务配置、并发数、输出路径和历史记录。旧版不能直接打开升级后的任务库。桥接仍为 2.3.6，翻译引擎仍为 BabelDocWorker 2.8.8，已有用户无需重装。

适用于 Windows 10 / 11 x64 和 Zotero 个人文库。安装版与便携版均包含桥接和翻译引擎包，任选其一。Windows 程序未数字签名。

[完整使用手册](https://github.com/izjxnxn/PaperSail/blob/v2.8.15/使用说明.md) · [旧版升级与数据备份](https://github.com/izjxnxn/PaperSail/blob/v2.8.15/README.md#upgrade-285)
