# 文舟 PaperSail 4.0.0

适用于 Windows 10 / 11 x64。[安装版](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.0/PaperSail-4.0.0-Setup-x64.exe) · [完整便携版](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.0/PaperSail-4.0.0-Portable-x64.zip) · [Zotero 插件](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.0/mineru-zotero-bridge.xpi) · [SHA-256 校验文件](https://github.com/izjxnxn/PaperSail/releases/download/v4.0.0/SHA256SUMS.txt)

## 升级步骤

1. 备份文库和配置，从系统托盘退出文舟。安装新版，或把便携包解压到新目录。Windows 安装包未签名，请从本页下载并核对 SHA-256。
2. 在 Zotero 的插件管理器中从文件安装 `mineru-zotero-bridge.xpi`，确认插件版本为 **2.5.0**。旧插件无法同时写入两份总结。
3. 需要双语 PDF 时，在“设置 → 关于与更新”启用或升级至 **BabelDocWorker 2.10.0**。核对显示 **PP-DocLayoutV4**，再点“检查翻译引擎”。安装版和便携版均含引擎和版面权重，首次使用可能还需下载字体等资源。

## 论文全文总结

每篇生成独立的 `SUM_ZH_作者_题名.md` 和 `SUM_EN_作者_题名.md`。从论文题名开始，只写论文内容，去掉模型署名、处理记录、检索标记和额外总结笔记。主要发现按每项工作说明结果、比较对象和证据支持范围。原文有实质内容时再写理论与模型、数值算法。

已有总结默认跳过，升级不会改写旧稿。主工具栏移除了“重新总结”。需要更新旧稿时，可在“更多操作”中生成候选并审核。条目存在多份 Markdown 全文时，先提示整理原文，避免无效调用。

## 保留排版翻译

飞桨 [PP-DocLayoutV4](https://huggingface.co/PaddlePaddle/PP-DocLayoutV4_onnx) 在本机分析页面和阅读顺序，BabelDOC 0.8.2 使用 PDF 文字层保留原公式和排版。可以单独选择翻译模型支持的推理强度。默认关闭段内富文本样式，减少细碎样式对翻译的影响。质量报告列出疑似漏译页和片段，复杂公式、图表和短句仍需对照原文核实。

## 格式转换

没有 Markdown 全文时可先配置 MinerU，转换完成后接续中英文总结。带文字层的 PDF 可以直接做双语翻译。纯图片扫描件可在译审中使用 MinerU OCR。云端解析会上传文档，远程模型可能接收论文内容并产生费用。请先确认资料授权和服务额度。

[完整使用手册](https://github.com/izjxnxn/PaperSail/blob/v4.0.0/使用说明.md)
