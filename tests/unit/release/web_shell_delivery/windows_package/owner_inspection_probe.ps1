#Requires -Version 5.1
# Read-only installer/ordinary-owner integration; no application replacement.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_WINDOWS_OWNER_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the explicitly enabled disposable Windows CI runner.'
}
$work = Join-Path $env:RUNNER_TEMP ('brane-owner-inspection-' + [Guid]::NewGuid().ToString('N'))
$shared = Join-Path $env:ProgramFiles ('BranespaceInspectionRnD-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work
$account = $null
$children = New-Object Collections.Generic.List[object]
$result = [ordered]@{qualified=$false; passed=$false; stage='compile'; checks=@()}
function Record([string]$name) {
    $script:result.stage = $name
    $script:result.checks += $name
    Write-Host $name
}
function Seal([string]$path, [bool]$directory) {
    $type = if ($directory) {'System.Security.AccessControl.DirectorySecurity'} else {'System.Security.AccessControl.FileSecurity'}
    $acl = New-Object $type
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
    foreach ($value in @('S-1-5-32-544','S-1-5-18','S-1-5-32-545')) {
        $sid = New-Object Security.Principal.SecurityIdentifier($value)
        $rights = if ($value -ceq 'S-1-5-32-545') {[Security.AccessControl.FileSystemRights]::ReadAndExecute} else {[Security.AccessControl.FileSystemRights]::FullControl}
        $null = $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($sid,$rights,[Security.AccessControl.AccessControlType]::Allow)))
    }
    if ($directory) { [IO.Directory]::SetAccessControl($path,$acl) } else { [IO.File]::SetAccessControl($path,$acl) }
}
function StartChild([string]$exe, [string]$arguments, [bool]$ordinary, [string]$role) {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $exe; $start.Arguments = $arguments
    $start.WorkingDirectory = [Environment]::SystemDirectory
    $start.EnvironmentVariables.Clear()
    $start.EnvironmentVariables['SYSTEMROOT'] = [IO.Directory]::GetParent([Environment]::SystemDirectory).FullName
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
    $start.RedirectStandardInput = $true
    if ($ordinary) {
        $start.Domain = '.'; $start.UserName = $account.Name
        $start.Password = $account.Password; $start.LoadUserProfile = $true
    }
    $priorEncoding = [Console]::InputEncoding
    try {
        [Console]::InputEncoding = [Text.UTF8Encoding]::new($false, $true)
        $process = [Diagnostics.Process]::Start($start)
    } finally { [Console]::InputEncoding = $priorEncoding }
    $child = [pscustomobject]@{Process=$process; Errors=$process.StandardError.ReadToEndAsync(); Closed=$false; Role=$role}
    $children.Add($child)
    return $child
}
function Line($child, [string]$expected, [int]$timeout=30000) {
    $line = $child.Process.StandardOutput.ReadLineAsync()
    if (-not $line.Wait($timeout) -or $line.Result -cne $expected) {
        $text = if ($line.IsCompleted) {$line.Result} else {'deadline'}
        throw ('Fixture {0} expected {1}, got {2}' -f $child.Role,$expected,$text)
    }
}
function Send($child, $command) {
    $text = ($command | ConvertTo-Json -Compress) + "`n"
    $bytes = [Text.Encoding]::ASCII.GetBytes($text)
    $child.Process.StandardInput.BaseStream.Write($bytes,0,$bytes.Length)
    $child.Process.StandardInput.BaseStream.Flush()
}
function Finished($child) {
    if (-not $child.Process.WaitForExit(10000)) { throw ('Fixture deadline: '+$child.Role) }
    $output = $child.Process.StandardOutput.ReadToEnd()
    if (-not $child.Errors.Wait(2000)) { throw 'Fixture diagnostics did not settle.' }
    $code = $child.Process.ExitCode
    [IO.File]::WriteAllText((Join-Path $work ($child.Process.Id.ToString()+'.log')), $output+$child.Errors.Result)
    $child.Process.Dispose(); $child.Closed = $true
    if ($code -ne 0) { throw ('Fixture {0}: exit={1}; output={2}; errors={3}' -f $child.Role,$code,$output,$child.Errors.Result) }
}
function ProbeInteractiveInspection {
    # Feasibility only: use the OS's existing interactive token, never the
    # password used to create the disposable account in the surrounding fixture.
    $id = [guid]::NewGuid().ToString()
    $taskName = 'ai.branespace.package-inspection-rnd.' + $id
    $scheduler = New-Object -ComObject 'Schedule.Service'
    $scheduler.Connect()
    $folder = $scheduler.GetFolder('\')
    $definition = $scheduler.NewTask(0)
    $definition.Principal.UserId = $account.Sid.Value
    $definition.Principal.LogonType = 3
    $definition.Principal.RunLevel = 0
    $definition.Settings.Enabled = $true
    $definition.Settings.Hidden = $true
    $definition.Settings.AllowDemandStart = $true
    $definition.Settings.DisallowStartIfOnBatteries = $false
    $definition.Settings.StopIfGoingOnBatteries = $false
    $definition.Settings.RunOnlyIfIdle = $false
    $definition.Settings.StartWhenAvailable = $false
    $definition.Settings.MultipleInstances = 2
    $definition.Settings.ExecutionTimeLimit = 'PT2M'
    $action = $definition.Actions.Create(0)
    $action.Path = Join-Path $bin 'Branespace.exe'
    $action.Arguments = '--branespace-package-inspect ' + $id
    $action.WorkingDirectory = $shared
    $task = $null
    $server = $null
    $observation = [ordered]@{logon_type=3;run_level=0;password_supplied=$false;verified=$false;task_removed=$false}
    try {
        $task = $folder.RegisterTaskDefinition($taskName,$definition,18,$account.Sid.Value,$null,3,'O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)')
        $security = [Security.AccessControl.RawSecurityDescriptor]::new($task.GetSecurityDescriptor(5))
        if ($security.Owner.Value -cne 'S-1-5-32-544' -or
            -not $security.ControlFlags.HasFlag([Security.AccessControl.ControlFlags]::DiscretionaryAclProtected) -or
            $security.DiscretionaryAcl.Count -ne 2) { throw 'Unexpected temporary task security.' }
        $observed = @{}
        foreach ($ace in $security.DiscretionaryAcl) {
            $sid = $ace.SecurityIdentifier.Value
            if ($ace -isnot [Security.AccessControl.CommonAce] -or $ace.AceFlags -ne 0 -or
                $ace.AceQualifier -ne [Security.AccessControl.AceQualifier]::AccessAllowed -or
                $ace.AccessMask -ne 2032127 -or $sid -notin @('S-1-5-32-544','S-1-5-18') -or
                $observed.ContainsKey($sid)) { throw 'Unexpected temporary task access.' }
            $observed[$sid] = $true
        }
        $server = StartChild $probe ('serve "{0}" {1} {2} valid' -f $shared,$account.Sid.Value,$id) $false 'installer-interactive-token'
        Line $server 'ready'
        try { $null = $task.Run($null); $observation['run_hresult'] = 0 } catch {
            $cause = $_.Exception
            while ($null -ne $cause.InnerException) { $cause = $cause.InnerException }
            $observation['run_hresult'] = $cause.HResult
        }
        if (-not $server.Process.WaitForExit(15000)) { throw 'Interactive inspection exceeded its bounded wait.' }
        $response = $server.Process.StandardOutput.ReadToEnd().Trim()
        if (-not $server.Errors.Wait(2000)) { throw 'Interactive inspection output did not settle.' }
        $observation['server_exit'] = $server.Process.ExitCode
        $observation['task_state'] = $task.State
        $observation['last_task_result'] = $task.LastTaskResult
        $observation.verified = $server.Process.ExitCode -eq 0 -and $response -ceq 'verified-public-request-only'
        if ($response -and -not $observation.verified) { throw 'Unexpected inspection response.' }
        $server.Process.Dispose(); $server.Closed = $true
    } finally {
        if ($null -ne $task) {
            # Only this data-free, freshly registered inspection task is ours.
            # Stopping a read-only fixture is not product update readiness.
            $task.Stop(0)
            $folder.DeleteTask($taskName,0)
            $observation.task_removed = $true
        }
        $result['interactive_token_probe'] = $observation
        Write-Host ($observation | ConvertTo-Json -Compress)
    }
    Record $(if ($observation.verified) {'scheduler-launched-native-owner-without-password'} else {'interactive-token-unavailable-no-inspection-or-file-change'})
}

try {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $vs) { throw 'A native C compiler is required.' }
    $developer = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
    $custody = (Resolve-Path './tools/web_shell/windows/custody').Path
    $launchers = (Resolve-Path './tools/web_shell/windows/launchers').Path
    $fixtures = (Resolve-Path './tests/unit/release/web_shell_delivery/windows_package').Path
    $build = Join-Path $work 'build.cmd'
    $commands = @(
        '@echo off',
        ('call "{0}" -no_logo -arch=amd64 -host_arch=amd64' -f $developer),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /wd4996 /DUNICODE /D_UNICODE /I"{0}" /I"{1}" "{1}\Branespace.c" "{0}\consumer_command.c" "{0}\consumer_registry.c" "{0}\consumer_record.c" "{0}\application_lease.c" "{0}\application_files.c" "{0}\owner_channel.c" "{0}\owner_command.c" advapi32.lib shell32.lib user32.lib bcrypt.lib /Fe:"{2}\Branespace.exe" /Fo:"{2}\\" /link /SUBSYSTEM:WINDOWS' -f $custody,$launchers,$work),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /I"{0}" "{0}\owner_channel.c" "{0}\application_files.c" "{0}\consumer_registry.c" "{0}\consumer_record.c" "{1}\owner_inspection_probe.c" advapi32.lib bcrypt.lib /Fe:"{2}\OwnerInspectionProbe.exe" /Fo:"{2}\\"' -f $custody,$fixtures,$work),
        'exit /b %errorlevel%'
    ) -join "`r`n"
    [IO.File]::WriteAllText($build,$commands,[Text.ASCIIEncoding]::new())
    & $env:ComSpec /d /c $build
    if ($LASTEXITCODE -ne 0) { throw 'Native inspection compilation failed.' }
    $bin = Join-Path $shared 'bin'
    $runtime = Join-Path $shared 'runtime'
    $null = New-Item -ItemType Directory -Path $bin,$runtime
    Copy-Item -LiteralPath (Join-Path $work 'Branespace.exe') -Destination (Join-Path $bin 'Branespace.exe')
    Copy-Item -LiteralPath (Join-Path $work 'OwnerInspectionProbe.exe') -Destination (Join-Path $bin 'BranespaceService.exe')
    Copy-Item -LiteralPath (Join-Path $fixtures 'owner_inspection_client.py') -Destination (Join-Path $bin 'client.py')
    $probe = Join-Path $work 'OwnerInspectionProbe.exe'
    # Synthetic R&D runtime: real host Python, explicit trusted source paths.
    # The service entry above is inert and is never started by this rehearsal.
    foreach ($file in Get-ChildItem -LiteralPath $env:pythonLocation -File) {
        if ($file.Name -match '^(python\.exe|python3(?:14)?\.dll|vcruntime140.*\.dll)$') {
            Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $runtime $file.Name)
        }
    }
    $pth = @((Join-Path $env:pythonLocation 'Lib'),(Join-Path $env:pythonLocation 'DLLs'),(Get-Location).Path) -join "`r`n"
    [IO.File]::WriteAllText((Join-Path $runtime 'python314._pth'),$pth+"`r`n",[Text.UTF8Encoding]::new($false))
    foreach ($file in Get-ChildItem -LiteralPath $shared -File -Recurse) { Seal $file.FullName $false }
    Seal $bin $true; Seal $runtime $true; Seal $shared $true
    & $probe initialize $shared
    if ($LASTEXITCODE -ne 0) { throw 'Shared registration setup failed.' }
    $name = 'brn' + [guid]::NewGuid().ToString('N').Substring(0,12)
    $random = New-Object byte[] 32
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($random) } finally { $generator.Dispose() }
    $password = ConvertTo-SecureString ('Aa1!'+[Convert]::ToBase64String($random)) -AsPlainText -Force
    $user = New-LocalUser -Name $name -Password $password -AccountNeverExpires -PasswordNeverExpires -Description 'Disposable Branespace read-only inspection'
    $account = @{Name=$name; Sid=$user.SID; Password=$password}
    Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user
    $arguments = '-I -S -B "{0}" "{1}" "{2}"' -f (Join-Path $bin 'client.py'),(Get-Location).Path,$shared
    $client = StartChild (Join-Path $env:pythonLocation 'python.exe') $arguments $true 'ordinary-owner'
    Line $client 'ready'
    Record 'ordinary-owner-published-real-private-selection-and-task'
    ProbeInteractiveInspection
    foreach ($scenario in @('valid','changed','malformed','oversized-output')) {
        if ($scenario -ceq 'oversized-output') {
            Copy-Item -LiteralPath (Join-Path $runtime 'python.exe') -Destination (Join-Path $work 'retained-python.exe')
            Copy-Item -LiteralPath $probe -Destination (Join-Path $runtime 'python.exe') -Force
            Seal (Join-Path $runtime 'python.exe') $false
        }
        $id = [guid]::NewGuid().ToString()
        $server = StartChild $probe ('serve "{0}" {1} {2} {3}' -f $shared,$account.Sid.Value,$id,$scenario) $false ('installer-'+$scenario)
        Line $server 'ready'
        Send $client @{operation='inspect';scenario=$scenario;id=$id}
        Line $client 'checked' 45000
        Line $server $(if ($scenario -ceq 'valid') {'verified-public-request-only'} else {'closed-failure-no-private-output'})
        Finished $server
        Record ('actual-native-inspection-'+$scenario)
    }
    Send $client @{operation='finish'}
    Line $client 'ordinary-owner-cleanup-complete'
    Finished $client
    Record 'private-task-and-public-registration-removed-without-runtime-or-database'
    $result.passed = $true
} catch {
    $result.error = $_.Exception.ToString()
    throw
} finally {
    foreach ($child in $children) {
        if (-not $child.Closed) {
            if (-not $child.Process.HasExited) { $child.Process.Kill(); $null=$child.Process.WaitForExit(5000) }
            if ($child.Errors.Wait(2000)) { Write-Host $child.Errors.Result }
            Write-Host ('unfinished-fixture role={0} exit={1}' -f $child.Role,$child.Process.ExitCode)
            Write-Host $child.Process.StandardOutput.ReadToEnd()
            $child.Process.Dispose()
        }
    }
    if ($null -ne $account) {
        $actual = Get-LocalUser -SID $account.Sid -ErrorAction SilentlyContinue
        if ($null -ne $actual -and $actual.Name -ceq $account.Name) { Remove-LocalUser -SID $account.Sid }
        $account.Password.Dispose()
    }
    if ([IO.Directory]::Exists($shared)) { Remove-Item -LiteralPath $shared -Recurse -Force }
    $report = $result | ConvertTo-Json -Depth 4
    $report | Set-Content -LiteralPath (Join-Path $work 'result.json')
    Write-Host $report
}
