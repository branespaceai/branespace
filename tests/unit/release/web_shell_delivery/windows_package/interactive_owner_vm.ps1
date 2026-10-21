# Disposable feasibility check; no Branespace instance, service, database or
# installed application is opened or changed. Run in an Administrator PowerShell
# while CodexBuddy remains signed in. No account password is requested or stored.
# This is not release qualification or an authentication proof for the product.
#Requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this disposable check in an elevated Administrator PowerShell.'
}
$user = Get-LocalUser -Name CodexBuddy
if (-not $user.Enabled -or (Get-LocalGroupMember -SID 'S-1-5-32-544' | Where-Object SID -eq $user.SID)) {
    throw 'CodexBuddy must be an enabled ordinary account.'
}
$id = [guid]::NewGuid().ToString()
$work = Join-Path $env:ProgramData ('BranespaceInteractiveRnD-' + $id)
$name = 'ai.branespace.interactive-rnd.' + $id
$task = $null
$registeredXml = $null
$report = [ordered]@{qualified=$false; instance_changed=$false; password_supplied=$false; passed=$false; task_removed=$false}
$null = New-Item -ItemType Directory -Path $work
$acl = [Security.AccessControl.DirectorySecurity]::new()
$acl.SetAccessRuleProtection($true,$false)
$acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
foreach ($entry in @(@('S-1-5-32-544','FullControl'),@('S-1-5-18','FullControl'),@($user.SID.Value,'ReadAndExecute'))) {
    $rule = [Security.AccessControl.FileSystemAccessRule]::new(
        [Security.Principal.SecurityIdentifier]::new($entry[0]),
        [Security.AccessControl.FileSystemRights]([string]$entry[1]),
        [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit',
        [Security.AccessControl.PropagationFlags]::None,
        [Security.AccessControl.AccessControlType]::Allow)
    $acl.AddAccessRule($rule)
}
[IO.Directory]::SetAccessControl($work,$acl)
$output = Join-Path $work 'observation.json'
[IO.File]::WriteAllText($output,'')
$resultAcl = [IO.File]::GetAccessControl($output)
$resultAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($user.SID,[Security.AccessControl.FileSystemRights]::Write,[Security.AccessControl.AccessControlType]::Allow))
[IO.File]::SetAccessControl($output,$resultAcl)
$script = Join-Path $work 'child.ps1'
$child = @'
$ErrorActionPreference = 'Stop'
$i = [Security.Principal.WindowsIdentity]::GetCurrent()
$p = [Security.Principal.WindowsPrincipal]::new($i)
$result = [ordered]@{sid=$i.User.Value; elevated=$p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator); pid=$PID; session_id=(Get-Process -Id $PID).SessionId}
[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'observation.json'),($result | ConvertTo-Json -Compress))
Start-Sleep -Seconds 20
'@
[IO.File]::WriteAllText($script,$child,[Text.UTF8Encoding]::new($false))
try {
    $scheduler = New-Object -ComObject Schedule.Service
    $scheduler.Connect()
    $folder = $scheduler.GetFolder('\')
    $definition = $scheduler.NewTask(0)
    $definition.Principal.UserId = $user.SID.Value
    $definition.Principal.LogonType = 3
    $definition.Principal.RunLevel = 0
    $definition.Settings.Enabled = $true
    $definition.Settings.Hidden = $true
    $definition.Settings.AllowDemandStart = $true
    $definition.Settings.DisallowStartIfOnBatteries = $false
    $definition.Settings.StopIfGoingOnBatteries = $false
    $definition.Settings.RunOnlyIfIdle = $false
    $definition.Settings.StartWhenAvailable = $false
    $definition.Settings.ExecutionTimeLimit = 'PT1M'
    $action = $definition.Actions.Create(0)
    $action.Path = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $action.Arguments = '-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + $script + '"'
    $action.WorkingDirectory = $work
    $task = $folder.RegisterTaskDefinition($name,$definition,18,$user.SID.Value,$null,3,'O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)')
    $registeredXml = $task.Xml
    $null = $task.Run($null)
    $until = [DateTime]::UtcNow.AddSeconds(30)
    $observed = $null
    while ([DateTime]::UtcNow -lt $until) {
        if ((Get-Item -LiteralPath $output).Length -gt 0) {
            try { $observed = [IO.File]::ReadAllText($output) | ConvertFrom-Json; break } catch { }
        }
        Start-Sleep -Milliseconds 250
    }
    $report['task_state'] = $task.State
    $report['last_task_result'] = $task.LastTaskResult
    if ($null -ne $observed) {
        $process = Get-Process -Id $observed.pid -IncludeUserName
        $report['observation'] = $observed
        $report['os_process_user'] = $process.UserName
        $report['os_session_id'] = $process.SessionId
        $expected = ([Security.Principal.NTAccount]::new($process.UserName)).Translate([Security.Principal.SecurityIdentifier]).Value
        if ($observed.sid -cne $user.SID.Value -or $observed.elevated -or
            $expected -cne $user.SID.Value -or $process.SessionId -eq 0 -or
            $process.SessionId -ne $observed.session_id) { throw 'Unexpected task process identity.' }
        $report.passed = $true
    }
} finally {
    if ($null -ne $task) {
        $current = $folder.GetTask($name)
        if ($current.Xml -cne $registeredXml) { throw 'Temporary task changed; retaining it for inspection.' }
        # Only this freshly created, fixed, data-free probe is stopped.
        $current.Stop(0)
        $folder.DeleteTask($name,0)
        $report.task_removed = $true
    }
    $report['retained_diagnostics'] = $work
    $json = $report | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText((Join-Path $work 'result.json'),$json)
    Write-Host $json
}
