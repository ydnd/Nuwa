# 从源码运行女娲 · Run from source

[产品首页](../README.md) · [使用教程](guide.md) · [模型清单](../THIRD_PARTY.md)

下列步骤适用于 Windows x64，命令在仓库根目录的 PowerShell 中运行。若已有编译好的客户端，直接双击 `女娲.exe`，无需安装开发工具。

These instructions target Windows x64. Run commands from the repository root in PowerShell. End users with a compiled desktop build can open `女娲.exe` directly. The source tree contains no compiled client or private test files.

## 生成单文件安装程序

普通用户只需[下载并安装](guide.md#下载安装)。下面是维护者在 Windows x64 上使用的命令。先按第 1 节准备 Python 3.12 x64、.NET Framework 4.8、Rust 和链接器，退出女娲，在仓库根目录运行。

```powershell
powershell.exe -NoProfile -STA -File .\desktop\build.ps1 -Setup -Installer
```

成功后，`results\release\Nuwa-Setup-x64.exe` 是唯一需要放到 GitHub Releases 的安装文件。脚本末尾会打印字节数和 SHA-256。客户端目录仍用于本地开发。只运行 `-Setup -Languages` 会生成开发目录。

- `-Installer` 自动启用 `-Languages`。默认包含中英日俄韩 OCR。可选的版面、公式等模型需要在构建前按[模型清单](../THIRD_PARTY.md)准备，缺少时相应增强功能不可用。
- 首次构建需联网。封装工具从 [NSIS 官方文件目录](https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/) 下载 `nsis-3.13.zip` 并核对 SHA-256。手动准备时将该文件放在 `.lab\nsis-3.13.zip`。无需将编译器安装到系统中。
- 同一工作区已经构建好桌面版且仅修改安装脚本时，可运行 `.\.venv\Scripts\python.exe -B -X utf8 -m desktop.make_setup`。它读取 PyInstaller 文件清单和已验证的模型，包含许可文本，按同一清单生成卸载步骤。修改程序或依赖后请执行完整构建。
- 发布前在没有开发环境的测试账户检查安装、转换、升级和卸载。检查组件许可、模型分发条件及代码签名。若签名改变了 EXE，使用 `Get-FileHash -Algorithm SHA256 .\results\release\Nuwa-Setup-x64.exe` 重新计算发布校验值。
- 发布修正版时，在 GitHub **Releases** 使用标签 `v1.0.1-beta`，标题「女娲 v1.0.1 beta」，勾选 **Set as a pre-release**。对应的 Python 包版本为 `1.0.1b1`，Windows 文件版本为 `1.0.1.1`。在附件区上传上述 EXE，说明支持系统、模型范围、签名情况和最终 SHA-256。源代码由 GitHub 另行提供。发布后从 **Assets** 下载并核对文件，勿把安装程序、缓存或模型提交到 Git。

The command above produces one offline Windows x64 installer at `results\release\Nuwa-Setup-x64.exe`. It includes the three additional OCR models. Upload the EXE to the `v1.0.1-beta` GitHub pre-release and list the final SHA-256 in the release notes. The development folder below is not required by end users.

安装程序会核对实际 PDFium DLL 与 wheel，并将嵌套许可按原目录随附。准备阶段还会下载经 SHA-256 固定的 GEOS 3.14.1 对应源码，与 Shapely 2.2.0 的动态库一同分发。升级相关依赖时须同步核查版本、原文和源码。旧 GPU 版请先卸载再安装。

## 修正版自动发布

仓库所有者推送到 `main` 且提交说明以 `Release v1.0.1-beta` 开头时，Nuwa checks 在常规检查通过后构建本版。普通分支提交及拉取请求不会发布。标签和 Release 由发布任务创建，已存在的发布不会被覆盖。

- 构建阶段只读仓库。先核验五语 OCR、快速识别、版面与公式模型、GEOS 对应源码和 NSIS 的 SHA-256，再构建 CPU 安装包。安装完成后逐个对照上游 PDFium 许可及摘要，并检查政策文档、运行库和 GEOS 文件。
- 在 GitHub 托管的独立 Windows 环境静默安装，使用安装后的本地引擎转换合成报价单，核对输出文件数量、表格尺寸和三个报价行的数值。
- 只有最后的发布任务有写入权限。它复核安装包 SHA-256 及目标提交，再发布一个 EXE 和说明。正式发布前可在独立构建目录运行 `python -m desktop.release_assets` 准备同一组资源。

## 发布前隐私检查

- 核对 Git 作者、提交者、提交说明及标签信息。需要隐藏邮箱时，请使用 [GitHub 提供的隐私邮箱](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address)。网页上的提交身份需单独核对。
- 检查实际提交列表及历史记录。原件、成稿、回印、复核清单、缓存、凭据和开发日志应留在本机。新增截图请使用合成数据，检查可见内容、文件名和图片元数据后再放行。
- 检查最终安装程序的文件清单、程序版本信息和签名中显示的发布者。发布附件只选经过检查的安装程序，避免上传开发目录或本机快捷方式。

## 发布前签名核对

请先看[签名政策](code-signing.md)和[隐私说明](privacy.md)。现有 CI 自动发布未签名 beta，不能把它直接当作基金会签名流程使用。准备签名版本时先完成以下检查。

1. 对照安装清单核验每个组件和模型的来源、许可、随附声明以及适用的源码提供方式。单独审核 DirectML、随附的 Windows 运行库和第三方引导程序。不能确认符合条件的文件应先排除或取得明确答复。
2. 统一安装程序、桌面程序、界面库和引擎的产品名、产品版本和文件版本。逐个核对实际 PE 资源。明确元数据限制和签名白名单，避免通配签名第三方二进制文件。
3. 在获批后接入可验证的托管构建。签名请求必须关联审核通过的提交和本次构建产物，逐次人工批准。先签自己的内部组件，核验后打包，再对最终安装程序发起独立的签名请求。
4. 在干净账户测试签名安装程序的安装、启动、转换、修复和卸载，确认签名和时间戳，再计算最终文件 SHA-256。更新下载页上的签名状态及政策链接。保留实际验证记录。

## Windows 数字签名

普通用户无需配置证书。维护者可以选择以下任一路径。

- **使用自己的发布者身份**。向支持你所在地区和主体类型的证书机构申请公信 Windows 代码签名证书。安装 Windows SDK 的 Signing Tools 和签发方提供的密钥驱动，确认当前用户的个人证书库（`Cert:\CurrentUser\My`）中有有效的代码签名证书，且本机 [SignTool](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool) 可以使用其私钥提供程序。硬件令牌可能要求本人确认。独立云签名接口需按服务商流程接入。
- **申请开源签名服务**。先核对模型、运行库和其他组件许可。项目已按待签形式发布、持续维护且满足 [SignPath Foundation 条件](https://signpath.org/terms) 后可以申请。获批后按该服务要求配置可验证的构建、审批和签名流程，发布者显示为 SignPath Foundation。下面的本机参数仅适用于第一条路径。

在 `certmgr.msc` 中打开「个人 → 证书」，从目标证书的详细信息复制 40 位十六进制指纹，去掉空格。向签发方获取 RFC 3161 时间戳网址。不要把私钥、令牌 PIN 或密码放进仓库、参数或日志。退出女娲后，在正式发布时运行以下命令并按提示填写公开参数。

```powershell
$thumb = (Read-Host 'Certificate thumbprint') -replace '\s',''
$tsa = Read-Host 'RFC 3161 timestamp URL'
powershell.exe -NoProfile -STA -File .\desktop\build.ps1 -Setup -Installer -SignThumbprint $thumb -TimestampUrl $tsa
if ($LASTEXITCODE -ne 0) { throw 'Build or signing failed. Do not publish.' }
Get-AuthenticodeSignature -LiteralPath .\results\release\Nuwa-Setup-x64.exe |
    Format-List Status, SignerCertificate, TimeStamperCertificate
```

脚本先签启动器、界面 DLL 和转换引擎，再封装和签安装程序。文件和时间戳均用 SHA-256，指纹仅用于选证书。每一步会验证签名、证书指纹和时间戳。只有命令成功、状态为 `Valid` 且发布者正确时才使用最后打印的 `Signed release SHA256` 更新发布说明。若失败，勿上传输出目录里残留的 EXE。两个签名参数均省略时生成未签名构建。通过签名验证后，[SmartScreen 仍可能对新文件提示](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation)。

## 快速构建 Windows 桌面版

安装下节所列前置工具后，可在仓库根目录直接运行以下命令。脚本在项目的 `.venv` 中安装依赖，下载并校验语言模型，测试 Rust 队列，并检查生成的引擎能否启动。

```powershell
powershell.exe -NoProfile -STA -File .\desktop\build.ps1 -Setup -Languages
```

仅在开发机试用 GPU 文字检测时，可在不带 `-Installer` 的完整构建命令中追加 `-DirectML`。官方安装包仅采用 CPU 运行库。它将 ONNX Runtime DirectML 准备到独立目录，运行时仍默认使用 CPU。仅在客户端启用 GPU 并且 DirectML 可用时才尝试加速检测，文字识别仍走 CPU。开发时运行 Python 源码需在运行环境中提供支持 DirectML 的 ONNX Runtime。

After installing the prerequisites below, run the command above from the checkout root. Keep the entire output folder intact. Double-click `女娲.exe` to start. The launcher needs `PaperWordUI.dll` and the full `PaperWordEngine` directory. A desktop shortcut can point to the launcher. Omit `-Languages` to skip downloading additional weights. Rebuild without switches after setup. Optional visual layout and formula weights are listed in [THIRD_PARTY.md](../THIRD_PARTY.md).

若只想手动准备环境，可按后面的步骤执行。若提示找不到 rustc 或 link.exe，请先检查 Rust 工具链和 C++ 生成工具。若模型下载中断，恢复网络后加 `-Languages` 重试，已通过校验的模型将被复用。

## 1. 安装依赖 · Setup

使用 Python 3.12 和 Windows PowerShell 5.1。桌面界面还需要 .NET Framework 4.8 以及带链接器的 Windows x64 Rust 工具链。检查 `rustc -vV` 的 host 为 `x86_64-pc-windows-msvc` 或 `x86_64-pc-windows-gnu`。MSVC 工具链还需要本机 C++ 链接器和 Windows SDK。只使用 Python 转换时不需要 Rust。

Use Python 3.12. For the desktop UI, install .NET Framework 4.8 and a Windows x64 Rust toolchain with a working linker. For the MSVC target, include C++ build tools and the Windows SDK. The Python converter alone does not use Rust. The first installation needs access to package dependencies or a populated local cache.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test,word]"
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m paperword --doctor
```

仅安装转换核心可以将依赖改为 `-e .`。可选扩展 `word` 提供本机自动化接口，使用 Word 精校仍需本机安装并激活桌面版 Word。自检不打开用户文件，也不会替你安装可选模型。

For core conversion only, use `-e .`. The `word` extra installs the automation binding. Actual Word layout checks require a working local desktop installation. The diagnostic command tests the environment without opening personal documents.

## 2. 启动桌面版 · Desktop

```powershell
rustc -vV
powershell.exe -NoProfile -STA -File .\desktop\run.ps1 -Check
powershell.exe -NoProfile -STA -File .\desktop\run.ps1
```

最后一条命令启动图形界面。开发时修改源代码后可以直接重启。要在自己的机器上编译可双击启动的客户端，先关闭已运行的女娲，再执行下列命令。

The last command launches the desktop interface from source. To build a local Windows app, close running instances and use the commands below. This updates the build output in place. Keep personal files outside that directory.

```powershell
.\.venv\Scripts\python.exe -m pip install "pyinstaller==6.22.3"
powershell.exe -NoProfile -STA -File .\desktop\build.ps1
```

全新工作区默认输出到 `results\windows-x64\`。以脚本最后显示的路径为准。将 `女娲.exe`、`PaperWordUI.dll`、`PaperWordEngine\` 保留在同一目录。可选的 `FormulaModels\` 与它们同级。

A new checkout builds to `results\windows-x64\`. Follow the path printed by the script. Keep the EXE, `PaperWordUI.dll`, and `PaperWordEngine\` together. Only the app label changed. The Python module, engine protocol and local revision directory retain their original names for compatibility.

## 3. 生成练习文件 · Try a synthetic example

```powershell
.\.venv\Scripts\python.exe -m examples.sample
.\.venv\Scripts\python.exe -m paperword sample.pdf
```

打开 `sample.docx`。检查从截图提取的 4 行 4 列表格、原生的 2 行 2 列表格，以及服务器那一行的数量 3、单价 8000、合计 24000。重试时请换用新文件名，示例和命令行默认拒绝覆盖。

Open `sample.docx`. Expect an editable 4 × 4 table from an image, a native 2 × 2 table and a row containing 3, 8000 and 24000. The sample generator and CLI refuse to overwrite an existing file by default. Use a fresh output name when repeating an experiment.

## 4. Python 和命令行 · API and CLI

```python
from paperword import Options, convert

report = convert("input.pdf", "output.docx", options=Options(pages="1-3"))
for page in report["pages"]:
    print(page["page"], len(page["review"]))
```

```powershell
.\.venv\Scripts\python.exe -m paperword input.pdf -o selected.docx --pages 1,3-5
.\.venv\Scripts\python.exe -m paperword --help
```

| 参数 | 功能 | Purpose |
| --- | --- | --- |
| `--goal editable` | 自由编辑，默认 `faithful` 高保真 | Prefer flowing paragraphs and flexible rows |
| `--gpu` | 尝试使用 DirectML 文字检测 | Try DirectML text detection |
| `--ocr-language ja` | 选择识别语言。可选 auto（按区域判断）、zh（默认中英）、ja、ru、ko | OCR language. Use auto for scan regions |
| `--ocr auto` | 自动识别扫描区域 | Detect scan regions |
| `--photo` | 校正 PDF 中的拍照页 | Correct photographed pages |
| `--editable-math` | 尝试将独立公式转为可编辑结构 | Attempt editable equations |
| `--efficient` | Word 快速精校 | Quick Word layout pass |
| `--calibrate` | Word 完整精校 | Full Word layout pass |
| `--independent` | LibreOffice 精校 | LibreOffice layout pass |
| `--report review.json` | 按需保留本机报告 | Explicitly save a local report |
| `--proof proof.pdf` | 精校时保留校样 | Keep a rendered proof in a layout mode |

在源码根目录运行 `python -m paperword.languages --install ja ru ko` 安装额外模型。可仅列出需要的语言。完成后再构建桌面版。Python 接口使用 `Options(ocr_language="ru")`，模型可用时推理全程在本地完成。自动模式、三种额外语言与自定义识别器、快速草稿和智能加速互斥，OCR 缓存按模型摘要隔离。缺少已选择的模型时会报错。

三种精校参数只选一个。直接拖入照片是桌面功能。命令行输入为 PDF。输出清单和回印可能包含文件正文。若要启用可选识别模型，按[第三方说明](../THIRD_PARTY.md)准备。缺少增强权重时部分能力会降级。

Choose one layout flag at most. The CLI accepts PDFs. For direct photo input use the desktop app. Reports and proofs may contain private data. See [optional model paths](../THIRD_PARTY.md) for additional capabilities. Missing optional weights can limit recognition.

## 5. 验证 · Checks

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
powershell.exe -NoProfile -STA -File .\desktop\run.ps1 -Check
```

`desktop/workspace.rs` 处理队列状态和参数校验，`desktop/Main.xaml` 与 `Review.xaml` 定义窗口。界面文案按中、英、日、俄、韩五列保存在 `desktop/strings.tsv`，修改时保持占位符一致。转换核心位于 `paperword/`。

The first command runs engine and localization tests. The second checks the Rust controller and the WPF resources. When adding UI strings, update all five columns of `desktop/strings.tsv` and preserve placeholders. Keep fixtures synthetic and credentials, private PDFs, outputs and model weights outside version control.
