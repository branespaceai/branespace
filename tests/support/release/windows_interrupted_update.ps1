#Requires -Version 5.1
# Exercise the stock native installers and public signed packages in a disposable VM.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows' -or !$env:RUNNER_TEMP) {
    throw 'Run this test on a disposable Windows Actions runner.'
}
# The original build allows two minutes to flush the complete extracted tree.
# Use the runner's local temporary disk for that historical package.
$scratchDrive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($env:RUNNER_TEMP))
if ($scratchDrive.DriveType -ne 'Fixed' -or $scratchDrive.DriveFormat -cne 'NTFS' -or
    $scratchDrive.AvailableFreeSpace -lt 6GB) {throw 'The native test requires a fixed NTFS scratch disk with 6 GB free.'}
$scripts = Join-Path $env:RUNNER_TEMP ('branespace-update-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $scripts
# The runner's shared scratch root allows ordinary writes. Give the fixture its
# own NTFS root so the original installer's directory protection remains intact.
$vhd = Join-Path $scripts 'fixture.vhdx'
$instructions = Join-Path $scripts 'create-volume.txt'
[IO.File]::WriteAllLines($instructions,@(
    ('create vdisk file="' + $vhd + '" maximum=8192 type=expandable'),
    ('select vdisk file="' + $vhd + '"'), 'attach vdisk', 'exit'))
& "$env:SystemRoot\System32\diskpart.exe" /s $instructions | Out-Host
if ($LASTEXITCODE) {throw 'Failed to create a disposable test disk.'}
try {
    $image = Get-DiskImage -ImagePath $vhd -ErrorAction Stop
    $disk = $image | Get-Disk -ErrorAction Stop
    if (!$image.Attached -or $image.ImagePath -ine $vhd -or $disk.IsBoot -or $disk.IsSystem -or
        $disk.PartitionStyle -ne 'RAW' -or $disk.Size -ne 8GB) {throw 'Unexpected test disk identity.'}
    $partition = $disk | Initialize-Disk -PartitionStyle GPT -PassThru | New-Partition -UseMaximumSize -AssignDriveLetter
    $volume = Format-Volume -Partition $partition -FileSystem NTFS -NewFileSystemLabel 'BranespaceTest' -Confirm:$false
    if (!$volume.DriveLetter -or $volume.FileSystemLabel -cne 'BranespaceTest') {throw 'Test volume unavailable.'}
    $mount = [string]$volume.DriveLetter + ':\'
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
    [IO.Directory]::SetAccessControl($mount,$acl)
    $root = Join-Path $mount 'Program Files'
    $null = New-Item -ItemType Directory -Path $root
    [IO.Directory]::SetAccessControl($root,$acl)
    $app = Join-Path $root 'Branespace'
    $base = 'https://branespace.ai/downloads/windows/production/0.1.0/x86_64'
    $signer = 'c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af'
    $originalScripts = @(
        'd108228861adada55f74c13c1f58c712202eebd04b6f5ace3ff3e78ab17327a6',
        '72db1bef53a539f5ecfead22908cdbae9bfe256acf357b7aad8bdbeeb3af43de'
    )
    for ($revision = 1; $revision -le 2; $revision++) {
        $script = Join-Path $scripts ("install-$revision.ps1")
        Invoke-WebRequest -UseBasicParsing -Uri "$base/$revision/install.ps1" -MaximumRedirection 0 -OutFile $script
        $signature = Get-AuthenticodeSignature -LiteralPath $script
        if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or !$signature.TimeStamperCertificate -or
            (Get-FileHash -LiteralPath $script -Algorithm SHA256).Hash -ine $originalScripts[$revision-1]) {throw 'Original public installer failed verification.'}
        $sha = [Security.Cryptography.SHA256]::Create()
        try {$leaf = [BitConverter]::ToString($sha.ComputeHash($signature.SignerCertificate.RawData)).Replace('-','')}
        finally {$sha.Dispose()}
        if ($leaf -ine $signer) {throw 'Unexpected public installer publisher.'}
    }
    $current = Join-Path $scripts 'install-3.ps1'
    # Build 3 predates the installer OS preflight. Replay its pin-only policy on
    # this hosted Server fixture while testing today's genuine recovery code.
    $historicalRenderer = @'
from unittest.mock import patch
from tools.web_shell.windows.delivery import render
with patch.object(render, '_production_preflight', return_value=''):
    raise SystemExit(render.main())
'@
    & python -B -c $historicalRenderer --channel production --base-url "$base/3" --version 0.1.0 --architecture x86_64 `
        --compatibility-sha256 46dba8bf52e3cbe82f2c7dc077adb4952333361df595b01162eabe94aa834641 `
        --archive-sha256 d5372cc1a265d0f8791c5880f1a0ffb17a7a1ee8bc2ee918f1432e1689d30cea --archive-bytes 95387374 `
        --signer-sha256 $signer --output $current
    if ($LASTEXITCODE) {throw 'Bootstrap generation failed.'}
    try {$installed = & (Join-Path $scripts 'install-1.ps1') -ApplicationDirectory $app}
    catch {
        $written = @([IO.Directory]::EnumerateFiles($root,'*','AllDirectories')).Count
        Write-Host ("Historical clean install on {0}: {1} retained files." -f $scratchDrive.Name,$written)
        throw
    }
    if (!$installed.completed -or $installed.operation -cne 'install') {throw 'Original clean installation failed.'}

    # Leave a reader on the wheel while the native updater tries to publish the next tree.
    $wheel = [IO.File]::Open((Join-Path $app 'release\core.whl'),'Open','Read',([IO.FileShare]::ReadWrite -bor [IO.FileShare]::Delete))
    $failure = ''
    try {
        try {$null = & (Join-Path $scripts 'install-2.ps1') -ApplicationDirectory $app}
        catch {$failure = $_.Exception.Message}
    } finally {$wheel.Dispose()}
    $pending = & $current -Action Status -ApplicationDirectory $app
    if ($failure -notlike '*Native installer exit 75:*phase=publication.*' -or $pending.RunningInstallers -ne 0 -or
        $pending.Journal -cne 'retain-old-tree' -or $pending.Revision -ne 2 -or $pending.Owner -cne 'direct' -or
        $pending.Receipt -or $pending.RemovalHelper -or !$failure.Contains($pending.Request)) {throw 'The original interruption was not reproduced.'}

    $marker = Join-Path $root '.Branespace.branespace-update-pending'
    $before = (Get-FileHash -LiteralPath $marker).Hash
    $refusal = ''
    try {$null = & $current -Action Repair -RepairRequestId ([guid]::NewGuid().ToString()) -ApplicationDirectory $app}
    catch {$refusal = $_.Exception.Message}
    if ($refusal -notlike '*different update*' -or (Get-FileHash -LiteralPath $marker).Hash -cne $before) {throw 'A different request changed the original operation.'}

    $unsigned = Join-Path $scripts 'unsigned-package'
    $null = New-Item -ItemType Directory -Path $unsigned
    [IO.File]::WriteAllText((Join-Path $unsigned 'install.ps1'),'# Unsigned file for the installation test.')
    $refusal = ''
    try {$null = & $current -Action Repair -PayloadDirectory $unsigned -ApplicationDirectory $app}
    catch {$refusal = $_.Exception.Message}
    if ($refusal -notlike '*original installer signature*' -or (Get-FileHash -LiteralPath $marker).Hash -cne $before) {
        throw ('Expected an unsigned installer to be refused before touching the interrupted update. Observed: ' + $refusal)
    }

    # One invocation must both finish the original reservation and install the selected release.
    $updated = & $current -Resume -ApplicationDirectory $app
    $state = & $current -Action Status -ApplicationDirectory $app
    $distribution = Get-Content -Raw -LiteralPath (Join-Path $app 'distribution.json') | ConvertFrom-Json
    if (!$updated.completed -or $updated.operation -cne 'update' -or $updated.application -cne $app -or
        $updated.request_id -ceq $pending.Request -or $state.Record -cne 'absent' -or
        $distribution.installation_owner -cne 'direct' -or $distribution.revision -ne 3 -or
        !(Test-Path -LiteralPath "$app.branespace-completed.$($pending.Request)" -PathType Leaf) -or
        !(Test-Path -LiteralPath "$app.branespace-completed.$($updated.request_id)" -PathType Leaf)) {throw 'The two native operations did not finish in order.'}
    $removed = & $current -Action Uninstall -ApplicationDirectory $app
    if (!$removed.completed -or $removed.operation -cne 'remove' -or (Test-Path -LiteralPath $app)) {throw 'Native removal failed.'}
    Write-Host 'Passed clean install, interrupted update, refusal of a different request and unsigned input, one-command resume to the selected build, and removal.'
} finally {
    Dismount-DiskImage -ImagePath $vhd -ErrorAction Stop
    [IO.File]::Delete($vhd)
}
