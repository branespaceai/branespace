#Requires -Version 5.1
param([string]$Probe,[string]$CurrentPayload,[string]$Bootstrap)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1') {
    throw 'This rehearsal uses a fresh standard hosted Windows runner.'
}
$app = Join-Path $env:ProgramFiles 'Branespace'
$registry = Join-Path $env:ProgramFiles '.Branespace.branespace-consumers'
$hold = Join-Path $env:ProgramFiles '.Branespace.branespace-update-pending'
if ((Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $registry) -or (Test-Path -LiteralPath $hold)) {
    throw 'Expected an empty installation.'
}
$id = '7c900c15-1556-4378-a164-a71e133d4fcf'
$signer = 'c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af'
$old = Join-Path $env:ProgramFiles 'Branespace-RD-release-one-inputs'
$null = [IO.Directory]::CreateDirectory($old)
$directoryAcl = [Security.AccessControl.DirectorySecurity]::new()
$directoryAcl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
[IO.Directory]::SetAccessControl($old,$directoryAcl)
$base = 'https://branespace.ai/downloads/windows/production/0.1.0/x86_64/1'
foreach ($name in @('payload.json','payload.cat','BranespaceInstaller.exe','application.zip')) {
    $incoming = Join-Path $env:RUNNER_TEMP ('public-old-' + $name)
    Invoke-WebRequest -UseBasicParsing -MaximumRedirection 0 -Uri ($base+'/'+$name) -OutFile $incoming
    $path = Join-Path $old $name
    $inputFile = [IO.File]::OpenRead($incoming)
    try {
        $out = [IO.File]::Open($path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try { $inputFile.CopyTo($out); $out.Flush($true) } finally { $out.Dispose() }
    } finally { $inputFile.Dispose() }
    $fileAcl = [Security.AccessControl.FileSecurity]::new()
    $fileAcl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
    [IO.File]::SetAccessControl($path,$fileAcl)
}
$oldCompatibility = 'aaf5d3914b0efb7e73ffba438d3474e4f050e88748c964e49016f48b05dfbd2f'
$oldArchive = 'eebcdce40c7d6f183acf24f8bdbd0f835cecf1e805ec3bc203633c1bb3411bd2'
$newCompatibility = 'c4c81a95c97982632a328f5b16bc39b593c51d1164b3a7e2cd50a609f1b5e542'
$newArchive = '4bd2bf22b3d0884a99ab6c9cd415769c9f5087e39c1d47477d48c57ceb50bbbc'
$newWheel = 'bcd4d375a2eb971743487607b37b2ba9bce1947e8ec3eaf8781ad182f44d7f0f'
$wheel = Join-Path $app 'release\core.whl'
$reportTool = (Resolve-Path './tools/web_shell/windows/delivery/inspect_pending.ps1').Path
$unstarted = & $reportTool
if ($unstarted.Record -cne 'absent' -or $unstarted.RunningInstallers) {throw 'Fresh-host status differs.'}
& $Probe $old '0.1.0' 'x86_64' $oldCompatibility $oldArchive '95293098' $signer $app 'initial'
if ($LASTEXITCODE -ne 0 -or (Test-Path -LiteralPath $hold)) {throw 'Could not establish a completed original public installation.'}
$originalWheel = (Get-FileHash -LiteralPath $wheel).Hash
if ($originalWheel -ieq $newWheel) {throw 'The original Core must differ from the hotfix.'}
Write-Host 'Original public Core installed. Preparing the controlled interruption of the hotfix update.'
& $Probe $CurrentPayload '0.1.0' 'x86_64' $newCompatibility $newArchive '95305389' $signer $app 'release-interrupt'
if ($LASTEXITCODE -ne 0) {throw 'The controlled interruption could not be established.'}
$record = [IO.File]::ReadAllText($hold)
$journal = [IO.File]::ReadAllLines($hold+'.files')
$receipt = $app+'.branespace-completed.'+$id
if (!$record.StartsWith("branespace.windows_package_reservation.v1`n$id`n") -or
    $journal[2] -cne $id -or $journal[-1] -cne 'files-published' -or (Test-Path -LiteralPath $receipt)) {
    throw 'Unexpected pending operation or file journal.'
}
$journalHash = (Get-FileHash -LiteralPath ($hold+'.files')).Hash
$worker = Get-Content -Raw -LiteralPath ($app+'.branespace-worker.'+$id+'\distribution.json') | ConvertFrom-Json
if ($worker.installation_owner -cne 'direct' -or $worker.version -cne '0.1.0' -or $worker.revision -ne 2) {
    throw 'Retained update does not match the direct hotfix.'
}
Write-Host 'Verified retained direct 0.1.0 revision 2, original operation ID, and files-published journal.'
$observed = & $reportTool
if ($observed.RunningInstallers -ne 0 -or $observed.Request -cne $id -or
    $observed.Record -cne 'branespace.windows_package_reservation.v1' -or
    $observed.Owner -cne 'direct' -or $observed.Version -cne '0.1.0' -or $observed.Revision -ne 2 -or
    $observed.Journal -cne 'files-published' -or $observed.Receipt -or $observed.RemovalHelper) {
    throw 'The read-only status check did not identify this interrupted public update.'
}
$expectedUrl = 'https://branespace.ai/downloads/windows/production/0.1.0/x86_64/2/install.ps1'
if ($observed.RecoveryInstaller -cne $expectedUrl -or $observed.RepairArguments -cne ('-Action Repair -RepairRequestId ' + $id)) {
    throw ('Original signed installer or arguments missing. Source=' + $worker.origin + ' channel=' + $worker.channel +
        ' track=' + $worker.track + ' stage=' + $observed.Journal + ' guidance=' + $observed.Guidance)
}
$newEntry = Join-Path $env:RUNNER_TEMP 'new-bootstrap.ps1'
$unused = '1' * 64
& python -B -m tools.web_shell.windows.delivery.render --channel staging --base-url https://example.invalid/offline --version 0.1.1 --architecture x86_64 --compatibility-sha256 $unused --archive-sha256 $unused --archive-bytes 1 --signer-sha256 $unused --output $newEntry
if ($LASTEXITCODE) {throw 'Failed to render the next bootstrap.'}
$plan = & $newEntry -Action Status
$newRefusal = ''
try { $null = & $newEntry -Action Install } catch { $newRefusal = $_.Exception.Message }
if ($plan.Request -cne $observed.Request -or $plan.RecoveryInstaller -cne $expectedUrl -or !$newRefusal.Contains($observed.RepairArguments) -or
    !$newRefusal.Contains($expectedUrl) -or (Get-FileHash -LiteralPath ($hold+'.files')).Hash -cne $journalHash) {
    throw 'The new bootstrap failed to identify the original release before a fresh download.'
}
Write-Host 'The next bootstrap found the original signed release and operation offline and preserved the file journal.'
$refusal = ''
try { $null = & $Bootstrap -Action Install } catch { $refusal = $_.Exception.Message }
if ($refusal -notmatch 'Native installer exit 75:' -or $refusal -notmatch 'phase=inventory' -or
    [IO.File]::ReadAllText($hold) -cne $record -or (Get-FileHash -LiteralPath ($hold+'.files')).Hash -cne $journalHash) {
    throw 'Ordinary install did not preserve the pending transaction as expected.'
}
Write-Host 'The public installer reproduced exit 75 at inventory and preserved the original reservation and journal.'
# Fetch exactly the immutable direct script named by the report. Require the
# same Authenticode-verified bytes used to reproduce the original refusal.
$selected = Join-Path $env:RUNNER_TEMP 'original-signed-recovery.ps1'
Invoke-WebRequest -UseBasicParsing -MaximumRedirection 0 -Uri $plan.RecoveryInstaller -OutFile $selected
if ((Get-FileHash -LiteralPath $selected).Hash -cne (Get-FileHash -LiteralPath $Bootstrap).Hash -or
    (Get-AuthenticodeSignature -LiteralPath $selected).Status -ne 'Valid') {throw 'The reported recovery installer differs from the signed hotfix.'}
$repair = & $selected -Action Repair -RepairRequestId $plan.Request
if (!$repair.completed -or $repair.operation -cne 'repair' -or $repair.request_id -cne $id -or
    (Test-Path -LiteralPath $hold) -or [IO.File]::ReadAllText($receipt) -cne $record -or
    ![IO.File]::ReadAllText($receipt+'.files').EndsWith("complete-files`n") -or
    (Get-FileHash -LiteralPath $wheel).Hash -ine $newWheel -or
    (Get-FileHash -LiteralPath ($app+'.branespace-previous.'+$id+'\release\core.whl')).Hash -cne $originalWheel) {
    throw 'The original repair, completion receipt or retained Core did not verify.'
}
Write-Host 'The production PowerShell repair completed the original request, cleared its hold, installed the correct hotfix, and retained the original Core.'
$finished = & $reportTool
if ($finished.Record -cne 'absent' -or $finished.RunningInstallers) {throw 'Post-repair status differs.'}
