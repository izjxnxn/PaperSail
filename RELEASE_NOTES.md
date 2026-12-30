# 文舟 PaperSail 4.0.7

[Windows 安装版](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.7/PaperSail-4.0.7-Setup-x64.exe) · [完整便携版](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.7/PaperSail-4.0.7-Portable-x64.zip) · [Zotero 插件](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.7/mineru-zotero-bridge.xpi) · [SHA-256 校验文件](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.7/SHA256SUMS.txt)

**升级前请等待在办任务结束。完全退出后再打开文舟，会取消上次仍在排队的总结和翻译。** 这也适用于等待低价时段的任务。请按需重新提交。已完成的附件保留。

## 相比 4.0.1 的主要变化

- **精简双语总结**。首段交代研究对象、方法和主要发现，正文保留模型假设、关键数据、对照和适用范围。已有总结会跳过。模型可能误写公式或数值，引用前请核对原文。
- **翻译参考相邻正文**。通过模型 API 生成双语 PDF 时，默认参考前后各至多两段原文，沿用并发设置。可在翻译设置中关闭。
- **DeepSeek 低价工作**。默认关闭。开启后按北京时间安排新任务，高峰时已开始的论文继续处理，排队任务等待下一个低价时段。跨入高峰后的请求可能按高峰价计费。保持程序运行且电脑唤醒即可继续等待。
- **工作列表**。通过不同颜色区分完成、处理中、排队、未开始、等待和失败。在文献列表左下角可切换“转换后自动总结”，新配置默认关闭。

## 安装与升级

适用于 Windows 10 / 11 x64。备份文库和数据目录后，运行安装版或将便携版完整解压到新目录。打开“设置 → 关于与更新”，启用或升级至随包的 BabelDocWorker 2.10.3（BabelDOC 0.8.2）。已安装 Zotero 桥接插件 2.5.0 的用户可继续使用。使用云服务前请确认论文可外发并留意费用。
