# Windows Server, public release inputs, empty disposable host.
param([ValidateSet('Upgrade','MissingInventory','FreshInstall','BoundedInstall','PublishedRepair')][string]$Scenario='Upgrade', [switch]$SlowWorker)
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
$h1 = Receive-Release 'H1' 'https://branespace.ai/install.ps1' '72db1bef53a539f5ecfead22908cdbae9bfe256acf357b7aad8bdbeeb3af43de'
if ($Scenario -in @('BoundedInstall','PublishedRepair')) {
    $ProgressPreference = 'SilentlyContinue'
    $source = Join-Path $env:RUNNER_TEMP 'branespace-verified-hotfix1'
    $null = New-Item -ItemType Directory -Path $source
    $base = 'https://branespace.ai/downloads/windows/production/0.1.0/x86_64/2'
    foreach ($name in @('payload.json','payload.cat','BranespaceInstaller.exe','application.zip')) {
        Invoke-WebRequest -UseBasicParsing -MaximumRedirection 0 -Uri ($base+'/'+$name) -OutFile (Join-Path $source $name)
    }
    $selection = @{
        ExpectedVersion = '0.1.0'
        ExpectedArchitecture = 'x86_64'
        ExpectedCompatibilitySha256 = 'c4c81a95c97982632a328f5b16bc39b593c51d1164b3a7e2cd50a609f1b5e542'
        ExpectedArchiveSha256 = '4bd2bf22b3d0884a99ab6c9cd415769c9f5087e39c1d47477d48c57ceb50bbbc'
        ExpectedArchiveBytes = 95305389
        AllowedSignerSha256 = @($publisher.ToLowerInvariant())
    }
    if ($Scenario -eq 'PublishedRepair') {
        & (Join-Path $PSScriptRoot 'extract_probe.ps1') -Directory $source -Selection $selection -PublishedHotfix -SignedRecoveryScript $h1 -SlowWorker
    } else {
        & (Join-Path $PSScriptRoot 'extract_probe.ps1') -Directory $source -Selection $selection -PublishedHotfix -SlowWorker:$SlowWorker
    }
    return
}
if ($Scenario -eq 'MissingInventory') {
    # A fixture for an existing protected installation with missing registration
    # metadata. Do not remove a real catalog, lock, or pending record to simulate it.
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
    $null = [IO.Directory]::CreateDirectory($app, $acl)
    $sentinel = Join-Path $app 'existing-application-fixture.txt'
    [IO.File]::WriteAllText($sentinel, 'existing application data')
    $before = (Get-FileHash -LiteralPath $sentinel).Hash
    $message = ''
    try { $null = & $h1 -Action Install } catch { $message = $_.Exception.Message }
    if ($message -notmatch 'Native installer exit 75:' -or $message -notmatch 'phase=inventory') {
        throw ('Expected inventory refusal. Observed: ' + $message)
    }
    if ((Get-FileHash -LiteralPath $sentinel).Hash -cne $before -or
        (Test-Path -LiteralPath $inventory) -or (Test-Path -LiteralPath $pending)) {
        throw 'Inventory refusal changed the test application or registration state.'
    }
    Write-Host 'Public Hotfix 1 returned native exit 75, phase=inventory. The original fixture was unchanged and no pending record or registry was created.'
    return
}
if ($Scenario -eq 'FreshInstall') {
    $watch = Start-Job -ArgumentList $app -ScriptBlock {
        param($application)
        $root = '\\?\' + $application
        $timer = [Diagnostics.Stopwatch]::StartNew()
        while ($true) {
            if ([IO.Directory]::Exists($root)) {
                try {
                    $count = [IO.Directory]::GetFiles($root, '*', [IO.SearchOption]::AllDirectories).Length
                    Write-Output ('seconds=' + [int]$timer.Elapsed.TotalSeconds + ' extracted-files=' + $count)
                } catch { Write-Output ('File-count observation unavailable: ' + $_.Exception.GetType().Name) }
            }
            Start-Sleep -Seconds 10
        }
    }
    try {
        $result = & $h1 -Action Install
        if (!$result.completed -or $result.operation -ne 'install') {throw 'Fresh installation was not confirmed.'}
        Write-Host 'Fresh public Hotfix 1 installation completed.'
    } finally {
        Stop-Job $watch
        Receive-Job $watch
        Remove-Job $watch
        Write-Host ('Final public state: app=' + (Test-Path -LiteralPath $app) + ', inventory=' + (Test-Path -LiteralPath $inventory) + ', lock=' + (Test-Path -LiteralPath $lock) + ', pending=' + (Test-Path -LiteralPath $pending))
    }
    return
}
$ga = Receive-Release 'GA' 'https://branespace.ai/downloads/windows/production/0.1.0/x86_64/1/install.ps1' 'd108228861adada55f74c13c1f58c712202eebd04b6f5ace3ff3e78ab17327a6'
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
