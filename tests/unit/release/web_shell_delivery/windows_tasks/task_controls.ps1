# Dot-sourced by the disposable owner rehearsal. Uses its exact fresh account,
# compiler output and bounded process helpers; no existing startup task is used.
# COM may return an account name even when registration supplied its SID.
function TaskOwnerSid([string]$value) {
    if ($value.StartsWith('S-1-')) { return ([Security.Principal.SecurityIdentifier]::new($value)).Value }
    return ([Security.Principal.NTAccount]::new($value)).Translate([Security.Principal.SecurityIdentifier]).Value
}
function UpdateTaskPath([string]$sid, [string]$id) {
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $digest = $hash.ComputeHash([Text.Encoding]::ASCII.GetBytes($sid)) } finally { $hash.Dispose() }
    return '\ai.branespace.package-update.'+$id+'.'+([BitConverter]::ToString($digest)).Replace('-','').ToLowerInvariant()
}
function ProbeUpdateTaskDefinition {
    $taskApp = $shared + '-task-profile'
    $taskBin = Join-Path $taskApp 'bin'
    $null = New-Item -ItemType Directory -Path $taskBin
    $nativeTaskProbe = Join-Path $work 'OwnerTaskLifecycle.exe'
    Copy-Item -LiteralPath $nativeTaskProbe -Destination (Join-Path $taskBin 'Branespace.exe')
    Seal (Join-Path $taskBin 'Branespace.exe') $false
    Seal $taskBin $true; Seal $taskApp $true
    $scheduler = New-Object -ComObject 'Schedule.Service'
    $scheduler.Connect(); $folder = $scheduler.GetFolder('\')
    $id = [guid]::NewGuid().ToString()
    $path = UpdateTaskPath $account.Sid.Value $id
    $otherUser = $null; $otherPath = $null
    try {
        $server = StartChild $nativeTaskProbe ('definition "{0}" {1} {2} abandon' -f $taskApp,$account.Sid.Value,$id) $false 'update-task-definition'
        Line $server 'task-registered'
        $task = $folder.GetTask($path)
        $definition = $task.Definition
        $settings = $definition.Settings
        $action = $definition.Actions.Item(1)
        if ($settings.AllowHardTerminate -or $settings.ExecutionTimeLimit -cne 'PT0S' -or
            $settings.RestartCount -ne 0 -or $settings.StartWhenAvailable -or
            $settings.StopIfGoingOnBatteries -or $settings.DisallowStartIfOnBatteries -or
            $settings.IdleSettings.StopOnIdleEnd -or $definition.Triggers.Count -ne 0 -or
            $definition.Principal.RunLevel -ne 0 -or $definition.Principal.LogonType -ne 3 -or
            (TaskOwnerSid $definition.Principal.UserId) -cne $account.Sid.Value -or
            $definition.Actions.Count -ne 1 -or $action.Path -cne (Join-Path $taskBin 'Branespace.exe') -or
            $action.Arguments -cne ('--branespace-package-update '+$id) -or
            $action.WorkingDirectory -cne $taskApp) {
            throw 'The native update task profile is not exact.'
        }
        $beforeXml = $task.Xml; $beforeSecurity = $task.GetSecurityDescriptor(5)
        # Two ordinary accounts must coexist under one update ID. Neither has
        # an interactive login here; this tests registration, not owner execution.
        $otherName = 'brp'+[guid]::NewGuid().ToString('N').Substring(0,12)
        $otherUser = New-LocalUser -Name $otherName -Password $account.Password -AccountNeverExpires -PasswordNeverExpires -Description 'Disposable Branespace update task peer'
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $otherUser
        $otherPath = UpdateTaskPath $otherUser.SID.Value $id
        if ($otherPath -ceq $path) { throw 'Update task names collided across accounts.' }
        $other = StartChild $nativeTaskProbe ('definition "{0}" {1} {2} abandon' -f $taskApp,$otherUser.SID.Value,$id) $false 'second-update-task-definition'
        Line $other 'task-registered'
        $otherTask = $folder.GetTask($otherPath)
        if ((TaskOwnerSid $otherTask.Definition.Principal.UserId) -cne $otherUser.SID.Value -or
            $otherTask.Definition.Actions.Item(1).Arguments -cne ('--branespace-package-update '+$id) -or
            $folder.GetTask($path).Xml -cne $beforeXml -or $folder.GetTask($path).GetSecurityDescriptor(5) -cne $beforeSecurity) {
            throw 'Concurrent update task changed the first account or selected the wrong second account.'
        }
        $other.Process.StandardInput.WriteLine('release'); $other.Process.StandardInput.Flush()
        Line $other 'unconfirmed-task-retained'; Finished $other
        if ((TaskOwnerSid $folder.GetTask($otherPath).Definition.Principal.UserId) -cne $otherUser.SID.Value) { throw 'Second task was lost.' }
        Record 'same-update-id-keeps-two-account-tasks-distinct'
        $server.Process.StandardInput.WriteLine('release'); $server.Process.StandardInput.Flush()
        Line $server 'unconfirmed-task-retained'; Finished $server
        $retained = $folder.GetTask($path)
        if ($retained.Xml -cne $beforeXml -or $retained.GetSecurityDescriptor(5) -cne $beforeSecurity) {
            throw 'An unconfirmed update task was changed or removed.'
        }
        Record 'native-update-task-nonterminating-profile-and-unconfirmed-retention'
        # Hosted accounts lack an interactive login. This proves task definition
        # and cleanup refusal, not execution of a long-lived ordinary participant.
    } finally {
        # This UUID runs only the inert fixture PE; fixture cleanup may retire it.
        try { $fixtureTask = $folder.GetTask($path); $fixtureTask.Stop(0); $folder.DeleteTask($path,0) } catch {}
        if ($null -ne $otherPath) {
            try { $fixtureTask = $folder.GetTask($otherPath); $fixtureTask.Stop(0); $folder.DeleteTask($otherPath,0) } catch {}
        }
        if ($null -ne $otherUser) { Remove-LocalUser -SID $otherUser.SID }
        if ([IO.Directory]::Exists($taskApp)) { Remove-Item -LiteralPath $taskApp -Recurse -Force }
    }
}
