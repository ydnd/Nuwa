<h1 align="center">
  <img src="docs/assets/icon.png" width="46" height="46" align="center" alt="">
  女娲 · Nuwa
</h1>

<p align="center">
  <strong>把 PDF、扫描件和照片转成可编辑的 Word，逐页对照原稿，直接修订文字和表格。</strong><br>
  免费开源 · 本机处理 · 无需登录 · 普通转换无需安装 Office
</p>

<p align="center">
  <b>简体中文</b> · <a href="docs/en.md">English</a> · <a href="docs/ja.md">日本語</a> · <a href="docs/ru.md">Русский</a> · <a href="docs/ko.md">한국어</a>
</p>

<h3 align="center">
  <a href="../../releases/download/v1.1.0-beta/Nuwa-Setup-x64.exe">⬇ 下载 Windows 版 · x64</a>
</h3>
<p align="center">
  v1.1.0 beta · 安装包未签名，请核对 <a href="../../releases/tag/v1.1.0-beta">发布页 SHA-256</a><br>
  <a href="docs/guide.md#下载安装">安装指南</a> · <a href="docs/guide.md">使用教程</a> · <a href="docs/privacy.md">隐私说明</a> · <a href="docs/development.md">从源码运行</a>
</p>

[![女娲操作演示。导入文件，把截图中的报价表还原成 Word 表格，再对照原件复核单价 8000。点击查看完整对照截图。](docs/assets/walkthrough-zh.gif)](docs/assets/compare-zh.png)

**一张截图里的表格，转完能改吗？** 在这份[模拟采购单](examples/sample.py)里，上半张表是嵌入 PDF 的截图，下半张是原生表格。女娲将它们分别还原成 4 × 4 和 2 × 2 的 Word 表格。[查看原件与成稿大图](docs/assets/compare-zh.png)

选中「服务器」一行的单价 `8000`，就能回到原图核对。3 台合计 24,000 元。如果把单价改为 8,100 元，记得把合计也改成 24,300 元。[跟着示例修订一次](docs/guide.md#一次修订单价的示例)

## 第一次使用

1. **安装**　Windows 10 / 11 x64 需 .NET Framework 4.8 或更高版本，预留 1 GB 空间。只需下载并安装 [`Nuwa-Setup-x64.exe`](../../releases/download/v1.1.0-beta/Nuwa-Setup-x64.exe)，已内置离线识别模型。从最初的 beta 升级时，请[先卸载旧版](docs/guide.md#安装与打开)。
2. **转换**　拖入一个或多个 PDF、JPG、PNG，点「开始转换」。默认在原件旁为每个输入生成一份 DOCX。遇到同名文件会自动编号。
3. **复核**　双击已完成的文件，查看「质量与复核」标记的页面。选中段落或单元格修改，按 **Ctrl + S** 另存修订稿。评分用来安排复核顺序，不能当作识别准确率。

<details>
<summary>查看桌面主界面</summary>

![女娲主界面，支持拖入文件、选择排版方式和保存位置](docs/assets/home-zh.png)

</details>

## 保留原样，还是方便修改？

**v1.1.0 beta** 支持在更多多栏报告中连续改写正文。列位置清晰的统计数据会优先还原为 Word 单元格。遇到图例、页眉或复杂表头，仍可能保留定位文字。[查看本版变化](docs/release.md)


| 你要处理的文档 | 转换目标 | 转完重点检查 |
| --- | --- | --- |
| 证明、通知、固定格式的表单 | **高保真**，优先保持原稿位置和换行 | 字体、分页、签章位置 |
| 报告、简历、需要增删段落的文档 | **自由编辑**，让连续正文随修改重新换行 | 多栏顺序、图注、页尾 |
| 报价单、扫描表格 | **自由编辑**，方便修改单元格和扩展行高 | 金额、小数点、合并单元格、跨页表头 |

[转换目标](docs/guide.md#转换目标和质量复核)和[排版方式](docs/guide.md#选对排版方式)可以分别选择。通常用「本地转换」即可。对分页要求高时，可选用本机安装的 Word 或 LibreOffice 精校。无需安装 Word 插件。

## 离线识别怎么工作？

- **电子稿和混排页**　优先读取已有文字和位置。遇到嵌入的表格截图，会尝试单独识别图片区域，保留插图。
- **扫描件和手机照片**　用本机 CPU 运行 OCR，结合文字坐标、表格线和版面信息重建段落与表格。支持中、英、日、俄、韩，自动判断不准时可在「转换设置」里手动指定语言。
- **模型与数据**　OCR 使用 PaddleOCR 的预训练模型，通过 RapidOCR 和 ONNX Runtime 在本机运行。转换无需在线 OCR 服务。修订记录保存在本机，详情见[数据存储与隐私](docs/privacy.md)和[模型来源](THIRD_PARTY.md)。

低清照片、手写、竖排旧书和复杂公式仍可能漏字或保留为图片。重要数字请对照原稿。Word 中的签章只能保留可见外观，数字签名请在原 PDF 中验证。

## 反馈与开发

[报告转换或安装问题](../../issues/new?template=bug_report.md)时，请用虚构数据说明页码、转换模式、预期效果和实际结果。Issues 公开可见，请勿上传真实原件、签章、账户信息或完整日志。

[开发指南与 Python 接口](docs/development.md) · [构建 Windows 安装包](docs/development.md#生成单文件安装程序) · [版本说明](docs/release.md) · [代码签名政策](docs/code-signing.md)

自研代码采用 [Apache-2.0](LICENSE)。[第三方组件与模型](THIRD_PARTY.md)分别遵循上游条款。另见[数据使用偏好](CLAUDE.md)。

## 社区交流

[LINUX DO](https://linux.do/) · 真诚、友善、团结、专业的开发者社区
