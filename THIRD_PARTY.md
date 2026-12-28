# 第三方组件与可选模型

本仓库提供女娲（Nuwa）源码。Python 包由使用者的包管理器安装，第三方程序和模型权重不随源码提交。项目的 Apache-2.0 声明仅用于自研代码。下表方便定位上游，不能替代各组件的许可文本和二次分发审查。

| 功能 | 上游 |
|---|---|
| PDF 解析与渲染 | [pdfplumber](https://github.com/jsvine/pdfplumber)、[pdfminer.six](https://github.com/pdfminer/pdfminer.six)、[pypdf](https://github.com/py-pdf/pypdf)、[pypdfium2 与 PDFium](https://github.com/pypdfium2-team/pypdfium2) |
| DOCX 和 XML | [python-docx](https://github.com/python-openxml/python-docx)、[lxml](https://lxml.de/) |
| 图像与推理 | [Pillow](https://github.com/python-pillow/Pillow)、[NumPy](https://numpy.org/)、[OpenCV Python](https://github.com/opencv/opencv-python)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)、[RapidOCR](https://github.com/RapidAI/RapidOCR) |
| 可选模块与测试 | [PDF Oxide](https://github.com/yfedoseev/pdf_oxide)、[pywin32](https://github.com/mhammond/pywin32)、[ReportLab](https://pypi.org/project/reportlab/) |

版本范围见 [pyproject.toml](pyproject.toml)。基础 OCR 来自 rapidocr-onnxruntime 的依赖包。额外模型不自动联网下载。可选排版软件由使用者自行安装，Windows 桌面版 Word、.NET Framework 和 LibreOffice 均未随此项目提供。

## DirectML 的分发边界

`v1.1.0-beta` 官方安装包使用 [ONNX Runtime 1.22.1 CPU](https://pypi.org/project/onnxruntime/1.22.1/)，不包含 DirectML.dll。自用开发构建保留 `-DirectML` 选项，不能与 `-Installer` 同时使用。初版曾包含 [ONNX Runtime DirectML 1.22.0](https://pypi.org/project/onnxruntime-directml/1.22.0/) 带入的微软 DirectML 1.15.4。

[微软许可](https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4/License)第 1(a) 节允许在规定的 Windows / Xbox 应用和服务等场景随附分发，第 2 节涉及数据收集，第 3 节限制单独提供等用途。这项有条件的再分发许可不能证明它符合 [SignPath Foundation 的系统库例外](https://signpath.org/terms)。项目尚未取得该例外的确认。其他微软运行库仍需单独评估。本版安装程序未签名。

随包的 `ThirdParty/ComponentNotices.txt` 提供 OCR、公式模型及 Rust 声明，`ThirdParty/inventory.txt` 记录构建软件和模型哈希。`ThirdParty/onnxruntime/Privacy.md` 保留上游说明。本版在每个工作进程创建推理会话前调用 [ONNX Runtime 的遥测关闭接口](https://github.com/microsoft/onnxruntime/blob/v1.22.1/onnxruntime/__init__.py)。

## Windows beta 随包许可核对

下表记录 Windows 安装包的组件及审查范围。下载端请一并查看 [Code signing policy](docs/code-signing.md) 和 [Privacy policy](docs/privacy.md)。项目源码许可不会改变下列依赖、二进制文件和模型各自的条款。

| 组件 | 许可依据与处理要求 |
| --- | --- |
| PDF 解析 | pdfplumber 与 pdfminer.six 为 MIT，pypdf 为 BSD-3-Clause，PDF Oxide 提供 MIT 或 Apache-2.0。保留上游声明。 |
| PDF 渲染 | [pypdfium2 5.13.0](https://pypi.org/project/pypdfium2/5.13.0/) 的绑定提供 Apache-2.0 或 BSD-3-Clause。PDFium 的 BSD 许可及所含依赖的许可须与二进制一同提供。首版遗漏了该 wheel 的嵌套许可目录。修正版根据 DLL 和 wheel 的 RECORD 校验，并将所用版本的 19 份原文放在 `ThirdParty/pypdfium2/`。 |
| 编辑及图像 | python-docx 为 MIT，lxml 为 BSD-3-Clause，Pillow 为 MIT-CMU，NumPy 为 BSD-3-Clause。另保留各 Python 发行包中关于编解码器、XML 和数学运行库的第三方声明。 |
| 原生依赖 | [OpenCV Python](https://pypi.org/project/opencv-python/4.11.0.86/) 包装层和 OpenCV 核心各有许可。上游 Windows wheel 含 FFmpeg，本修正版安装程序排除了未使用的视频 DLL。[Shapely](https://shapely.readthedocs.io/en/stable/) 为 BSD-3-Clause，另带 GEOS。Shapely 2.2.0 使用 GEOS 3.14.1 动态库，适用 LGPL-2.1。安装目录 `ThirdParty/shapely/` 包含许可和[对应的上游源码](https://download.osgeo.org/geos/geos-3.14.1.tar.bz2)。可按 LGPL 条件替换兼容库并调试相关修改。参见 [Windows 构建脚本](https://github.com/shapely/shapely/blob/2.2.0/ci/install_geos.cmd)。 |
| 推理 | [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/v1.22.1/LICENSE) 使用 MIT。初版 GPU 构建曾附带的 [DirectML 1.15.4](https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4/License) 有微软单独的再分发条款。Windows 运行库另见[微软说明](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)。不得以 ONNX Runtime 的 MIT 标记概括所有 DLL。 |
| OCR 权重 | [RapidOCR](https://github.com/RapidAI/RapidOCR#license) 和 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 的模型来源及转换声明指向 Apache-2.0。基础 OCR 来自 [rapidocr-onnxruntime 1.4.4](https://pypi.org/project/rapidocr-onnxruntime/1.4.4/)，附加模型版本见下表。应保留模型来源、转换说明和适用的 NOTICE。 |
| 版面与公式 | PP-DocLayoutV4 模型卡标注 Apache-2.0。Pix2Text MFR 1.5 的[上游](https://huggingface.co/breezedeus/pix2text-mfr-1.5)和社区导出模型卡标注 MIT。RapidLaTeXOCR 和其来源 LaTeX-OCR 均提供 MIT 文本。对应权重和词表随上游发行包提供，独立授权边界仍需向上游确认，不能仅凭代码许可推断。 |
| 构建及运行库 | [CPython](https://docs.python.org/3/license.html)、[Rust](https://www.rust-lang.org/policies/licenses)、[NSIS](https://nsis.sourceforge.io/License)、[PyInstaller](https://pyinstaller.org/en/stable/license.html) 的分发须遵守各自条款，特别注意 PyInstaller 引导程序例外的适用条件。 |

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
