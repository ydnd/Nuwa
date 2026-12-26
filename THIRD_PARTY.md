# 第三方组件与可选模型

本仓库提供女娲（Nuwa）源码。Python 包由使用者的包管理器安装，第三方程序和模型权重不随源码提交。项目的 Apache-2.0 声明仅用于自研代码。下表方便定位上游，不能替代各组件的许可文本和二次分发审查。

| 功能 | 上游 |
|---|---|
| PDF 解析与渲染 | [pdfplumber](https://github.com/jsvine/pdfplumber)、[pdfminer.six](https://github.com/pdfminer/pdfminer.six)、[pypdf](https://github.com/py-pdf/pypdf)、[pypdfium2 与 PDFium](https://github.com/pypdfium2-team/pypdfium2) |
| DOCX 和 XML | [python-docx](https://github.com/python-openxml/python-docx)、[lxml](https://lxml.de/) |
| 图像与推理 | [Pillow](https://github.com/python-pillow/Pillow)、[NumPy](https://numpy.org/)、[OpenCV Python](https://github.com/opencv/opencv-python)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)、[RapidOCR](https://github.com/RapidAI/RapidOCR) |
| 可选模块与测试 | [PDF Oxide](https://github.com/yfedoseev/pdf_oxide)、[pywin32](https://github.com/mhammond/pywin32)、[ReportLab](https://pypi.org/project/reportlab/) |

版本范围见 [pyproject.toml](pyproject.toml)。基础 OCR 来自 rapidocr-onnxruntime 的依赖包。额外模型不自动联网下载。可选排版软件由使用者自行安装，Windows 桌面版 Word、.NET Framework 和 LibreOffice 均未随此项目提供。

使用 `-DirectML` 构建时，文字检测可选用 [onnxruntime-directml 1.22.0](https://pypi.org/project/onnxruntime-directml/1.22.0/)。安装程序会收录该包中的 DirectML 运行库，并将许可、第三方声明和隐私说明放在 `ThirdParty/onnxruntime-directml`。发布前请单独检查随附二进制组件的分发条件和签名服务要求。

## 桌面开发工具

- Windows 桌面外壳使用 .NET Framework 的 WPF 和 C# 编译器。队列逻辑使用 [Rust](https://www.rust-lang.org/) 标准库，由 `rustc` 直接编译。源码树不包含编译器或链接器。
- 本地引擎使用 [PyInstaller](https://pyinstaller.org/) 构建。仓库不包含打包后的应用、Office、字体或模型。二进制分发前请逐项复核随附组件及许可。
- 产品图标取自 [主窗口矢量图形](desktop/Main.xaml)，对照配图来自 [合成报价单](examples/sample.py)。截图中的价格和设备均为演示数据。

## Windows 安装程序

[NSIS](https://nsis.sourceforge.io/Download) 用于生成当前用户安装程序及卸载程序。安装包内的 `ThirdParty` 目录提供编译工具声明、构建环境包清单、模型校验值及可收集到的上游许可。安装版带有基础 OCR 和日俄韩模型。其他可选模型按构建时的本地可用情况收录。构建环境清单也含开发依赖，不能据此推断所有开发工具均随应用安装。

## 增强模型

使用可编辑安装，从仓库根目录按需放置下列文件。启用前请先核对模型卡、来源、版本及使用条款。代码中的哈希用于验证文件是否匹配，不能证明分发授权。

| 可选功能 | 本地位置 | 来源 |
|---|---|---|
| 版面定位 | `.lab/models/PP-DocLayoutV4_onnx/inference.onnx` | [PaddlePaddle 固定版本](https://huggingface.co/PaddlePaddle/PP-DocLayoutV4_onnx/tree/beb3488e0d7f3a3610d5dc9c2277de8fbdf40d1c) |
| 增强扫描公式 | `.lab/models/pix2text-mfr-1.5-onnx-cache/` 下的 `encoder_model.onnx`、`decoder_model_merged.onnx`、`tokenizer.json` | [社区导出版本](https://huggingface.co/strangelab/pix2text-mfr-1.5-onnx-cache/tree/7b65184e1789147506b8e18e1ccad7ccaaed7cc3) |
| 基础扫描公式 | `.lab/formula16/` 下的 `encoder.onnx`、`decoder.onnx`、`image_resizer.onnx`、`tokenizer.json` | [RapidLaTeXOCR](https://github.com/RapidAI/RapidLaTeXOCR/releases/tag/v0.0.0) |
| 日文、俄文、韩文 OCR | `.lab/models/` 下的 `ch_PP-OCRv5_rec_mobile.onnx`、`eslav_PP-OCRv5_rec_mobile.onnx`、`korean_PP-OCRv5_rec_mobile.onnx` | [RapidAI 模型库](https://www.modelscope.cn/models/RapidAI/RapidOCR) 与 [RapidOCR 模型清单](https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml) |
| 插图英文复读 | `.lab/models/en_PP-OCRv5_rec_mobile.onnx` | [RapidOCR 模型列表](https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml) |
| 桌面快速草稿和智能加速 | `.lab/models/PP-OCRv6_rec_tiny.onnx` | [RapidOCR 模型列表](https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml) |

仅使用可信来源的权重。若准备自行分发客户端或模型，请分别复核每个文件、模型权重、原生库、字体和第三方声明的要求。

## 日文、俄文、韩文识别模型

在源码根目录运行 `python -m paperword.languages --install ja ru ko`。此命令按需从 RapidAI/RapidOCR 的 v3.10.0 版本下载模型，并按 [SHA-256 清单](paperword/languages.py)校验。可只写所需语言代码。桌面开发版在构建时引用本地模型，转换时不会联网。权重不随源码发布。再分发前请核对上游模型条款。

From the source checkout, run `python -m paperword.languages --install ja ru ko` before building. List only the languages you need. This explicit setup step downloads and verifies model files. Conversion runs offline.
