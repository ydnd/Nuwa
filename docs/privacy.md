# Privacy policy · 隐私说明

**Nuwa (女娲) · Windows x64 · v1.1.0 beta · 2026-12-28**

## 文件在本机怎样处理

女娲在本机读取用户选定的 PDF、JPG 或 PNG，进行识别、排版、检查和修订。安装版内置转换需要的模型。普通转换不要求登录，也不需要在线 OCR 服务。应用代码不将原件、成稿、识别文字或修订记录上传给项目维护者。用户可以选择 Word 或 LibreOffice 在本机排版；「自动选择」也可能启动这些程序。

| 数据 | 默认位置和用途 | 如何处理 |
| --- | --- | --- |
| 原件、成稿和用户另存的文件 | 默认在原件所在文件夹生成一份 DOCX。用户也可选择目标文件夹、另存修订稿和清单。文件可能包含签章、金额、文字及文档属性。 | 由用户保管。卸载不删除这些文件。分享前检查正文、图片、文件名和文档属性。 |
| 继续修订记录 | 桌面端完成转换后尝试保存到 `%LOCALAPPDATA%\PaperWord\Review`。记录可能含输入与输出路径、摘要、页码、识别片段、坐标、建议和压缩的检查报告。 | 使用当前 Windows 用户的 DPAPI 保护。关闭应用后可删除不需要的记录。删除后相应文档无法按原记录继续修订，已有 DOCX 不受影响。 |
| 界面语言 | `%LOCALAPPDATA%\PaperWord\language.txt` 记录语言代码。 | 关闭应用后可以删除以重置偏好。卸载会保留语言偏好和修订记录。 |
| 临时文件 | 系统临时目录中的会话子目录可能有照片生成的 PDF、识别报告、校样、修订预览及临时成稿。 | 正常结束时尝试清理。程序崩溃、强制退出或文件被占用时可能残留。退出后只清理已确认属于该次会话的文件。 |

清空任务队列不会删除磁盘文件。DPAPI 仅保护相应的修订记录，不保护导出的 DOCX、清单或临时文件。与用户使用同一 Windows 账户的程序可能访问这些数据。使用共享电脑时请使用独立账户和受限目录。若选择同步盘、共享盘或网络路径，相应服务可能复制文件。

## 第三方处理与网络

- **推理运行库。** 本版使用 ONNX Runtime 1.22.1 CPU 版。微软的[运行库说明](https://github.com/microsoft/onnxruntime/blob/v1.22.1/docs/Privacy.md)指出，官方 Windows 构建默认启用平台诊断事件。女娲在各工作进程加载模型、创建会话前调用 `disable_telemetry_events()`。若该接口缺失或调用失败，相应模型停止初始化，可能改为保留图像。此设置只对当前进程的运行库生效，不修改系统设置。最初的 beta 未显式关闭该机制，建议升级。请参阅[微软隐私声明](https://privacy.microsoft.com/privacystatement)。
- **外部程序。** Microsoft Word、LibreOffice、操作系统、同步服务和安全软件可能按自己的设置生成缓存、最近记录、诊断或网络请求。若需避免调用排版软件，请选择「本地转换」。参阅 [Microsoft](https://privacy.microsoft.com/privacystatement) 和 [The Document Foundation](https://www.libreoffice.org/about-us/privacy/privacy-policy/) 的说明。
- **下载与反馈。** GitHub 托管代码和安装包。下载或在 Issues 公开发帖时适用 [GitHub 隐私声明](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement)。请用[合成样例](../examples/sample.py)描述问题，不要提交真实原件、成稿、签章、二维码、完整日志或联系方式。项目不需要查看你的文档来回答一般隐私问题。
- **命令行与开发者。** 指定 `--report`、`--proof` 或 Python 缓存目录后，可能留下可阅读的内容及位置数据。请自行管理这些文件。开发者安装依赖、模型或构建工具时会联系相应的软件源，详见[组件清单](../THIRD_PARTY.md)。

## English

Nuwa reads selected documents and images on the device and generates editable Word documents locally. Standard conversion requires no account or online OCR. The installed application includes the models. Nuwa's own conversion code does not send documents, extracted text, results or review records to the maintainers. A local conversion can still involve third-party platform diagnostics.

The desktop app normally saves one DOCX per input. Additional exports, reports and proof files can contain original text and identifying details. Inspect content and document properties before sharing. The app attempts to save a compressed review report, paths, hashes and page position under `%LOCALAPPDATA%\PaperWord\Review`, protected for the current Windows account using DPAPI. That protection does not extend to exports, temporary files or other software running as the same user. A language code is stored in `%LOCALAPPDATA%\PaperWord\language.txt`.

The queue is separate from stored data. Uninstalling retains documents, review records and language preferences. Close Nuwa before removing local records or preferences. Removing a record removes the ability to resume that review. Temporary working documents, images and reports are normally cleaned up when sessions end. Crashes and file locks can leave copies. Users of the CLI and Python API are responsible for files they choose to persist, including OCR caches.

The [Windows ONNX Runtime disclosure](https://github.com/microsoft/onnxruntime/blob/v1.22.1/docs/Privacy.md) describes platform telemetry events enabled by default. In this CPU release, Nuwa calls `disable_telemetry_events()` in each worker before it creates inference sessions. If the call fails or is unavailable, model initialization stops. This process-level change does not alter Windows settings. The first beta did not explicitly disable these events. See the [Microsoft Privacy Statement](https://privacy.microsoft.com/privacystatement). Automatic or explicit layout checks can invoke local Word or [LibreOffice](https://www.libreoffice.org/about-us/privacy/privacy-policy/). External applications, cloud-synced folders and operating system services follow their own policies.

[GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement) hosts downloads and public Issues. For privacy questions, use a general public Issue without personal information. Use only synthetic examples and redacted error descriptions. No user documents are needed for code signing.

[Code signing policy](code-signing.md) · [使用指南](guide.md) · [Third-party components](../THIRD_PARTY.md)
