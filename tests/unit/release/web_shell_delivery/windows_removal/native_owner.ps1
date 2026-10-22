# Dot-sourced only by the explicitly enabled disposable native-owner fixture.
# Real ordinary-account registration cleanup; application/data bytes stay present.
$inventory=@{}
foreach ($file in Get-ChildItem -LiteralPath $shared -Recurse -File) {
    $inventory[$file.FullName]=(Get-FileHash -LiteralPath $file.FullName).Hash
}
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
    $hash=[Security.Cryptography.SHA256]::Create()
    try {$suffix=-join ($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($account.Sid.Value)) | ForEach-Object {$_.ToString('x2')})}
    finally {$hash.Dispose()}
    $taskPath='\ai.branespace.package-remove.'+$id+'.'+$suffix
    $scheduler=New-Object -ComObject 'Schedule.Service'; $scheduler.Connect(); $folder=$scheduler.GetFolder('\')
    $present=@($folder.GetTasks(1) | Where-Object {$_.Path -ceq $taskPath})
    if ($scenario -ceq 'unreserved') {
        if ($present.Count -ne 1) {throw 'Unconfirmed removal task was not retained.'}
        $task=$present[0]
        if ($task.State -eq 4 -or @($scheduler.GetRunningTasks(1) | Where-Object {$_.Path -ceq $taskPath}).Count -ne 0 -or
            $task.Definition.Actions.Count -ne 1 -or $task.Definition.Actions.Item(1).Path -cne ($shared+'\bin\Branespace.exe') -or
            $task.Definition.Actions.Item(1).Arguments -cne ('--branespace-package-retire '+$id) -or
            $task.Definition.Principal.RunLevel -ne 0 -or $task.Definition.Settings.AllowHardTerminate -or
            $task.Definition.Settings.ExecutionTimeLimit -cne 'PT0S') {throw 'Retained removal task definition changed.'}
        [IO.File]::WriteAllText((Join-Path $work 'unconfirmed-removal-task.xml'),$task.Xml)
        $folder.DeleteTask($taskPath,0) # Explicit fixture cleanup after private cancellation was observed.
    } elseif ($present.Count -ne 0) {throw 'Confirmed native removal left its temporary task.'}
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
