function CheckRemovalTask([string]$sid, [string]$id, [bool]$retained) {
    $hash=[Security.Cryptography.SHA256]::Create()
    try {$suffix=-join ($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($sid)) | ForEach-Object {$_.ToString('x2')})}
    finally {$hash.Dispose()}
    $taskPath='\ai.branespace.package-remove.'+$id+'.'+$suffix
    $scheduler=New-Object -ComObject 'Schedule.Service'; $scheduler.Connect(); $folder=$scheduler.GetFolder('\')
    $present=@($folder.GetTasks(1) | Where-Object {$_.Path -ceq $taskPath})
    if ($retained) {
        if ($present.Count -ne 1) {throw 'Unconfirmed removal task was not retained.'}
        $task=$present[0]
        if ($task.State -eq 4 -or @($scheduler.GetRunningTasks(1) | Where-Object {$_.Path -ceq $taskPath}).Count -ne 0 -or
            $task.Definition.Actions.Count -ne 1 -or $task.Definition.Actions.Item(1).Path -cne ($shared+'\bin\Branespace.exe') -or
            $task.Definition.Actions.Item(1).Arguments -cne ('--branespace-package-retire '+$id) -or
            $task.Definition.Principal.RunLevel -ne 0 -or $task.Definition.Settings.AllowHardTerminate -or
            $task.Definition.Settings.ExecutionTimeLimit -cne 'PT0S') {throw 'Retained removal task definition changed.'}
        [IO.File]::WriteAllText((Join-Path $work ($id+'-'+$suffix+'-unconfirmed-removal-task.xml')),$task.Xml)
        $folder.DeleteTask($taskPath,0) # Explicit fixture cleanup after private cancellation was observed.
    } elseif ($present.Count -ne 0) {throw 'Confirmed native removal left its temporary task.'}
}
# Dot-sourced only by the explicitly enabled disposable native-owner fixture.
# Real ordinary-account registration cleanup; application/data bytes stay present.
$inventory=@{}
foreach ($file in Get-ChildItem -LiteralPath $shared -Recurse -File) {
    $inventory[$file.FullName]=(Get-FileHash -LiteralPath $file.FullName).Hash
}
# Make owner inspection unavailable before any task can start. Sign-in is a
# prerequisite to check, not a diagnosis of why the participant was unavailable.
$id=[guid]::NewGuid().ToString()
$image=[IO.File]::Open((Join-Path $bin 'Branespace.exe'),'Open','Read','None')
try {
    $installer=Join-Path $installerBuild 'BranespaceInstaller.exe'
    $child=StartChild $installer ('remove "{0}" {1}' -f $shared,$id) $false 'removal-owner-unavailable'
    if (!$child.Process.WaitForExit(30000) -or !$child.Errors.Wait(2000) -or $child.Process.ExitCode -ne 75) {
        throw 'Expected a settled refusal before owner inspection.'
    }
    $message=$child.Errors.Result
    $child.Process.Dispose(); $child.Closed=$true
    if (!$message.Contains('signed in') -or $message.Contains('repair') -or
        $message.Contains($shared) -or $message.Contains($account.Sid.Value) -or $message.Contains($id)) {
        throw 'Expected private, actionable owner inspection guidance.'
    }
} finally { $image.Dispose() }
CheckRemovalTask $account.Sid.Value $id $false
foreach ($scenario in @('cancel','unreserved','retire')) {
    $id=[guid]::NewGuid().ToString()
    $server=StartChild $probe ('remove "{0}" {1} {2} {3}' -f $shared,$account.Sid.Value,$id,$scenario) $false ('native-removal-'+$scenario)
    Line $server 'ready'
    AwaitOwnerListener $server $id
    Send $client @{operation='native-removal';id=$id;scenario=$scenario}
    Line $client 'native-removal-command-returned' 90000
    Line $server 'native-removal-coordinator-settled' 90000
    Finished $server
    Send $client @{operation='owner-scope-released';id=$id}
    Line $client ('native-removal-'+$scenario+'-private-data-preserved') 30000
    CheckRemovalTask $account.Sid.Value $id ($scenario -ceq 'unreserved')
    foreach ($path in $inventory.Keys) {
        if ((Get-FileHash -LiteralPath $path).Hash -cne $inventory[$path]) {throw 'Removal changed application bytes.'}
    }
    Record ('native-owner-removal-'+$scenario+'-data-and-app-preserved')
}
$reservation=Join-Path $env:ProgramFiles ('.'+[IO.Path]::GetFileName($shared)+'.branespace-update-pending')
$retained=[IO.File]::ReadAllText($reservation)
if ($retained -cnotmatch ('\Abranespace\.windows_package_reservation\.v1\n'+$id+'\n[0-9a-f]{64}\n\z')) {
    throw 'Completed private removal did not retain the exact native startup hold.'
}
[IO.File]::WriteAllText((Join-Path $work 'native-removal-pending.txt'),$retained)
Send $client @{operation='finish'}
Line $client 'ordinary-owner-cleanup-complete'
Finished $client
Record 'native-owner-removal-completed-hold-retained'

# The preceding single-account protocol has completed. A fresh operation with
# no registered consumers must also acquire real custody.
# Reset only this completed disposable marker; no product retry clears it.
Remove-Item -LiteralPath $reservation -Force
$reservation=$null
$id=[guid]::NewGuid().ToString()
$server=StartChild $probe ('remove-group "{0}" {1} retire' -f $shared,$id) $false 'native-removal-empty'
Line $server 'ready'
Line $server 'native-removal-group-settled'
Finished $server
$reservation=Join-Path $env:ProgramFiles ('.'+[IO.Path]::GetFileName($shared)+'.branespace-update-pending')
if ([IO.File]::ReadAllText($reservation) -cnotmatch ('\Abranespace\.windows_package_reservation\.v1\n'+$id+'\n[0-9a-f]{64}\n\z')) {
    throw 'Empty-inventory removal did not retain its exact hold.'
}
Record 'empty-inventory-removal-claimed-native-custody-and-retained-hold'

Remove-Item -LiteralPath $reservation -Force
$reservation=$null
$participants=@()
for ($number=0; $number -lt 2; ++$number) {
    if ($number -eq 1) {CreateOrdinaryAccount}
    $peer=StartChild (Join-Path $env:pythonLocation 'python.exe') $arguments $true ('ordinary-removal-'+$number)
    Line $peer 'ready'
    $participants+=@{Account=$account;Client=$peer}
}
$participants=@($participants | Sort-Object {$_.Account.Sid.Value})
foreach ($scenario in @('cancel','busy','files')) {
    $id=[guid]::NewGuid().ToString()
    $server=StartChild $probe ('remove-group "{0}" {1} {2}' -f $shared,$id,$scenario) $false ('native-removal-group-'+$scenario)
    Line $server 'ready'
    # Native removal opens the owners in order under one two-minute deadline.
    # The next listener cannot exist until the preceding owner finishes inspection.
    $groupClock = [Diagnostics.Stopwatch]::StartNew()
    for ($number=0; $number -lt $participants.Count; ++$number) {
        $entry=$participants[$number]; $account=$entry.Account
        AwaitOwnerListener $server $id ([Math]::Max([long]0, 120000 - $groupClock.ElapsedMilliseconds))
        $mode=if ($scenario -ceq 'busy' -and $number -eq 0) {'group-busy-prepared'} else {'group-'+$scenario}
        Send $entry.Client @{operation='native-removal';id=$id;scenario=$mode}
    }
    foreach ($entry in $participants) {Line $entry.Client 'native-removal-command-returned' 120000}
    Line $server 'native-removal-group-settled' 120000
    Finished $server
    for ($number=0; $number -lt $participants.Count; ++$number) {
        $entry=$participants[$number]
        $mode=if ($scenario -ceq 'busy' -and $number -eq 0) {'group-busy-prepared'} else {'group-'+$scenario}
        Send $entry.Client @{operation='owner-scope-released';id=$id}
        Line $entry.Client ('native-removal-'+$mode+'-private-data-preserved')
        CheckRemovalTask $entry.Account.Sid.Value $id ($scenario -ceq 'busy' -and $number -eq 1)
    }
    $pending=Join-Path $env:ProgramFiles ('.'+[IO.Path]::GetFileName($shared)+'.branespace-update-pending')
    if ($scenario -ceq 'files') {
        if ([IO.Directory]::Exists($shared) -or [IO.File]::Exists($pending)) {throw 'Application removal did not complete.'}
        $receipt=$shared+'.branespace-removed.'+$id
        $recovery=$shared+'.branespace-removal.'+$id
        $completionFiles.Add($receipt);$materializations.Add($recovery)
        if ([IO.File]::ReadAllText($receipt) -cnotmatch ('\Abranespace\.windows_package_reservation\.v1\n'+$id+'\n[0-9a-f]{64}\n\z')) {
            throw 'Application removal lost its completion receipt.'
        }
        foreach ($name in @('BranespaceInstaller.exe','request.bin')) {
            if (-not [IO.File]::Exists((Join-Path $recovery $name))) {throw 'Native removal recovery material was not retained.'}
        }
        Record 'two-account-native-removal-deleted-application-and-preserved-instance-data'
    } else {
        foreach ($path in $inventory.Keys) {
            if ((Get-FileHash -LiteralPath $path).Hash -cne $inventory[$path]) {throw 'Unsettled removal changed application bytes.'}
        }
        if ([IO.File]::Exists($pending)) {throw 'Cancelled or postponed group removal reserved application files.'}
        Record ('two-account-native-removal-'+$scenario+'-data-and-app-preserved')
    }
}
foreach ($entry in $participants) {
    Send $entry.Client @{operation='finish'}
    Line $entry.Client 'ordinary-owner-cleanup-complete'
    Finished $entry.Client
}
Record 'two-account-removal-complete-startup-absent-and-private-data-retained'
. (Join-Path $fixtures '..\windows_removal\file_removal.ps1')
. (Join-Path $fixtures '..\windows_removal\reinstall.ps1')
