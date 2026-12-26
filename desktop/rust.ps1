# Compile only the dependency-free Rust UI controller. Do not install a toolchain.
param([Parameter(Mandatory=$true)][string]$OutputDirectory,[switch]$Check)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$compiler=Join-Path $root '.lab\rust\bin\rustc.exe'
if (!(Test-Path -LiteralPath $compiler -PathType Leaf)) {
    $compiler=(Get-Command rustc.exe -ErrorAction Stop).Source
}
if (!((& $compiler -vV) -match '^host: x86_64-pc-windows-(msvc|gnu)$')) {
    throw 'PaperWord requires a Windows x64 Rust toolchain.'
}
$source=Join-Path $PSScriptRoot 'workspace.rs'
$work=Join-Path $root '.lab\ui'
New-Item -ItemType Directory -Path $work -Force | Out-Null
if ($Check) {
    $tests=Join-Path $work 'workspace-tests.exe'
    & $compiler --edition=2021 --test $source -o $tests
    if ($LASTEXITCODE -ne 0) {throw 'Rust test build failed'}
    & $tests
    if ($LASTEXITCODE -ne 0) {throw 'Rust tests failed'}
}
$lib=Join-Path $work 'PaperWordUI.dll'
& $compiler --edition=2021 --crate-type cdylib -C opt-level=s -C panic=abort -C strip=symbols $source -o $lib
if ($LASTEXITCODE -ne 0) {throw 'Rust desktop controller build failed'}
if ([IO.Path]::GetFullPath($work) -ne [IO.Path]::GetFullPath($OutputDirectory)) {
    Copy-Item -LiteralPath $lib -Destination $OutputDirectory -Force
}
