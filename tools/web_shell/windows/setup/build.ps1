# Check the publisher of the selected public release before compiling Setup.
# The resulting GUI must be separately authenticated before publication.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$directory = $PSScriptRoot
$compiler = [IO.Path]::Combine([Environment]::GetFolderPath('Windows'), 'Microsoft.NET\Framework64\v4.0.30319\csc.exe')
$signature = Get-AuthenticodeSignature -LiteralPath (Join-Path $directory 'install.ps1')
if ($signature.Status -ne 'Valid' -or -not $signature.TimeStamperCertificate) {throw 'Expected a signed, timestamped installer.'}
$hash = [Security.Cryptography.SHA256]::Create()
try {
    $fingerprint = [BitConverter]::ToString($hash.ComputeHash($signature.SignerCertificate.RawData)).Replace('-','').ToLowerInvariant()
} finally {$hash.Dispose()}
if ($fingerprint -cne 'c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af') {throw 'Unexpected installer publisher.'}
Push-Location -LiteralPath $directory
try {
    if (Test-Path -LiteralPath BranespaceSetup.exe) {throw 'The Setup output already exists.'}
    & $compiler /nologo /target:winexe /platform:x64 /optimize+ /warnaserror+ /out:BranespaceSetup.exe /win32manifest:BranespaceInstaller.manifest /win32icon:Branespace.ico /resource:owners.txt,owners /reference:System.Windows.Forms.dll /reference:System.Drawing.dll Program.cs Recovery.cs protected.cs staging.cs
    if ($LASTEXITCODE -ne 0) {throw 'Windows Setup compilation failed.'}
} finally {Pop-Location}
