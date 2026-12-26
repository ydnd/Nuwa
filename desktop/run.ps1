# Run the current WPF sources in a dedicated Windows PowerShell 5.1 process.
param([switch]$Check)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -ne 'Desktop' -or [Threading.Thread]::CurrentThread.ApartmentState -ne 'STA') {
    throw 'Use powershell.exe -NoProfile -STA -File .\desktop\run.ps1'
}
$root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $root '.venv\Scripts\python.exe') -PathType Leaf)) {
    throw 'Set up the project .venv and install dependencies first. See README.md.'
}
& (Join-Path $PSScriptRoot 'rust.ps1') -OutputDirectory (Join-Path $root '.lab\ui') -Check:$Check
$fx = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
$provider = New-Object Microsoft.CSharp.CSharpCodeProvider
try {
    $options = New-Object System.CodeDom.Compiler.CompilerParameters
    $options.GenerateInMemory = $true
    $options.CompilerOptions = '/define:SOURCE /codepage:65001 /optimize+'
    foreach ($name in 'System','System.Core','System.Web.Extensions','System.Windows.Forms','System.Xaml','System.Security','System.Xml') {
        [void]$options.ReferencedAssemblies.Add("$name.dll")
    }
    foreach ($name in 'PresentationFramework','PresentationCore','WindowsBase') {
        [void]$options.ReferencedAssemblies.Add((Join-Path $fx "WPF\$name.dll"))
    }
    foreach ($name in 'Main','Review') {
        [void]$options.EmbeddedResources.Add((Join-Path $PSScriptRoot "$name.xaml"))
    }
    [void]$options.EmbeddedResources.Add((Join-Path $PSScriptRoot 'strings.tsv'))
    [string[]]$files = foreach ($name in 'Main','Project','Workspace','Locale','Review') {
        Join-Path $PSScriptRoot "$name.cs"
    }
    $build = $provider.CompileAssemblyFromFile($options,$files)
    if ($build.Errors.HasErrors) { throw ($build.Errors -join [Environment]::NewLine) }
    $desktop = $build.CompiledAssembly.GetType('PaperWord.Desktop')
    $desktop::RunSource([string]$root, $Check.IsPresent)
    if ($Check) { Write-Output 'PaperWord Rust, WPF and Python worker OK' }
} finally {
    $provider.Dispose()
}
