#Requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$FixturePath,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string]$ExpectedSha256,
    [Parameter(Mandatory=$true)][string]$OwnerSid
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_WINDOWS_OWNER_TEST -cne '1') {
    throw 'Explicit disposable task rehearsal opt-in is required.'
}
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Use the approved administrator test shell; the peer remains ordinary.'
}
$owner = New-Object Security.Principal.SecurityIdentifier($OwnerSid)
if ($owner.Value -cne $OwnerSid -or (Get-FileHash -LiteralPath $FixturePath -Algorithm SHA256).Hash.ToLowerInvariant() -cne $ExpectedSha256) {
    throw 'The exact fixture or owner was not selected.'
}
$work = Join-Path $env:ProgramFiles ('BranespaceTaskLifecycleRnD-'+[guid]::NewGuid().ToString('N'))
$bin = Join-Path $work 'bin'
$null = New-Item -ItemType Directory -Path $bin
$exe = Join-Path $bin 'Branespace.exe'
Copy-Item -LiteralPath $FixturePath -Destination $exe
function Seal([string]$path, [bool]$directory) {
    $type = if ($directory) {'System.Security.AccessControl.DirectorySecurity'} else {'System.Security.AccessControl.FileSecurity'}
    $acl = New-Object $type
    $acl.SetAccessRuleProtection($true,$false)
    $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
    foreach ($value in @('S-1-5-32-544','S-1-5-18','S-1-5-32-545')) {
        $sid = New-Object Security.Principal.SecurityIdentifier($value)
        $rights = if ($value -ceq 'S-1-5-32-545') {[Security.AccessControl.FileSystemRights]::ReadAndExecute} else {[Security.AccessControl.FileSystemRights]::FullControl}
        $null = $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($sid,$rights,[Security.AccessControl.AccessControlType]::Allow)))
    }
    if ($directory) { [IO.Directory]::SetAccessControl($path,$acl) } else { [IO.File]::SetAccessControl($path,$acl) }
}
Seal $exe $false; Seal $bin $true; Seal $work $true
$scheduler = New-Object -ComObject 'Schedule.Service'
$scheduler.Connect(); $folder = $scheduler.GetFolder('\')
# COM may return an account name even when registration supplied its SID.
function TaskOwnerSid([string]$value) {
    if ($value.StartsWith('S-1-')) { return ([Security.Principal.SecurityIdentifier]::new($value)).Value }
    return ([Security.Principal.NTAccount]::new($value)).Translate([Security.Principal.SecurityIdentifier]).Value
}
$report = [ordered]@{qualified=$false;instance_changed=$false;database_opened=$false;password_supplied=$false;passed=$false;retained_diagnostics=$work;fixture_sha256=$ExpectedSha256;checks=@()}
$hash = [Security.Cryptography.SHA256]::Create()
try { $digest = $hash.ComputeHash([Text.Encoding]::ASCII.GetBytes($OwnerSid)) } finally { $hash.Dispose() }
$ownerSuffix = ([BitConverter]::ToString($digest)).Replace('-','').ToLowerInvariant()
$attempts = New-Object Collections.Generic.List[object]
function Running([string]$path) {
    $count = 0
    foreach ($task in $scheduler.GetRunningTasks(1)) { if ($task.Path -ceq $path) { $count++ } }
    return $count
}
function Line($process, [string]$expected) {
    $line = $process.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(15000) -or $line.Result -cne $expected) {
        $value = if ($line.IsCompleted) {$line.Result} else {'deadline'}
        throw ('Expected {0}, got {1}' -f $expected,$value)
    }
}
function Tell($process, [string]$text) {
    $process.StandardInput.WriteLine($text); $process.StandardInput.Flush()
}
function Settled([string]$path) {
    $until = [DateTime]::UtcNow.AddSeconds(15)
    do {
        if ($folder.GetTask($path).State -eq 3 -and (Running $path) -eq 0) { return }
        Start-Sleep -Milliseconds 50
    } while ([DateTime]::UtcNow -lt $until)
    throw 'The inert fixture task did not settle; retained for inspection.'
}
function Missing([string]$path) {
    try { $null = $folder.GetTask($path); return $false } catch {
        $cause = $_.Exception; while ($null -ne $cause.InnerException) { $cause = $cause.InnerException }
        if ($cause.HResult -ne -2147024894) { throw }
        return $true
    }
}
try {
    foreach ($scenario in @('cancel','abandon','changed','security')) {
        $id = [guid]::NewGuid().ToString()
        $path = '\ai.branespace.package-update.'+$id+'.'+$ownerSuffix
        $operation = if ($scenario -ceq 'security') {'changed'} else {$scenario}
        $start = New-Object Diagnostics.ProcessStartInfo
        $start.FileName = $exe
        $start.Arguments = 'live "{0}" {1} {2} {3}' -f $work,$OwnerSid,$id,$operation
        $start.UseShellExecute = $false; $start.CreateNoWindow = $true
        $start.RedirectStandardInput = $true; $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
        $start.WorkingDirectory = [Environment]::SystemDirectory
        $start.EnvironmentVariables.Clear()
        $start.EnvironmentVariables['SYSTEMROOT'] = [IO.Directory]::GetParent([Environment]::SystemDirectory).FullName
        $priorEncoding = [Console]::InputEncoding
        try {
            [Console]::InputEncoding = [Text.UTF8Encoding]::new($false, $true)
            $process = [Diagnostics.Process]::Start($start)
        } finally { [Console]::InputEncoding = $priorEncoding }
        $attempt = [pscustomobject]@{Id=$id;Path=$path;Process=$process;Errors=$process.StandardError.ReadToEndAsync();Scenario=$scenario;Finished=$false}
        $attempts.Add($attempt)
        Line $process 'task-registered'
        Line $process 'live-owner-retained'
        $task = $folder.GetTask($path); $definition = $task.Definition
        if ($task.State -ne 4 -or (Running $path) -ne 1 -or
            $definition.Settings.AllowHardTerminate -or $definition.Settings.ExecutionTimeLimit -cne 'PT0S' -or
            $definition.Principal.RunLevel -ne 0 -or $definition.Principal.LogonType -ne 3 -or
            (TaskOwnerSid $definition.Principal.UserId) -cne $OwnerSid -or $definition.Triggers.Count -ne 0 -or
            $definition.Settings.RestartCount -ne 0 -or $definition.Actions.Count -ne 1 -or
            $definition.Actions.Item(1).Path -cne $exe -or
            $definition.Actions.Item(1).Arguments -cne ('--branespace-package-update '+$id)) {
            throw 'The live native task was not exact, ordinary and single-instance.'
        }
        if ($scenario -ceq 'changed') {
            $definition.RegistrationInfo.Description = 'Deliberately altered inert RnD task'
            $null = $folder.RegisterTaskDefinition($path,$definition,20,$OwnerSid,$null,3,'O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)')
        } elseif ($scenario -ceq 'security') {
            $task.SetSecurityDescriptor(('O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FR;;;{0})' -f $OwnerSid),16)
        }
        $beforeXml = $folder.GetTask($path).Xml
        $beforeSecurity = $folder.GetTask($path).GetSecurityDescriptor(5)
        Tell $process $(if ($scenario -ceq 'abandon') {'abandon'} else {'cancel'})
        $expected = switch ($scenario) {'cancel' {'cooperative-terminal-cleanup'} 'abandon' {'unconfirmed-task-retained'} default {'altered-task-retained'}}
        Line $process $expected
        if (-not $process.WaitForExit(10000) -or $process.ExitCode -ne 0 -or -not $attempt.Errors.Wait(2000) -or $attempt.Errors.Result) {
            throw 'The native controller did not settle successfully.'
        }
        if ($scenario -ceq 'cancel') {
            if (-not (Missing $path)) { throw 'A settled exact task was not removed.' }
        } else {
            $retained = $folder.GetTask($path)
            if ($retained.Xml -cne $beforeXml -or $retained.GetSecurityDescriptor(5) -cne $beforeSecurity) {
                throw 'An unconfirmed or altered task was changed by native cleanup.'
            }
            if ($scenario -ceq 'abandon') {
                if ($retained.State -ne 4 -or (Running $path) -ne 1) {
                    throw 'The ordinary fixture did not survive the installer process exit.'
                }
                $event = [Threading.EventWaitHandle]::OpenExisting(('Global\BranespaceTaskRnD.'+$id),[Security.AccessControl.EventWaitHandleRights]::Modify)
                try { $null = $event.Set() } finally { $event.Dispose() }
            }
            Settled $path
            # The fixture, not the product, owns this deliberately retained task.
            $folder.DeleteTask($path,0)
            if (-not (Missing $path)) { throw 'The inert fixture task was not retired.' }
        }
        $attempt.Finished = $true
        $report.checks += [ordered]@{scenario=$scenario;native_peer_verified=$true;passed=$true;task_removed=$true}
    }
    $report.passed = $true
} catch {
    $report['failure'] = $_.Exception.Message
    throw
} finally {
    foreach ($attempt in $attempts) {
        if (-not $attempt.Finished) {
            # Release only this script's inert fixture event. Never force-stop a
            # participant or touch any pre-existing task when a test fails.
            try {
                $event = [Threading.EventWaitHandle]::OpenExisting(('Global\BranespaceTaskRnD.'+$attempt.Id),[Security.AccessControl.EventWaitHandleRights]::Modify)
                try { $null = $event.Set() } finally { $event.Dispose() }
            } catch {}
        }
        # Closing this fixture-owned stdin settles a controller still waiting
        # for the test harness; it never dispatches a product cancellation.
        $attempt.Process.StandardInput.Close()
        $null = $attempt.Process.WaitForExit(5000)
        if ($attempt.Process.HasExited) {
            $remaining = $attempt.Process.StandardOutput.ReadToEnd()
            $errors = if ($attempt.Errors.IsCompleted) {$attempt.Errors.Result} else {'diagnostics-not-settled'}
            [IO.File]::WriteAllText((Join-Path $work ($attempt.Id+'.log')),$remaining+$errors)
            $attempt.Process.Dispose()
        }
    }
    $json = $report | ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText((Join-Path $work 'result.json'),$json)
    Write-Host $json
}
