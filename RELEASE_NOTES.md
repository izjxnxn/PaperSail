# 文舟 PaperSail 3.1.0 · 并行总结、论文看图与宽屏布局

[Windows x64 安装版](https://github.com/izjxnxn/PaperSail/releases/download/v3.1.0/PaperSail-3.1.0-Setup-x64.exe) · [便携版](https://github.com/izjxnxn/PaperSail/releases/download/v3.1.0/PaperSail-3.1.0-Portable-x64.zip) · [Zotero 桥接 2.3.7](https://github.com/izjxnxn/PaperSail/releases/download/v3.1.0/mineru-zotero-bridge.xpi) · [SHA-256 校验值](https://github.com/izjxnxn/PaperSail/releases/download/v3.1.0/SHA256SUMS.txt)

## 多篇论文同时阅读

在「设置 → AI 论文总结 → 并行阅读论文数」选择 **1～200 篇，默认 20 篇**。使用模型 API 时，每篇论文有独立的正文、图片、请求和进度。同一篇的分段阅读、撰写和复核仍按顺序进行。并行数不会改变所选模型、提示词和字数上限。本地 Agent 仍逐篇处理。

可只取消排队任务，也可停止全部阅读。已发出的请求可能计费，取消后返回的旧结果不会覆盖重新排队的任务。并行数是本机调度上限。遇到服务限流、网络超时或内存紧张时，请调低并行数。

## 图片、写入和宽屏

- 新配置默认开启看图，每篇最多 30 张，可调整。升级保留原来的开关和上限。使用 DeepSeek 官方 API 看图可选 [deepseek-flash](https://api-docs.deepseek.com/zh-cn/guides/vision/)。开始前请确认论文和图片允许发送给所选服务，留意图片用量和费用。
- 总结附件、可选笔记和索引依次写入。桥接 2.3.7 在写入前核对原文附件归属。若笔记写入失败，新建的卡片附件移入回收站，重试可复用本地卡片。
- 工作区与顶栏随窗口展开，分类栏可手动调整，长标题在宽屏上有更多显示空间。

## 从旧版升级

请等任务结束，备份数据并从托盘退出旧版。使用原 Windows 账户和原数据目录运行安装版，或把便携版完整解压到新目录。旧版无法直接打开迁移后的任务库。

请在 Zotero 中更新至桥接 2.3.7，并在文舟「设置 → 关于与更新」中核对。翻译引擎仍为 BabelDocWorker 2.9.1。Windows 安装程序及应用未进行代码签名，下载后请核对 SHA-256。

并行测试使用模拟模型和合成论文，另在独立的 Zotero 11 文库验证了导入和链接写入。测试不代表真实模型的吞吐量或读图准确率。请对照原文核实数值、公式和图表。
