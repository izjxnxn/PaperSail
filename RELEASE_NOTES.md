# 文舟 PaperSail 2.9.0 · 本地 AI Agent 与新版桌面界面

[Windows x64 安装版](https://github.com/izjxnxn/PaperSail/releases/download/v2.9.0/PaperSail-2.9.0-Setup-x64.exe) · [便携版](https://github.com/izjxnxn/PaperSail/releases/download/v2.9.0/PaperSail-2.9.0-Portable-x64.zip) · [桥接插件 2.3.6](https://github.com/izjxnxn/PaperSail/releases/download/v2.9.0/mineru-zotero-bridge.xpi) · [SHA-256](https://github.com/izjxnxn/PaperSail/releases/download/v2.9.0/SHA256SUMS.txt)

## 用本机已有的 Agent 阅读和翻译论文

1. 打开「设置 → 本地 AI Agent」，核对豆包工作（Doubao CLI）、Codex 或 DeepSeek Harness 的安装位置与登录状态。
2. 在「AI 论文总结」和「双语翻译」中分别选择调用方式，点击「获取模型」，选择模型和推理强度，保存设置。推理强度由 Agent 自身的参数控制。旧版 API 和 Ollama 配置继续可用。
3. 在文献列表中勾选一篇论文，点击「AI 总结」或「双语 PDF」。使用本机 CLI 仍可能向云端发送论文内容、使用账号额度并保存会话，请确认资料允许发送。

## 阅读和排版

- 新增「文件精读」。初稿和独立复核均校验全文分段、图片读取记录及必要的 PDF 页码。DeepSeek Harness 当前只支持无图精读。
- 同篇论文的翻译与总结分别复用会话。不同论文独立处理。上下文用满后提供原文材料给新会话。
- 加强段落编号和公式占位符校验。标记数量不一致时，仅要求 Agent 在同一会话中重新翻译该批一次。复查仍然失败时停止排版，避免挂载未完成的译稿。修复部分插图中旋转文字遗漏的问题。
- 新界面支持调整侧栏宽度，提供跟随系统、浅色和深色外观，改善高 DPI 下的导航与设置布局。

## 升级与使用限制

使用原 Windows 账户和原数据目录。升级前备份文库、输出文件和任务数据。退出旧版后安装，或将便携版解压到新目录。沿用桥接插件 2.3.6 和 BabelDocWorker 2.8.8。

长文翻译耗时和调用量较高，建议逐篇处理，留意所选服务的可用性与账号额度。完成后请对照原文复核图表、术语和公式。第三方 Agent 需要自行安装并登录。处理保密论文时请遵循所在机构的数据使用要求。
