# Windows Server, public release inputs, empty disposable host.
$ErrorActionPreference = 'Stop'
$app = Join-Path $env:ProgramFiles 'Branespace'
$inventory = Join-Path $env:ProgramFiles '.Branespace.branespace-consumers'
$lock = Join-Path $inventory 'registry.lock'
$pending = Join-Path $env:ProgramFiles '.Branespace.branespace-update-pending'
$publisher = 'C64F3415A57F2D893B92976F8313C69C5D481D44F11EFB7DC0C5891106C225AF'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or
    (Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $inventory) -or
    (Test-Path -LiteralPath $pending)) {throw 'Expected an empty hosted Windows installation.'}
function Receive-Release([string]$name, [string]$url, [string]$digest) {
    $file = Join-Path $env:ProgramFiles ("Branespace-RD-" + $name + ".ps1")
    if (Test-Path -LiteralPath $file) {throw 'The test file already exists.'}
    Invoke-WebRequest -UseBasicParsing -MaximumRedirection 0 -Uri $url -OutFile $file
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ine $digest) {throw 'Release digest mismatch.'}
    $signature = Get-AuthenticodeSignature -LiteralPath $file
    if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
        !$signature.TimeStamperCertificate) {throw 'Release signature did not verify.'}
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $identity = [BitConverter]::ToString($sha.ComputeHash($signature.SignerCertificate.RawData)).Replace('-','') }
    finally { $sha.Dispose() }
    if ($identity -cne $publisher) {throw 'Unexpected signer.'}
    return $file
}
$ga = Receive-Release 'GA' 'https://branespace.ai/downloads/windows/production/0.1.0/x86_64/1/install.ps1' 'd108228861adada55f74c13c1f58c712202eebd04b6f5ace3ff3e78ab17327a6'
$h1 = Receive-Release 'H1' 'https://branespace.ai/install.ps1' '72db1bef53a539f5ecfead22908cdbae9bfe256acf357b7aad8bdbeeb3af43de'
try {
    $first = & $ga -Action Install
    if (!$first.completed -or $first.operation -ne 'install') {throw 'First install was not confirmed.'}
    Write-Host ('GA install confirmed. Inventory=' + (Test-Path -LiteralPath $inventory) + ', lock=' + (Test-Path -LiteralPath $lock) + ', pending=' + (Test-Path -LiteralPath $pending))
    $second = & $h1 -Action Install
    if (!$second.completed -or $second.operation -ne 'update') {throw 'Native update was not confirmed.'}
    $wheel = Join-Path $app 'release\core.whl'
    $expectedWheel = 'bcd4d375a2eb971743487607b37b2ba9bce1947e8ec3eaf8781ad182f44d7f0f'
    if ((Get-FileHash -LiteralPath $wheel).Hash -ine $expectedWheel) {throw 'The installed Hotfix 1 Core differs.'}
    Write-Host 'Published GA to Hotfix 1 update passed on the empty Windows Server workspace inventory.'
    $held = [IO.File]::Open($lock, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $held.Lock(0, 1)
        $message = ''
        try { $null = & $h1 -Action Install } catch { $message = $_.Exception.Message }
        if ($message -notmatch 'Native installer exit 75:' -or $message -notmatch 'phase=inventory') {
            throw ('Expected inventory refusal under a held lock. Actual: ' + $message)
        }
    } finally { $held.Dispose() }
    if ((Test-Path -LiteralPath $pending) -or (Get-FileHash -LiteralPath $wheel).Hash -ine $expectedWheel) {
        throw 'Inventory refusal changed the installed Core or left a pending update.'
    }
    Write-Host 'Original inventory refusal reproduced under a known lock; installed Core and absent pending marker confirmed.'
} finally {
    Write-Host ('Final public state: app=' + (Test-Path -LiteralPath $app) + ', inventory=' + (Test-Path -LiteralPath $inventory) + ', lock=' + (Test-Path -LiteralPath $lock) + ', pending=' + (Test-Path -LiteralPath $pending))
}
