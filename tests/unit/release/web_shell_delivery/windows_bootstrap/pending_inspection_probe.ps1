#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$directory = Join-Path ([IO.Path]::GetTempPath()) ('branespace-readonly-' + [guid]::NewGuid().ToString('N'))
$app = Join-Path $directory 'Branespace'
$marker = Join-Path $directory '.Branespace.branespace-update-pending'
$id = 'a57f1657-78db-4aeb-99e3-c1608c6b2613'
$receipt = "$app.branespace-completed.$id"
$worker = "$app.branespace-worker.$id"
$utf8 = [Text.UTF8Encoding]::new($false)
$tool = (Resolve-Path './tools/web_shell/windows/delivery/inspect_pending.ps1').Path
$stageMarker = Join-Path $directory ('.Branespace.branespace-next.' + $id + '.branespace-update-pending')
$null = [IO.Directory]::CreateDirectory($directory)
try {
    $report = & $tool -ApplicationDirectory $app
    if ($report.Record -cne 'absent' -or (Test-Path -LiteralPath $app)) {throw 'Inspecting an absent application changed it.'}
    $digest = '1' * 64
    $initial = "branespace.windows_initial_install.v1`n$id`n$digest`n"
    [IO.File]::WriteAllText($marker,$initial,$utf8)
    $report = & $tool -ApplicationDirectory $app
    if ($report.Record -cne 'branespace.windows_initial_install.v1' -or $report.Request -cne $id -or
        $report.Owner -or $report.Journal -cne 'absent') {throw 'Initial hold status differs.'}
    $hold = "branespace.windows_package_reservation.v1`n$id`n$digest`n"
    [IO.File]::WriteAllText($marker,$hold,$utf8)
    $null = [IO.Directory]::CreateDirectory("$app.branespace-removal.$id")
    $report = & $tool -ApplicationDirectory $app
    if (!$report.RemovalHelper -or $report.Owner -or $report.Journal -cne 'absent' -or $report.Receipt) {throw 'Removal evidence was mistaken for an update.'}
    $journal = "branespace.windows_application_publication.v1`n$hold"
    foreach ($row in @(0,1,2,4,3,5)) { $journal += "$row 1 0 $row 1 1 1 1`n" }
    [IO.File]::WriteAllText($marker+'.files',$journal,$utf8)
    $null = [IO.Directory]::CreateDirectory($worker)
    $null = [IO.Directory]::CreateDirectory((Join-Path $worker 'release'))
    $compatibility = Join-Path $worker 'release\shell-compatibility.json'
    [IO.File]::WriteAllText($compatibility,'{}',$utf8)
    $sha = (Get-FileHash -LiteralPath $compatibility).Hash.ToLowerInvariant()
    $metadata = '{"schema":"branespace.application_distribution.v1","platform":"windows","architecture":"x86_64","installation_owner":"direct","version":"0.1.0","revision":2,"origin":"https://branespace.ai","channel":"production","track":"stable","compatibility_sha256":"sha256:' + $sha + '"}'
    [IO.File]::WriteAllText((Join-Path $worker 'distribution.json'),$metadata,$utf8)
    $report = & $tool -ApplicationDirectory $app
    if ($report.Owner -cne 'direct' -or $report.Revision -ne 2 -or $report.Version -cne '0.1.0' -or $report.Journal -cne 'checkpoint' -or $report.RepairArguments) {throw 'Conflicting removal evidence was accepted for update.'}
    [IO.Directory]::Delete("$app.branespace-removal.$id")
    if ((& $tool -ApplicationDirectory $app).RecoveryInstaller) {throw 'Missing stage hold allowed recovery guidance.'}
    [IO.File]::WriteAllText($stageMarker,$hold,$utf8)
    $expectedInstaller = 'https://branespace.ai/downloads/windows/production/0.1.0/x86_64/2/install.ps1'
    $expectedArgs = '-Action Repair -RepairRequestId ' + $id
    $prepared = & $tool -ApplicationDirectory $app
    if ($prepared.RecoveryInstaller -cne $expectedInstaller -or $prepared.RepairArguments -cne $expectedArgs -or
        $prepared.RecoveryCompatibilitySha256 -cne $sha) {throw 'Original signed update was not identified.'}
    $bootstrap = Join-Path $directory 'install.ps1'
    $pin = '1' * 64
    & python -B -m tools.web_shell.windows.delivery.render --channel staging --base-url https://example.invalid/fixture --version 0.1.1 --architecture x86_64 --compatibility-sha256 $pin --archive-sha256 $pin --archive-bytes 1 --signer-sha256 $pin --output $bootstrap
    if ($LASTEXITCODE) {throw 'Could not render the bootstrap for the status test.'}
    $reported = & $bootstrap -Action Status -ApplicationDirectory $app
    if ($reported.Request -cne $id -or $reported.RecoveryInstaller -cne $expectedInstaller) {throw 'A newer bootstrap did not identify the original release.'}
    $refusal = ''
    try { & $bootstrap -ApplicationDirectory $app -PayloadDirectory (Join-Path $directory 'absent') }
    catch {$refusal = $_.Exception.Message}
    if (!$refusal.Contains($expectedInstaller) -or !$refusal.Contains($expectedArgs) -or [IO.File]::ReadAllText($marker) -cne $hold) {
        throw 'Normal installation failed to identify and preserve the original operation before acquisition.'
    }
    $idle = Join-Path $directory 'BranespaceInstaller.exe'
    [IO.File]::Copy((Join-Path ([Environment]::SystemDirectory) 'cmd.exe'),$idle)
    $start = [Diagnostics.ProcessStartInfo]::new($idle,'/d /q /k')
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $process = [Diagnostics.Process]::Start($start)
    try {
        $running = & $bootstrap -Action Status -ApplicationDirectory $app
        $blocked = ''
        try { & $bootstrap -ApplicationDirectory $app -PayloadDirectory (Join-Path $directory 'absent') }
        catch {$blocked = $_.Exception.Message}
        if ($running.Record -cne 'installer-running-with-reservation' -or $running.RepairArguments -or $blocked -cne $running.Guidance) {
            throw 'The ordinary installer attempted to act while a previous operation was still running.'
        }
    } finally {
        $process.StandardInput.WriteLine('exit')
        $process.StandardInput.Close()
        if (!$process.WaitForExit(3000)) {$process.Kill(); $process.WaitForExit()}
        $process.Dispose()
    }
    [IO.File]::WriteAllText($compatibility,'changed',$utf8)
    if ((& $tool -ApplicationDirectory $app).RecoveryInstaller) {throw 'Mismatched worker compatibility was accepted.'}
    [IO.File]::WriteAllText($compatibility,'{}',$utf8)
    foreach ($different in @($metadata.Replace('"direct"','"chocolatey"'),$metadata.Replace('https://branespace.ai','https://example.test'))) {
        [IO.File]::WriteAllText((Join-Path $worker 'distribution.json'),$different,$utf8)
        if ((& $tool -ApplicationDirectory $app).RecoveryInstaller) {throw 'A different distribution was directed to a public direct installer.'}
    }
    [IO.File]::WriteAllText((Join-Path $worker 'distribution.json'),$metadata,$utf8)
    [IO.File]::WriteAllText($marker+'.files',$journal+"files-published`n",$utf8)
    if ((& $tool -ApplicationDirectory $app).Journal -cne 'unrecognized') {throw 'Incomplete journal steps were reported as published.'}
    $published = $journal + (@('reserve-retained-tree','workspace','retain-old-entry-0','retain-old-entry-1',
        'retain-new-entry-0','retain-new-entry-1','retain-old-tree','place-new-tree','place-old-entry-0',
        'place-old-entry-1','place-new-entry-0','place-new-entry-1','files-published','') -join "`n")
    [IO.File]::WriteAllText($marker+'.files',$published,$utf8)
    $report = & $tool -ApplicationDirectory $app
    if ($report.Journal -cne 'files-published' -or $report.RepairArguments -cne $expectedArgs -or [IO.File]::ReadAllText($marker) -cne $hold -or
        [IO.File]::ReadAllText($marker+'.files') -cne $published) {throw 'Reading a pending update changed the package state.'}
    [IO.File]::WriteAllText($marker+'.files',$published.Replace($id,'41f01d22-9f7d-44c8-8bc0-8d655074caa0'),$utf8)
    if ((& $tool -ApplicationDirectory $app).Journal -cne 'unrecognized') {throw 'A different request was reported as the original update.'}
    [IO.File]::WriteAllText($receipt,$hold,$utf8)
    [IO.File]::Move($marker+'.files',$receipt+'.files')
    [IO.File]::WriteAllText($receipt+'.files',$published+"complete-files`n",$utf8)
    $report = & $tool -ApplicationDirectory $app
    if (!$report.Receipt -or $report.Journal -cne 'complete-files' -or $report.RepairArguments -or [IO.File]::ReadAllText($marker) -cne $hold) {throw 'Completed-file evidence differs.'}
    Write-Host 'Read-only report passed for an absent installation, first install, removal, update checkpoint, published files, mismatched request, and completed files.'
} finally {
    [IO.Directory]::Delete($directory,$true)
}
