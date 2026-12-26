param([switch]$GuiOnly,[switch]$Setup,[switch]$Languages,[switch]$Installer,[switch]$DirectML,[string]$SignThumbprint,[string]$TimestampUrl)
$ErrorActionPreference = 'Stop'
if ($Installer -and $DirectML) {throw 'This installer uses the CPU runtime. Use -DirectML only for local development without -Installer.'}
if ($Installer) { $Languages = $true }
if ([bool]$SignThumbprint -ne [bool]$TimestampUrl) {throw 'Specify both SignThumbprint and TimestampUrl.'}
if ($GuiOnly -and ($SignThumbprint -or $DirectML)) {throw 'Use a full build.'}
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$fx = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$target = 'results\windows-x64'
# Keep the existing development client in place when upgrading older checkouts.
if (Test-Path -LiteralPath 'results\phase18\windows-x64' -PathType Container) {
    $target = 'results\phase18\windows-x64'
}
if ([Threading.Thread]::CurrentThread.ApartmentState -ne 'STA') {
    throw 'Use powershell.exe -NoProfile -STA -File .\desktop\build.ps1'
}
if (-not (Test-Path -LiteralPath "$fx\csc.exe")) {throw 'Missing .NET Framework 4.x compiler'}
New-Item -ItemType Directory -Force -Path $target | Out-Null
New-Item -ItemType Directory -Force -Path .lab | Out-Null
$target = (Resolve-Path -LiteralPath $target).Path
$appName = ([char]0x5973).ToString()+[char]0x5A32
$appExe = Join-Path $target ($appName+'.exe')
$worker = Join-Path $target 'PaperWordEngine'
foreach ($process in Get-Process -Name $appName,PaperWord,PaperWordEngine -ErrorAction SilentlyContinue) {
    if ($process.Path -in @($appExe,"$target\PaperWord.exe","$worker\PaperWordEngine.exe")) {
        throw 'Close Nuwa before updating the client.'
    }
}

if ($GuiOnly -and ($Setup -or $Languages)) {throw 'Use a full build to change dependencies or models.'}
$python=Join-Path (Get-Location).Path '.venv\Scripts\python.exe'
if ($Setup) {
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
        if (Get-Command py.exe -ErrorAction SilentlyContinue) {
            & py.exe -3.12 -m venv .venv
        } else {
            & python.exe -m venv .venv
        }
        if ($LASTEXITCODE -ne 0) {throw 'Install Python 3.12 x64 first.'}
    }
    & $python -c 'import sys; sys.exit(0 if sys.version_info[:2]==(3,12) and sys.maxsize>2**32 else 1)'
    if ($LASTEXITCODE -ne 0) {throw 'Expected a Python 3.12 x64 .venv.'}
    if (Test-Path -LiteralPath '.venv\Scripts\pip.exe') {
        & $python -m pip install -e '.[test,word]' 'pyinstaller==6.22.3' 'shapely==2.2.0' 'onnxruntime==1.22.1' 'pypdfium2==5.13.0'
        if ($LASTEXITCODE -ne 0) {throw 'Dependency setup failed.'}
        & $python -m pip check
    } elseif (Get-Command uv.exe -ErrorAction SilentlyContinue) {
        & uv.exe pip install --python $python -r pyproject.toml --extra word --extra test 'pyinstaller==6.22.3' 'shapely==2.2.0' 'onnxruntime==1.22.1' 'pypdfium2==5.13.0'
        if ($LASTEXITCODE -ne 0) {throw 'Dependency setup failed.'}
        & uv.exe pip check --python $python
    } else {throw 'Install pip in the project .venv before continuing.'}
    if ($LASTEXITCODE -ne 0) {throw 'Dependency check failed.'}
}
if (!$GuiOnly -and !(Test-Path -LiteralPath $python -PathType Leaf)) {throw 'Run build.ps1 -Setup first.'}
if ($Languages) {
    & $python -B -X utf8 -m paperword.languages --install ja ru ko
    if ($LASTEXITCODE -ne 0) {throw 'Cannot prepare verified OCR models. Retry with -Languages.'}
}
& (Join-Path $PSScriptRoot 'rust.ps1') -OutputDirectory $target -Check:$Setup

# The Explorer, taskbar and window icons use the same artwork as the app.
Add-Type -AssemblyName PresentationFramework,PresentationCore,WindowsBase
$xaml = [IO.File]::OpenRead((Join-Path $PSScriptRoot 'Main.xaml'))
try { $window = [Windows.Markup.XamlReader]::Load($xaml) } finally { $xaml.Dispose() }
$brand = $window.FindName('Brand')
$brand.Measure([Windows.Size]::new(36,36))
$brand.Arrange([Windows.Rect]::new(0,0,36,36))
$brand.UpdateLayout()
$icon = Join-Path (Get-Location).Path '.lab\PaperWord.ico'
$writer = [IO.BinaryWriter]::new([IO.File]::Create($icon))
try {
    $sizes = 16,20,24,32,40,48,64,128,256
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$sizes.Count)
    $offset = 6 + 16*$sizes.Count
    foreach ($size in $sizes) {
        $dpi = 96*$size/36
        $bitmap = [Windows.Media.Imaging.RenderTargetBitmap]::new($size,$size,$dpi,$dpi,[Windows.Media.PixelFormats]::Pbgra32)
        $bitmap.Render($brand)
        $png = [Windows.Media.Imaging.PngBitmapEncoder]::new()
        $png.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($bitmap))
        $stream = [IO.MemoryStream]::new()
        try { $png.Save($stream); $pixels = $stream.ToArray() } finally { $stream.Dispose() }
        $writer.Write([byte]($size % 256))
        $writer.Write([byte]($size % 256))
        $writer.Write([uint16]0)
        $writer.Write([uint16]1)
        $writer.Write([uint16]32)
        $writer.Write([int]$pixels.Length)
        $writer.Write([int]$offset)
        $next = $writer.BaseStream.Position
        $writer.BaseStream.Position = $offset
        $writer.Write([byte[]]$pixels)
        $offset += $pixels.Length
        $writer.BaseStream.Position = $next
    }
} finally { $writer.Dispose(); $window.Close() }

if (-not $GuiOnly) {
    # The worker directory is owned by PyInstaller. Never replace a directory
    # of user documents or a junction with the same name.
    if (Test-Path -LiteralPath $worker) {
        $dir = Get-Item -LiteralPath $worker -Force
        if (($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            -not (Test-Path -LiteralPath "$worker\PaperWordEngine.exe" -PathType Leaf) -or
            (Get-ChildItem -LiteralPath $worker -Force | Where-Object Name -NotIn '_internal','PaperWordEngine.exe')) {
            throw "Unexpected contents in $worker"
        }
        $unexpected = Get-ChildItem -LiteralPath $worker -Recurse -Force | Where-Object {
            ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            (($_.Extension -in '.pdf','.docx','.paperword','.doc','.xlsx') -and
             $_.FullName -ne "$worker\_internal\docx\templates\default.docx")
        }
        if ($unexpected) {throw "Unexpected files in $worker"}
    }
    $previousPath=$env:PYTHONPATH
    if ($DirectML) {
        $dml=Join-Path (Get-Location).Path '.lab\dml'
        if (!(Test-Path -LiteralPath "$dml\onnxruntime\capi\DirectML.dll")) {
            if (Test-Path -LiteralPath '.venv\Scripts\pip.exe') {
                & $python -m pip install --no-deps --target $dml 'onnxruntime-directml==1.22.0'
            } else {
                & uv.exe pip install --python $python --no-deps --target $dml 'onnxruntime-directml==1.22.0'
            }
            if ($LASTEXITCODE -ne 0) {throw 'DirectML setup failed.'}
        }
        $env:PYTHONPATH=$dml
    }
    try {
        if ($DirectML) {
            & $python -c "import onnxruntime as o;assert 'DmlExecutionProvider' in o.get_available_providers()"
            if ($LASTEXITCODE -ne 0) {throw 'Missing DirectML runtime.'}
        }
        & .\.venv\Scripts\python.exe -B -X utf8 -m PyInstaller --noconfirm --log-level WARN --onedir --console --name PaperWordEngine --distpath $target --workpath .lab/pw18build --specpath .lab --paths . --collect-data rapidocr_onnxruntime --collect-data pypdfium2 --collect-binaries pypdfium2_raw --collect-binaries onnxruntime --add-data "../paperword/uno_pipe.py:paperword" --hidden-import desktop.studio --hidden-import desktop.photos --hidden-import win32timezone --hidden-import win32com.client --hidden-import pythoncom --exclude-module matplotlib --exclude-module IPython --exclude-module tkinter --exclude-module pytest --exclude-module reportlab desktop/worker.py
        if ($LASTEXITCODE -ne 0) {throw 'Worker build failed'}
        if ($DirectML -and !(Test-Path -LiteralPath "$worker\_internal\onnxruntime\capi\DirectML.dll")) {
            throw 'DirectML was not collected.'
        }
    } finally { $env:PYTHONPATH=$previousPath }
    # Reuse installed model weights on this volume, without duplicating them.
    foreach ($file in 'PP-OCRv6_rec_tiny.onnx','en_PP-OCRv5_rec_mobile.onnx',
            'ch_PP-OCRv5_rec_mobile.onnx','eslav_PP-OCRv5_rec_mobile.onnx','korean_PP-OCRv5_rec_mobile.onnx',
            'PP-DocLayoutV4_onnx\inference.onnx','pix2text-mfr-1.5-onnx-cache\encoder_model.onnx',
            'pix2text-mfr-1.5-onnx-cache\decoder_model_merged.onnx','pix2text-mfr-1.5-onnx-cache\tokenizer.json') {
        $asset = Join-Path '.lab\models' $file
        $dest = Join-Path "$worker\_internal\models" $file
        if ((Test-Path -LiteralPath $asset -PathType Leaf) -and -not (Test-Path -LiteralPath $dest)) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
            New-Item -ItemType HardLink -Path $dest -Target (Resolve-Path -LiteralPath $asset).Path | Out-Null
        }
    }
}
if (-not (Test-Path -LiteralPath "$worker\PaperWordEngine.exe")) {throw 'Run the full build first.'}
$edition=if ($DirectML -or ($GuiOnly -and (Test-Path -LiteralPath "$worker\_internal\onnxruntime\capi\DirectML.dll"))) { '/define:NUWA_DIRECTML' } else { '/define:NUWA_CPU' }
& "$fx/csc.exe" /nologo $edition /target:winexe /platform:x64 /optimize+ /codepage:65001 /win32icon:"$icon" /out:"$appExe" '/resource:desktop\Main.xaml,Main.xaml' /r:"$fx\WPF\PresentationFramework.dll" /r:"$fx\WPF\PresentationCore.dll" /r:"$fx\WPF\WindowsBase.dll" /r:System.Web.Extensions.dll /r:System.Windows.Forms.dll /r:System.Xaml.dll /r:System.Security.dll .\desktop\Project.cs .\desktop\Workspace.cs .\desktop\Locale.cs '/resource:desktop\strings.tsv,strings.tsv' '/resource:desktop\Review.xaml,Review.xaml' .\desktop\Review.cs .\desktop\Main.cs
if ($LASTEXITCODE -ne 0) {throw 'UI build failed'}
$guide = Join-Path $PSScriptRoot '使用说明.txt'
[IO.File]::WriteAllText((Join-Path $target (Split-Path -Leaf $guide)),[IO.File]::ReadAllText($guide),[Text.Encoding]::UTF8)
foreach ($part in $appExe,"$target\PaperWordUI.dll","$worker\PaperWordEngine.exe","$worker\_internal") {
    if (!(Test-Path -LiteralPath $part)) {throw "Missing runtime component: $part"}
}
if (!$GuiOnly) {
    $help=& "$worker\PaperWordEngine.exe" --help
    if ($LASTEXITCODE -ne 0 -or !($help -match 'ocr-language')) {throw 'Built engine self-check failed.'}
}
if ($SignThumbprint) {
    & (Join-Path $PSScriptRoot 'sign.ps1') -Thumbprint $SignThumbprint -TimestampUrl $TimestampUrl -Files @($appExe,"$target\PaperWordUI.dll","$worker\PaperWordEngine.exe")
}
Write-Output 'Keep the entire output folder together. Start the desktop EXE shown below.'
Write-Output $appExe

if ($Installer) {
    & $python -B -X utf8 -m desktop.make_setup
    if ($LASTEXITCODE -ne 0) {throw 'Installer build failed.'}
    if ($SignThumbprint) {
        $setup=Join-Path (Get-Location).Path 'results\release\Nuwa-Setup-x64.exe'
        & (Join-Path $PSScriptRoot 'sign.ps1') -Thumbprint $SignThumbprint -TimestampUrl $TimestampUrl -Files @($setup)
        Write-Output ('Signed release SHA256 '+(Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash)
    }
}
