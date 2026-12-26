param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-fA-F]{40}$')][string]$Thumbprint,
    [Parameter(Mandatory=$true)][ValidatePattern('^https?://')][string]$TimestampUrl,
    [Parameter(Mandatory=$true)][string[]]$Files
)
$ErrorActionPreference = 'Stop'
$tool = Get-Command signtool.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source
if (!$tool) {
    $sdk = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Windows Kits\10\bin'
    if (Test-Path -LiteralPath $sdk) {
        $tool = Get-ChildItem -LiteralPath $sdk -Filter signtool.exe -File -Recurse |
            Where-Object { $_.Directory.Name -eq 'x64' } |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
}
if (!$tool) {throw 'Install Windows SDK Signing Tools for Desktop Apps first.'}
$cert = Get-Item -LiteralPath ('Cert:\CurrentUser\My\' + $Thumbprint)
if (!$cert.HasPrivateKey -or $cert.NotAfter -le (Get-Date) -or $cert.NotBefore -gt (Get-Date) -or
    '1.3.6.1.5.5.7.3.3' -notin @($cert.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.37' } | ForEach-Object { $_.EnhancedKeyUsages } | ForEach-Object { $_.Value })) {
    throw 'A currently valid code signing certificate with its key provider is required.'
}
foreach ($file in $Files) {
    $path = (Resolve-Path -LiteralPath $file).Path
    & $tool sign /s My /sha1 $Thumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $path
    if ($LASTEXITCODE -ne 0) {throw "Signing or timestamping failed for $path"}
    & $tool verify /pa /all /tw $path
    if ($LASTEXITCODE -ne 0) {throw "Signature verification failed for $path"}
    $signature = Get-AuthenticodeSignature -LiteralPath $path
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $Thumbprint -or
        !$signature.TimeStamperCertificate) {throw "Missing timestamp or mismatched publisher for $path"}
}
