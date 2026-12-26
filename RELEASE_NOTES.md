# 文舟 PaperSail 3.0.0 · 论文译审、多格式导出与扫描件翻译

[Windows x64 安装版](https://github.com/izjxnxn/PaperSail/releases/download/v3.0.0/PaperSail-3.0.0-Setup-x64.exe) · [便携版](https://github.com/izjxnxn/PaperSail/releases/download/v3.0.0/PaperSail-3.0.0-Portable-x64.zip) · [Zotero 桥接 2.3.6](https://github.com/izjxnxn/PaperSail/releases/download/v3.0.0/mineru-zotero-bridge.xpi) · [SHA-256 校验值](https://github.com/izjxnxn/PaperSail/releases/download/v3.0.0/SHA256SUMS.txt)

## 逐段对照原文，修改后直接导出

从「文献与任务」右上角打开本地 PDF，或右键文献选择「译审与导出」。普通电子论文可用 MinerU 解析，扫描件可选 OCR。已有对应的 MinerU ZIP 或 JSON 时可直接导入。

- 按原文页码、图表、公式或关键词定位。可校正识别结果、编辑译文、撤销修改，按页或按段重译。
- 维护和合并 CSV 术语库。调整字号后可离线重新排版，无需重新请求翻译。
- 导出双语 HTML、可编辑 Word、双语 PDF、中文 PDF、Markdown、TXT 和 JSON。HTML 可切换原文、中文与双语视图。
- 提高公式上下标、导数点、长根号、图表说明及多栏续句的保留度。优化密集表格字号，并对表格数值和行内公式标记进行检查。

## 常规双语 PDF

转换、翻译与精读共用选定的原文附件。新增指定页试译、原文侧链接恢复、可选简单表格翻译及翻译质量报告。按页试译不写回文库。

## 从旧版升级

请先备份数据并从托盘退出旧版。使用原 Windows 账户和原数据目录运行安装版，或把便携版完整解压到新目录。旧版无法直接打开迁移后的任务库。

Zotero 桥接保持 2.3.6。常规双语 PDF 请在「设置 → 关于与更新」中启用或升级到随附的 BabelDocWorker 2.9.1，内含 BabelDOC 0.8.2。首次使用可能需要另行下载模型和字体。Windows 安装程序及应用未进行代码签名，下载后请核对 SHA-256。

## 使用前请留意

译审翻译使用已配置的模型 API。云端解析和 OCR 会上传 PDF，远程翻译会发送有关文字、术语和上下文，请确认材料允许外发并留意服务额度。常规双语 PDF 仍支持本地 Agent。

Word 会重新分页。低清扫描件、复杂多行积分和带重音的人名仍可能存在识别偏差，请对照 PDF 原页核实。图内文字与参考文献可能保留原文。分享导出文件前请检查其中的原文、插图和编辑历史。
