#Requires -Version 5.1
# Exercise native pre-Python custody only in an explicitly disposable hosted VM.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_WINDOWS_GATE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the explicitly enabled disposable Windows CI runner.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$userSid = $identity.User
$identity.Dispose()
$work = Join-Path $env:RUNNER_TEMP ('brane-lease-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work
$shared = Join-Path $env:ProgramFiles ('BranespaceLeaseRnD-' + [Guid]::NewGuid().ToString('N'))
$sharedService = $shared + '-service'
$result = [ordered]@{qualified=$false; passed=$false; stage='compile'; checks=@()}
$process = $null
$eventName = 'Local\BranespaceLease-' + [Guid]::NewGuid().ToString('N')
$stopEvent = New-Object Threading.EventWaitHandle($false, [Threading.EventResetMode]::ManualReset, $eventName)
$duplicate = [IntPtr]::Zero
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class BranespaceLeaseTestNative {
    [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] public static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError=true)] public static extern bool DuplicateHandle(IntPtr sourceProcess, IntPtr source, IntPtr targetProcess, out IntPtr target, uint access, bool inherit, uint options);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)] public static extern uint GetShortPathName(string path, StringBuilder output, uint capacity);
}
'@
$guardProcess = $null
$consumerHold = $null
$consumerAccounts = @()
$guardShared = Join-Path $env:ProgramFiles ('Branespace guard fixture ' + [guid]::NewGuid().ToString('N'))
$guardMarker = Join-Path $env:ProgramFiles ('.' + [IO.Path]::GetFileName($guardShared) + '.branespace-update-pending')
$consumerRegistry = Join-Path $env:ProgramFiles ('.' + [IO.Path]::GetFileName($guardShared) + '.branespace-consumers')
$guardRetained = $guardShared + '.retained'
$guardAlias = $guardShared + '.junction'
function Record([string]$check) {
    $script:result.stage = $check
    $script:result.checks += $check
    Write-Host $check
}
function SetFixtureAccess([string]$path, [bool]$isShared, [bool]$directory) {
    $type = if ($directory) {'System.Security.AccessControl.DirectorySecurity'} else {'System.Security.AccessControl.FileSecurity'}
    $acl = New-Object $type
    $acl.SetAccessRuleProtection($true, $false)
    $admin = New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')
    $owner = if ($isShared) {$admin} else {$userSid}
    $acl.SetOwner($owner)
    $sids = if ($isShared) {@('S-1-5-32-544','S-1-5-18','S-1-5-32-545')} else {@($userSid.Value,'S-1-5-32-544')}
    foreach ($value in $sids) {
        $sid = New-Object Security.Principal.SecurityIdentifier($value)
        $rights = if ($value -ceq 'S-1-5-32-545') {[Security.AccessControl.FileSystemRights]::ReadAndExecute} else {[Security.AccessControl.FileSystemRights]::FullControl}
        $rule = New-Object Security.AccessControl.FileSystemAccessRule($sid, $rights, [Security.AccessControl.AccessControlType]::Allow)
        $null = $acl.AddAccessRule($rule)
    }
    if ($directory) { [IO.Directory]::SetAccessControl($path, $acl) } else { [IO.File]::SetAccessControl($path, $acl) }
}
function NewFixture([string]$path, [bool]$isShared, [bool]$service=$false) {
    $bin = Join-Path $path 'bin'
    $null = New-Item -ItemType Directory -Path $bin
    $exe = Join-Path $bin 'BranespaceService.exe'
    $sourceImage = Join-Path $(if ($service) {$bundle} else {$work}) 'BranespaceService.exe'
    Copy-Item -LiteralPath $sourceImage -Destination $exe
    if ($service) {
        $runtime = Join-Path $path 'runtime'
        $null = New-Item -ItemType Directory -Path $runtime
        $pythonImage = Join-Path $runtime 'python.exe'
        Copy-Item -LiteralPath (Join-Path $bundle 'QuietProbe.exe') -Destination $pythonImage
        SetFixtureAccess $pythonImage $isShared $false
        SetFixtureAccess $runtime $isShared $true
    }
    # Seal descendants first; removing inherited grants on a parent must not
    # leave an as-yet-unprotected child with an empty DACL before we open it.
    SetFixtureAccess $exe $isShared $false
    SetFixtureAccess $bin $isShared $true
    SetFixtureAccess $path $isShared $true
    return $exe
}
function ReadGuardRequest {
    # The read handle must permit the existing installer's write access. Its
    # own share-read-only handle still excludes every competing writer.
    $stream = [IO.File]::Open($guardMarker, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $reader = New-Object IO.StreamReader($stream)
        try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
    } finally { $stream.Dispose() }
}
function RunConsumer([string]$operation, [string]$expected, [int]$account=-1, [string]$extra='', [bool]$native=$false, [string]$payload='') {
    $prefix = Join-Path $work ('consumer-' + [guid]::NewGuid().ToString('N'))
    $arguments = if ($native) {'--branespace-package-consumers ' + $operation} else {'{0} "{1}"' -f $operation,$guardShared}
    if ($extra) { $arguments += ' "' + $extra + '"' }
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = if ($native) {$guardGui} else {$consumerExe}
    $start.Arguments = $arguments
    $start.RedirectStandardInput = $native
    $start.WorkingDirectory = [Environment]::SystemDirectory
    $start.EnvironmentVariables.Clear()
    $start.EnvironmentVariables['SYSTEMROOT'] = [IO.Directory]::GetParent([Environment]::SystemDirectory).FullName
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
    if ($account -ge 0) {
        $start.Domain = '.'; $start.UserName = $consumerAccounts[$account].Name
        $start.Password = $consumerAccounts[$account].Credential.Password
        $start.LoadUserProfile = $true
    }
    # Framework Process constructs and immediately flushes its stdin writer
    # using Console.InputEncoding. PowerShell 5.1 can supply UTF-8 with a BOM,
    # which would add bytes even to an empty request. This is a byte protocol.
    $inputEncoding = [Console]::InputEncoding
    try {
        if ($native) { [Console]::InputEncoding = [Text.UTF8Encoding]::new($false, $true) }
        $child = [Diagnostics.Process]::Start($start)
    } finally { if ($native) { [Console]::InputEncoding = $inputEncoding } }
    if ($native) {
        $bytes = [Text.Encoding]::UTF8.GetBytes($payload)
        $child.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
        $child.StandardInput.BaseStream.Close()
    }
    $readOutput = $child.StandardOutput.ReadToEndAsync()
    $readError = $child.StandardError.ReadToEndAsync()
    try {
        if (-not $child.WaitForExit(20000)) { $child.Kill(); $null = $child.WaitForExit(5000); throw 'Disposable inventory actor timed out.' }
        if (-not $readOutput.Wait(2000) -or -not $readError.Wait(2000)) { throw 'Inventory actor output did not settle.' }
        $output = $readOutput.Result.Trim(); $errors = $readError.Result
        [IO.File]::WriteAllText($prefix+'.out', $output)
        [IO.File]::WriteAllText($prefix+'.err', $errors)
        if ($child.ExitCode -ne 0 -or $output -cnotmatch $expected) {
            throw ('Inventory {0} actor {1}: exit={2}; reply={3}; diagnostics={4}' -f $operation,$account,$child.ExitCode,$output,$errors)
        }
        return $output
    } finally { $child.Dispose() }
}
function StartGuard([string]$application, [string]$intent, [string]$mode='begin') {
    $null = $stopEvent.Reset()
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = Join-Path $work 'GuardProbe.exe'
    $start.Arguments = '{0} "{1}" "{2}" "{3}"' -f $mode,$application,$intent,$eventName
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.RedirectStandardInput = $true
    # Match the existing framed callers: Framework Process uses the console
    # encoding for its input writer, which must not prefix commands with a BOM.
    $inputEncoding = [Console]::InputEncoding
    try {
        [Console]::InputEncoding = [Text.UTF8Encoding]::new($false, $true)
        $script:guardProcess = [Diagnostics.Process]::Start($start)
    } finally { [Console]::InputEncoding = $inputEncoding }
}
function GuardLine([string]$expected) {
    $line = $guardProcess.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(10000) -or $line.Result -cne $expected) {
        if (-not $guardProcess.HasExited) { $guardProcess.Kill(); $null = $guardProcess.WaitForExit(5000) }
        throw ('Guard expected {0}, exited {1}; {2}' -f $expected,$guardProcess.ExitCode,$guardProcess.StandardError.ReadToEnd())
    }
}
function GuardHeld { GuardLine 'held' }
function GuardExit([int]$expected) {
    if (-not $guardProcess.WaitForExit(5000) -or $guardProcess.ExitCode -ne $expected) {
        if (-not $guardProcess.HasExited) { $guardProcess.Kill(); $null = $guardProcess.WaitForExit(5000) }
        throw ('Guard exited {0}, expected {1}; {2}' -f $guardProcess.ExitCode,$expected,$guardProcess.StandardError.ReadToEnd())
    }
    $guardProcess.Dispose()
    $script:guardProcess = $null
}
function StartFixture([string]$exe, [bool]$hold=$false, [string]$arguments='') {
    $null = $stopEvent.Reset()
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $exe
    $start.WorkingDirectory = $work
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.Arguments = if ($hold) { '--hold ' + $eventName } else { $arguments }
    $script:process = [Diagnostics.Process]::Start($start)
}
function ExpectExit([int]$expected) {
    if (-not $process.WaitForExit(10000)) { throw 'Disposable native lease probe timed out.' }
    if ($process.ExitCode -ne $expected) { throw ("Lease exit {0}, expected {1}; {2}" -f $process.ExitCode,$expected,$process.StandardError.ReadToEnd()) }
    $process.Dispose()
    $script:process = $null
}
function RejectWrite([string]$exe) {
    $handle = $null
    try { $handle = [IO.File]::Open($exe, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::Read) }
    catch {
        $errorCode = $_.Exception.GetBaseException().HResult -band 65535
        if ($errorCode -notin @(5,32)) { throw }
        return
    } finally { if ($null -ne $handle) {$handle.Dispose()} }
    throw 'Installer write custody was available while the image lease remained held.'
}
try {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $installation = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $installation -or $installation -is [array]) { throw 'A single native compiler installation is required.' }
    $vcvars = Join-Path $installation 'VC\Auxiliary\Build\vcvars64.bat'
    $source = (Resolve-Path 'tools/web_shell/windows/launchers').Path
    $custody = (Resolve-Path 'tools/web_shell/windows/custody').Path
    $probe = (Resolve-Path 'tests/unit/release/web_shell_delivery/windows/application_lease_probe.c').Path
    $compile = Join-Path $work 'compile.cmd'
    $bundle = Join-Path $work 'launchers'
    $null = New-Item -ItemType Directory -Path $bundle
    $tests = (Resolve-Path 'tests/unit/release/web_shell_delivery/windows').Path
    # Existing launchers use checked standard C copies; only their MSVC CRT
    # deprecation warning is suppressed, not compiler diagnostics in general.
    $commands = @(
        ('@call "{0}" >nul' -f $vcvars),
        ('@set "BRANESPACE_CUSTODY_SOURCE={0}"' -f $custody),
        ('@cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_LEASE_TEST_TRACE /I"{0}" /I"%BRANESPACE_CUSTODY_SOURCE%" "{1}" "%BRANESPACE_CUSTODY_SOURCE%\application_lease.c" "%BRANESPACE_CUSTODY_SOURCE%\application_files.c" advapi32.lib /Fe:"{2}\BranespaceService.exe" /Fo:"{2}\\"' -f $source,$probe,$work),
        ('@cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_LEASE_TEST_TRACE /DBRANESPACE_WINDOWS_INSTALLER /I"{0}" /I"%BRANESPACE_CUSTODY_SOURCE%" "{1}\application_guard_probe.c" "%BRANESPACE_CUSTODY_SOURCE%\application_lease.c" "%BRANESPACE_CUSTODY_SOURCE%\application_files.c" advapi32.lib /Fe:"{2}\GuardProbe.exe" /Fo:"{2}\\"' -f $source,$tests,$work),
        ('@cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_LEASE_TEST_TRACE /DBRANESPACE_WINDOWS_INSTALLER /I"%BRANESPACE_CUSTODY_SOURCE%" "{0}\consumer_registry_probe.c" "%BRANESPACE_CUSTODY_SOURCE%\application_lease.c" "%BRANESPACE_CUSTODY_SOURCE%\consumer_registry.c" "%BRANESPACE_CUSTODY_SOURCE%\consumer_record.c" "%BRANESPACE_CUSTODY_SOURCE%\application_files.c" advapi32.lib bcrypt.lib /Fe:"{1}\ConsumerProbe.exe" /Fo:"{1}\\"' -f $tests,$work),
        ('@rc /nologo /i"{0}" /fo"{1}\service.res" "{0}\BranespaceService.rc"' -f $source,$bundle),
        ('@cl /nologo /std:c11 /W4 /WX /wd4996 /DUNICODE /D_UNICODE /I"{0}" /I"%BRANESPACE_CUSTODY_SOURCE%" "{0}\BranespaceService.c" "%BRANESPACE_CUSTODY_SOURCE%\application_lease.c" "%BRANESPACE_CUSTODY_SOURCE%\application_files.c" "{1}\service.res" advapi32.lib shell32.lib /Fe:"{1}\BranespaceService.exe" /Fo:"{1}\\" /link /SUBSYSTEM:WINDOWS' -f $source,$bundle),
        ('@rc /nologo /i"{0}" /fo"{1}\desktop.res" "{0}\Branespace.rc"' -f $source,$bundle),
        ('@cl /nologo /std:c11 /W4 /WX /wd4996 /DUNICODE /D_UNICODE /I"{0}" /I"%BRANESPACE_CUSTODY_SOURCE%" "{0}\Branespace.c" "%BRANESPACE_CUSTODY_SOURCE%\consumer_command.c" "%BRANESPACE_CUSTODY_SOURCE%\owner_channel.c" "%BRANESPACE_CUSTODY_SOURCE%\owner_command.c" "%BRANESPACE_CUSTODY_SOURCE%\consumer_registry.c" "%BRANESPACE_CUSTODY_SOURCE%\consumer_record.c" "%BRANESPACE_CUSTODY_SOURCE%\application_lease.c" "%BRANESPACE_CUSTODY_SOURCE%\application_files.c" "{1}\desktop.res" advapi32.lib shell32.lib user32.lib bcrypt.lib /Fe:"{1}\Branespace.exe" /Fo:"{1}\\" /link /SUBSYSTEM:WINDOWS' -f $source,$bundle),
        ('@cl /nologo /std:c11 /W4 /WX /wd4996 /DUNICODE /D_UNICODE /I"{0}" /I"%BRANESPACE_CUSTODY_SOURCE%" "{1}\quiet_probe.c" user32.lib /Fe:"{2}\QuietProbe.exe" /Fo:"{2}\\"' -f $source,$tests,$bundle),
        ('@cl /nologo /std:c11 /W4 /WX /wd4996 /DUNICODE /D_UNICODE /I"{0}" /I"%BRANESPACE_CUSTODY_SOURCE%" "{1}\quiet_arguments.c" shell32.lib /Fe:"{2}\QuietArguments.exe" /Fo:"{2}\\"' -f $source,$tests,$bundle)
    )
    [IO.File]::WriteAllText($compile, (($commands | ForEach-Object {$_ + "`r`n@if errorlevel 1 exit /b 1`r`n"}) -join ''))
    & $env:ComSpec /d /c $compile
    if ($LASTEXITCODE -ne 0) { throw 'Native fixture compilation failed.' }
    $result.stage = 'private-native-entry'
    $privateApp = Join-Path $work 'Personal Application'
    $privateExe = NewFixture $privateApp $false
    StartFixture $privateExe
    ExpectExit 0
    Record 'protected-personal-entry-acquires-native-custody'

    $marker = Join-Path $work '.Personal Application.branespace-update-pending'
    [IO.File]::WriteAllText($marker, 'retained interrupted update')
    StartFixture $privateExe
    ExpectExit 75
    Record 'pending-update-blocks-native-entry-before-python'
    $short = New-Object Text.StringBuilder(32768)
    $size = [BranespaceLeaseTestNative]::GetShortPathName($privateExe, $short, 32768)
    if (-not $size -or $size -ge 32768) { throw 'Native short-path lookup failed.' }
    StartFixture $short.ToString()
    ExpectExit 75
    Record 'same-pending-hold-applies-through-native-path-alias'
    Remove-Item -LiteralPath $marker
    $null = New-Item -ItemType Directory -Path $marker
    StartFixture $privateExe
    ExpectExit 75
    Remove-Item -LiteralPath $marker
    Record 'pending-directory-is-a-hold-not-runtime-repair'

    StartFixture $privateExe $true
    $line = $process.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(10000) -or $line.Result -notmatch '^ready ([0-9]+)$') { throw 'Native fixture did not retain its lease.' }
    $lease = [IntPtr]([long]$Matches[1])
    RejectWrite $privateExe
    $owner = [BranespaceLeaseTestNative]::OpenProcess(0x40, $false, [uint32]$process.Id)
    if ($owner -eq [IntPtr]::Zero) { throw 'Could not inspect this owned fixture process.' }
    try {
        if (-not [BranespaceLeaseTestNative]::DuplicateHandle($owner, $lease, [BranespaceLeaseTestNative]::GetCurrentProcess(), [ref]$duplicate, 0, $false, 2)) { throw 'Could not retain the exact fixture lease.' }
    } finally { $null = [BranespaceLeaseTestNative]::CloseHandle($owner) }
    $null = $stopEvent.Set()
    ExpectExit 0
    RejectWrite $privateExe
    Record 'exact-file-lease-excludes-write-after-launcher-exit'
    $null = [BranespaceLeaseTestNative]::CloseHandle($duplicate)
    $duplicate = [IntPtr]::Zero
    $write = [IO.File]::Open($privateExe, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::Read)
    $write.Dispose()
    Record 'released-lease-permits-installer-write-custody'

    Set-Content -LiteralPath $privateExe -Stream extra -Value 'fixture'
    StartFixture $privateExe
    ExpectExit 71
    Remove-Item -LiteralPath $privateExe -Stream extra
    Record 'named-stream-on-native-entry-rejected'
    $alias = Join-Path $work 'hard-link.exe'
    $null = New-Item -ItemType HardLink -Path $alias -Target $privateExe
    StartFixture $privateExe
    ExpectExit 71
    Remove-Item -LiteralPath $alias
    Record 'hard-linked-native-entry-rejected'

    $junction = Join-Path $work 'Application junction'
    $null = New-Item -ItemType Junction -Path $junction -Target $privateApp
    try {
        StartFixture (Join-Path $junction 'bin\BranespaceService.exe')
        ExpectExit 71
    } finally { [IO.Directory]::Delete($junction) }
    Record 'reparse-ancestor-rejected-before-python'

    $unsafeParent = Join-Path $work 'Unsafe parent'
    $unsafeApp = Join-Path $unsafeParent 'Shared application'
    $unsafeExe = NewFixture $unsafeApp $true
    SetFixtureAccess $unsafeParent $false $true
    StartFixture $unsafeExe
    ExpectExit 71
    Record 'shared-application-below-ordinary-owner-rejected'

    $result.stage = 'shared-native-entry'
    $sharedExe = NewFixture $shared $true
    StartFixture $sharedExe
    ExpectExit 0
    Record 'protected-program-files-entry-acquires-native-custody'
    $sharedMarker = Join-Path $env:ProgramFiles ('.' + [IO.Path]::GetFileName($shared) + '.branespace-update-pending')
    [IO.File]::WriteAllText($sharedMarker, 'retained interrupted update')
    try {
        StartFixture $sharedExe
        ExpectExit 75
        $size = [BranespaceLeaseTestNative]::GetShortPathName($sharedExe, $short, 32768)
        if (-not $size -or $size -ge 32768 -or $short.ToString() -ieq $sharedExe) { throw 'The shared fixture needs a real DOS short alias.' }
        StartFixture $short.ToString()
        ExpectExit 75
        Record 'shared-pending-hold-survives-a-distinct-dos-short-alias'
    } finally { Remove-Item -LiteralPath $sharedMarker }
    Record 'shared-pending-update-blocks-native-entry'
    $acl = [IO.File]::GetAccessControl($sharedExe)
    $rule = New-Object Security.AccessControl.FileSystemAccessRule('BUILTIN\Users', 'Modify', 'Allow')
    $null = $acl.AddAccessRule($rule)
    [IO.File]::SetAccessControl($sharedExe, $acl)
    StartFixture $sharedExe
    ExpectExit 71
    Record 'ordinary-user-writable-shared-entry-rejected'
    SetFixtureAccess $sharedExe $true $false
    StartFixture $sharedExe
    ExpectExit 0
    Record 'fresh-native-start-succeeds-after-fixture-restoration'

    $result.stage = 'actual-shared-service-entry'
    $serviceExe = NewFixture $sharedService $true $true
    $size = [BranespaceLeaseTestNative]::GetShortPathName($serviceExe, $short, 32768)
    if (-not $size -or $size -ge 32768 -or $short.ToString() -ieq $serviceExe) { throw 'The service fixture needs a real DOS short alias.' }
    $serviceShort = $short.ToString()
    $reportPath = Join-Path $work 'shared-service-child.json'
    $serviceArgs = '--home "' + $reportPath + '"'
    StartFixture $serviceShort $false $serviceArgs
    ExpectExit 42
    $facts = [IO.File]::ReadAllText($reportPath) | ConvertFrom-Json
    if (-not $facts.arguments_exact -or $facts.console_attached -or -not $facts.in_job -or -not $facts.application_lease) { throw 'The actual shared service entry did not preserve its child contract.' }
    Remove-Item -LiteralPath $reportPath
    Record 'actual-shared-service-starts-quietly-through-distinct-short-alias'
    $sharedMarker = Join-Path $env:ProgramFiles ('.' + [IO.Path]::GetFileName($sharedService) + '.branespace-update-pending')
    [IO.File]::WriteAllText($sharedMarker, 'retained interrupted update')
    try {
        foreach ($entry in @($serviceExe, $serviceShort)) {
            StartFixture $entry $false $serviceArgs
            ExpectExit 75
            if ([IO.File]::Exists($reportPath)) { throw 'The held service entry started its interpreter.' }
        }
    } finally { Remove-Item -LiteralPath $sharedMarker }
    Record 'actual-shared-service-hold-blocks-long-and-short-entry-before-child'

    $result.stage = 'installer-native-application-hold'
    # Initial installation reserves the absent target before publishing files.
    StartGuard $guardShared 'initial-request' 'initial'
    GuardHeld
    if ([IO.Directory]::Exists($guardShared) -or (ReadGuardRequest) -cne 'initial-request') { throw 'Initial custody created an application or changed its request.' }
    $null = $stopEvent.Set()
    GuardExit 0
    StartGuard $guardShared 'initial-request' 'initial'
    GuardExit 76
    StartGuard $guardShared 'initial-request' 'resume'
    GuardHeld
    $null = $stopEvent.Set()
    GuardExit 0
    Record 'initial-hold-precedes-publication-and-survives-an-absent-target'
    $guardExe = NewFixture $guardShared $true
    $guardGui = Join-Path $guardShared 'bin\Branespace.exe'
    Copy-Item -LiteralPath $guardExe -Destination $guardGui
    SetFixtureAccess $guardGui $true $false
    $beforeGuardHash = (Get-FileHash -LiteralPath $guardExe -Algorithm SHA256).Hash
    StartGuard $guardShared 'initial-request' 'initial'
    GuardExit 71
    StartFixture $guardExe
    ExpectExit 75
    StartGuard $guardShared 'initial-request' 'resume'
    GuardHeld
    $null = $stopEvent.Set()
    GuardExit 0
    Record 'published-entry-remains-blocked-until-installer-verifies-completion'
    # Disposable fixture cleanup only. There is no product completion/clear API.
    if ((ReadGuardRequest) -cne 'initial-request') { throw 'Initial recovery changed the record.' }
    Remove-Item -LiteralPath $guardMarker
    StartFixture $guardExe $true
    $line = $process.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(5000) -or $line.Result -notmatch '^ready ') { throw 'The running guard fixture did not start.' }
    StartGuard $guardShared 'exact-request-A'
    GuardExit 75
    if ([IO.File]::Exists($guardMarker)) { throw 'Busy admission left a new pending marker.' }
    $null = $stopEvent.Set()
    ExpectExit 0
    Record 'busy-native-application-postpones-before-pending-record'

    # Reserve before old-image exit; no write custody is claimed by publication.
    foreach ($earlyClaim in @($true,$false)) {
        StartFixture $guardExe $true
        $line = $process.StandardOutput.ReadLineAsync()
        if (-not $line.Wait(5000) -or $line.Result -notmatch '^ready ') { throw 'Reservation fixture did not start.' }
        StartGuard $guardShared 'reserved-request' 'reserve'
        GuardHeld
        if ($process.HasExited -or (ReadGuardRequest) -cne 'reserved-request') { throw 'Reservation disrupted the old process or changed intent.' }
        $running = $process
        $process = $null
        try { StartFixture $guardExe; ExpectExit 75 } finally { $process = $running }
        $firstGuard = $guardProcess
        $guardProcess = $null
        try { StartGuard $guardShared 'reserved-request' 'resume'; GuardExit 75 } finally { $guardProcess = $firstGuard }
        if ($earlyClaim) {
            $guardProcess.StandardInput.WriteLine('claim')
            GuardLine 'claim=75'
            $guardProcess.StandardInput.WriteLine('claim')
            GuardLine 'claim=71'
            $guardProcess.StandardInput.WriteLine('close')
            GuardExit 0
            if ($process.HasExited -or (ReadGuardRequest) -cne 'reserved-request') { throw 'Busy claim released the hold or stopped the old process.' }
            $null = $stopEvent.Set(); ExpectExit 0
            StartGuard $guardShared 'reserved-request' 'resume'; GuardHeld
            $null = $stopEvent.Set(); GuardExit 0
            Record 'reserved-image-claim-is-one-shot-and-busy-preserves-the-hold'
        } else {
            $null = $stopEvent.Set(); ExpectExit 0
            $guardProcess.StandardInput.WriteLine('claim')
            GuardLine 'claim=0'
            foreach ($entry in @($guardExe,$guardGui)) { RejectWrite $entry }
            $guardProcess.StandardInput.WriteLine('claim')
            GuardLine 'claim=71'
            $guardProcess.StandardInput.WriteLine('close')
            GuardExit 0
            if ((ReadGuardRequest) -cne 'reserved-request') { throw 'Successful image claim erased the unfinished update.' }
            Record 'durable-reservation-blocks-starts-before-and-after-old-image-exit'
        }
        StartFixture $guardExe; ExpectExit 75
        Remove-Item -LiteralPath $guardMarker
    }
    StartGuard $guardShared 'interrupted-reservation' 'reserve'; GuardHeld
    $guardProcess.Kill(); $null = $guardProcess.WaitForExit(5000)
    $guardProcess.Dispose(); $guardProcess = $null
    StartFixture $guardExe; ExpectExit 75
    StartGuard $guardShared 'different-reservation' 'reserve'; GuardExit 76
    if ((ReadGuardRequest) -cne 'interrupted-reservation') { throw 'Interrupted reservation lost its exact intent.' }
    StartGuard $guardShared 'interrupted-reservation' 'resume'; GuardHeld
    $null = $stopEvent.Set(); GuardExit 0
    Remove-Item -LiteralPath $guardMarker
    Record 'interrupted-reservation-retains-exact-hold-for-repair'
    StartGuard ($guardShared + '.absent') 'reserved-request' 'reserve'; GuardExit 71
    StartGuard $privateApp 'reserved-request' 'reserve'; GuardExit 71
    Record 'reservation-requires-existing-administrator-owned-application'

    StartGuard $guardShared 'exact-request-A'
    GuardHeld
    if ((ReadGuardRequest) -cne 'exact-request-A') { throw 'Guard request bytes changed.' }
    $recordAcl = [IO.File]::GetAccessControl($guardMarker)
    if (-not $recordAcl.AreAccessRulesProtected -or $recordAcl.GetOwner([Security.Principal.SecurityIdentifier]).Value -cne 'S-1-5-32-544') { throw 'The installer marker is not protected and administrator-owned.' }
    Record 'exclusive-entry-gates-precede-protected-persistent-request'
    foreach ($entry in @($guardExe,$guardGui)) {
        $started = $null
        try { $started = [Diagnostics.Process]::Start($entry) } catch [ComponentModel.Win32Exception] { }
        if ($null -ne $started) {
            $null = $started.WaitForExit(5000)
            $started.Dispose()
            throw 'A gated application entry was executable.'
        }
    }
    Record 'both-native-entry-images-refuse-start-during-write-custody'
    # A second controller must not gain the same hold. Retain the first process
    # separately; the helper only ever stops processes this fixture created.
    $firstGuard = $guardProcess
    $guardProcess = $null
    try {
        StartGuard $guardShared 'exact-request-A' 'resume'
        GuardExit 75
    } finally { $guardProcess = $firstGuard }
    Record 'second-controller-cannot-rejoin-a-live-guard'
    $null = $stopEvent.Set()
    GuardExit 0
    if ((ReadGuardRequest) -cne 'exact-request-A') { throw 'Normal close erased the incomplete update.' }
    StartFixture $guardExe
    ExpectExit 75
    Record 'guard-exit-retains-startup-hold-without-claiming-completion'
    StartGuard $guardShared 'different-request-B'
    GuardExit 76
    StartGuard $guardShared 'different-request-B' 'resume'
    GuardExit 76
    if ((ReadGuardRequest) -cne 'exact-request-A') { throw 'Mismatched recovery changed the pending request.' }
    Record 'fresh-and-mismatched-attempts-preserve-original-request'

    StartGuard $guardShared 'exact-request-A' 'resume'
    GuardHeld
    $guardProcess.Kill()
    $null = $guardProcess.WaitForExit(5000)
    $guardProcess.Dispose(); $guardProcess = $null
    StartFixture $guardExe
    ExpectExit 75
    StartGuard $guardShared 'exact-request-A' 'resume'
    GuardHeld
    $null = $stopEvent.Set()
    GuardExit 0
    Record 'interrupted-controller-can-rejoin-only-the-exact-retained-hold'

    Move-Item -LiteralPath $guardShared -Destination $guardRetained
    try {
        StartGuard $guardShared 'exact-request-A' 'resume'
        GuardHeld
        $null = $stopEvent.Set()
        GuardExit 0
    } finally { Move-Item -LiteralPath $guardRetained -Destination $guardShared }
    Record 'recovery-holds-original-namespace-through-absent-application-gap'
    if ((Get-FileHash -LiteralPath $guardExe -Algorithm SHA256).Hash -cne $beforeGuardHash) { throw 'Guard inspection modified an application image.' }

    $null = New-Item -ItemType Junction -Path $guardAlias -Target $guardShared
    try {
        StartGuard $guardAlias 'exact-request-A' 'resume'
        GuardExit 71
    } finally { [IO.Directory]::Delete($guardAlias) }
    StartGuard $privateApp 'exact-request-A'
    GuardExit 71
    Record 'installer-refuses-reparse-and-ordinary-owner-application-paths'
    Set-Content -LiteralPath $guardMarker -Stream extra -Value 'fixture'
    StartGuard $guardShared 'exact-request-A' 'resume'
    GuardExit 76
    Remove-Item -LiteralPath $guardMarker -Stream extra
    Record 'recovery-rejects-named-streams-without-repair'
    [IO.File]::WriteAllText($guardMarker, '')
    StartGuard $guardShared 'exact-request-A' 'resume'
    GuardExit 76
    if ((Get-Item -LiteralPath $guardMarker).Length -ne 0) { throw 'Recovery rewrote a partial record.' }
    Record 'partial-pending-record-remains-held-for-explicit-repair'

    $result.stage = 'shared-consumer-inventory'
    # The probe remains read/execute-only to the two ordinary test accounts.
    # They exist only on this explicitly disposable hosted Windows runner.
    $consumerExe = Join-Path $guardShared 'bin\ConsumerProbe.exe'
    Copy-Item -LiteralPath (Join-Path $work 'ConsumerProbe.exe') -Destination $consumerExe
    SetFixtureAccess $consumerExe $true $false
    # Clear only the partial marker deliberately left by the preceding fixture.
    Remove-Item -LiteralPath $guardMarker
    $null = RunConsumer 'codec' '^1$'
    $null = RunConsumer 'init' '^1$'
    $null = RunConsumer 'init' '^1$'
    $null = RunConsumer 'freeze' '^1 0 [0-9a-f]{64}$'
    Record 'native-consumer-registry-initializes-with-empty-exact-snapshot'
    for ($i = 0; $i -lt 2; $i++) {
        $accountName = 'brn' + [guid]::NewGuid().ToString('N').Substring(0,12)
        $random = New-Object byte[] 32
        $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $generator.GetBytes($random) } finally { $generator.Dispose() }
        $password = ConvertTo-SecureString ('Aa1!' + [Convert]::ToBase64String($random)) -AsPlainText -Force
        $account = New-LocalUser -Name $accountName -Password $password -AccountNeverExpires -PasswordNeverExpires -Description 'Disposable Branespace inventory R&D'
        $consumerAccounts += @{
            Name=$accountName; Sid=$account.SID
            Credential=(New-Object Management.Automation.PSCredential(('.\'+$accountName),$password))
        }
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $account
    }
    $null = RunConsumer 'init' '^-1$' 0
    $null = RunConsumer 'freeze' '^-1$' 0
    $null = RunConsumer 'create' '^1$' 0
    $null = RunConsumer 'observe' '^1 preparing$' 0
    $null = RunConsumer 'freeze' '^-5$'
    $null = RunConsumer 'create' '^-3$' 0
    $null = RunConsumer 'activate' '^1$' 0
    $one = RunConsumer 'freeze' '^1 1 [0-9a-f]{64}$'
    $null = RunConsumer 'create' '^1$' 1
    $null = RunConsumer 'activate' '^1$' 1
    $two = RunConsumer 'freeze' '^1 2 [0-9a-f]{64}$'
    if ($one.Split(' ')[2] -ceq $two.Split(' ')[2]) { throw 'Inventory digest ignored the second account.' }
    Record 'two-ordinary-accounts-publish-own-exact-registration-transitions'
    $null = RunConsumer 'wrong-owner' '^-1$' 1 $consumerAccounts[0].Sid.Value
    $null = RunConsumer 'other-denied' '^1$' 1 $consumerAccounts[0].Sid.Value
    $null = RunConsumer 'other-denied' '^1$' 0 $consumerAccounts[1].Sid.Value
    $null = RunConsumer 'wrong-selection' '^-3$' 0
    $null = RunConsumer 'observe' '^1 active$' 0
    $null = RunConsumer 'observe' '^1 active$' 1
    Record 'native-acls-and-owner-checks-refuse-cross-account-record-access'
    $null = $stopEvent.Reset()
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $consumerExe
    $start.Arguments = 'freeze "{0}" "{1}"' -f $guardShared,$eventName
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
    $consumerHold = [Diagnostics.Process]::Start($start)
    $line = $consumerHold.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(5000) -or $line.Result -cne $two) { throw 'Native inventory freeze did not retain the exact snapshot.' }
    $null = RunConsumer 'observe' '^-2$' 0
    $null = RunConsumer 'retire' '^-2$' 1
    $null = $stopEvent.Set()
    if (-not $consumerHold.WaitForExit(5000) -or $consumerHold.ExitCode -ne 0) { throw 'Frozen inventory changed before release.' }
    $consumerHold.Dispose(); $consumerHold = $null
    Record 'installer-freeze-excludes-registration-changes-until-release'
    [IO.File]::WriteAllText($guardMarker, 'fixture-pending')
    SetFixtureAccess $guardMarker $true $false
    $null = RunConsumer 'observe' '^-4$' 0
    $null = RunConsumer 'freeze' '^-4$'
    $null = RunConsumer 'resume' '^1 2 [0-9a-f]{64}$'
    Remove-Item -LiteralPath $guardMarker
    Record 'pending-update-blocks-ordinary-inventory-operations'
    $recordName = $consumerAccounts[0].Sid.Value + '-ai.branespace.desktop.000000000000000000000001'
    $recordPath = Join-Path $consumerRegistry $recordName
    $null = RunConsumer 'partial-known' '^1$' 0
    $null = RunConsumer 'observe' '^-5$' 0
    $null = RunConsumer 'repair' '^1$' 0
    $null = RunConsumer 'repair' '^2$' 0
    $null = RunConsumer 'observe' '^1 active$' 0
    $null = RunConsumer 'partial-unknown' '^1$' 0
    $null = RunConsumer 'repair' '^-3$' 0
    if (-not [IO.File]::Exists($recordPath+'.next')) { throw 'Unknown partial record was discarded.' }
    Remove-Item -LiteralPath ($recordPath+'.next')
    Record 'explicit-owner-retry-discards-only-recognized-unpublished-prefix'
    [IO.File]::WriteAllText(($recordPath+'.next'), 'partial fixture')
    $null = RunConsumer 'observe' '^-5$' 0
    $null = RunConsumer 'freeze' '^-1$'
    $null = RunConsumer 'repair' '^-3$' 0
    if (-not [IO.File]::Exists($recordPath+'.next')) { throw 'Foreign-owned partial record was discarded.' }
    Remove-Item -LiteralPath ($recordPath+'.next')
    Set-Content -LiteralPath $recordPath -Stream extra -Value 'fixture'
    $null = RunConsumer 'observe' '^-3$' 0
    $null = RunConsumer 'freeze' '^-1$'
    Remove-Item -LiteralPath $recordPath -Stream extra
    Record 'partial-or-stream-bearing-records-block-inventory-without-repair'
    $null = RunConsumer 'retire' '^1$' 0
    $null = RunConsumer 'freeze' '^-5$'
    $null = RunConsumer 'remove' '^1$' 0
    $null = RunConsumer 'observe' '^2$' 0
    $null = RunConsumer 'observe' '^1 active$' 1
    $null = RunConsumer 'retire' '^1$' 1
    $null = RunConsumer 'remove' '^1$' 1
    $null = RunConsumer 'freeze' '^1 0 [0-9a-f]{64}$'
    Record 'exact-owner-retirement-preserves-other-account-and-restores-empty-inventory'

    # Invoke the real GUI entry as an anonymous-pipe client. There is no Python
    # or desktop script in this application: these operations stay native.
    Copy-Item -LiteralPath (Join-Path $bundle 'Branespace.exe') -Destination $guardGui -Force
    SetFixtureAccess $guardGui $true $false
    if ([IO.Directory]::Exists((Join-Path $guardShared 'runtime'))) { throw 'Inventory fixture unexpectedly contains Python.' }
    $empty = New-Object IO.MemoryStream
    $writer = [IO.StreamWriter]::new($empty, [Console]::InputEncoding)
    try {
        $writer.AutoFlush = $true
        Write-Host ('native-harness-default-empty-request-bytes=' + $empty.Length)
    } finally { $writer.Dispose(); $empty.Dispose() }
    $null = RunConsumer 'owner' '^-1$' -1 '' $true
    $null = RunConsumer 'owner' '^-1$' 0 '' $true ([string][char]0xFEFF)
    $null = RunConsumer 'initialize' '^-1$' 0 '' $true
    $null = RunConsumer 'freeze' '^-1$' 0 '' $true
    $label = 'ai.branespace.desktop.000000000000000000000002'
    $frames = @()
    for ($i = 0; $i -lt 2; $i++) {
        $sid = $consumerAccounts[$i].Sid.Value
        $null = RunConsumer 'owner' ('^1\n' + [regex]::Escape($sid) + '$') $i '' $true
        $frame = "branespace.windows_package_consumer.v1`n$sid`n$label`n12345678-1234-1234-1234-123456789abc`n" + ('a' * 64) + "`n" + ('b' * 64) + "`n"
        $before = $frame + "preparing`n"; $after = $frame + "active`n"
        $null = RunConsumer ('change 0 ' + $before.Length) '^1$' $i '' $true $before
        $null = RunConsumer ('change {0} {1}' -f $before.Length,$after.Length) '^1$' $i '' $true ($before+$after)
        $null = RunConsumer 'observe' ('^1\n' + [regex]::Escape($after.TrimEnd()) + '$') $i $label $true
        $frames += $frame
    }
    $null = RunConsumer 'freeze' '^1 2 [0-9a-f]{64}$'
    $wrong = $frames[1] + "active`n"
    $null = RunConsumer ('change {0} 0' -f $wrong.Length) '^-1$' 0 '' $true $wrong
    $null = RunConsumer 'change 0 01' '^-1$' 0 '' $true 'x'
    $null = RunConsumer 'change 0 512' '^-1$' 0 '' $true ''
    $null = RunConsumer 'change 0 2' '^-1$' 0 '' $true 'x'
    $null = RunConsumer 'change 0 1' '^-1$' 0 '' $true 'xx'
    $null = RunConsumer 'observe' '^-1$' 0 $label $true 'extra'
    [IO.File]::WriteAllText($guardMarker, 'fixture-pending')
    SetFixtureAccess $guardMarker $true $false
    $null = RunConsumer 'observe' '^-4$' 0 $label $true
    Remove-Item -LiteralPath $guardMarker
    for ($i = 0; $i -lt 2; $i++) {
        $before = $frames[$i] + "active`n"; $after = $frames[$i] + "retiring`n"
        $null = RunConsumer ('change {0} {1}' -f $before.Length,$after.Length) '^1$' $i '' $true ($before+$after)
        $null = RunConsumer ('change {0} 0' -f $after.Length) '^1$' $i '' $true $after
        $null = RunConsumer 'observe' '^2$' $i $label $true
    }
    $null = RunConsumer 'freeze' '^1 0 [0-9a-f]{64}$'
    Record 'real-native-entry-enforces-owner-framing-and-holds-without-loading-python'

    & (Join-Path $PSScriptRoot '..\windows_removal\reserved_registration.ps1') -Application $guardShared -Marker $guardMarker -Accounts $consumerAccounts `
        -Native {param($operation,$expected,$account,$payload) RunConsumer $operation $expected $account '' $true $payload} `
        -Freeze {RunConsumer 'freeze' '^1 [0-9]+ [0-9a-f]{64}$'} `
        -Reserve {param($intent) StartGuard $guardShared $intent 'reserve'; GuardHeld} `
        -Release {$guardProcess.StandardInput.WriteLine('close'); $guardProcess.StandardInput.Flush(); GuardExit 0}
    Record 'reserved-retirement-binds-removal-intent-and-own-records-without-clearing-startup-hold'

    # Run the actual Python adapter as each ordinary account against that native
    # entry. The selected runtime below is only an inert MZ fixture, never run.
    $runtime = Join-Path $guardShared 'runtime'
    $null = New-Item -ItemType Directory -Path $runtime
    $inertPython = Join-Path $runtime 'python.exe'
    Copy-Item -LiteralPath (Join-Path $bundle 'QuietProbe.exe') -Destination $inertPython
    SetFixtureAccess $inertPython $true $false
    SetFixtureAccess $runtime $true $true
    $clientSource = @'
import sys
from pathlib import Path
from uuid import uuid4
import traceback
# Report the closed outer failure, not TimeoutExpired's entire encoded script.
sys.excepthook = lambda kind, error, trace: traceback.print_exception(kind, error, trace, chain=False)
sys.path.insert(0, sys.argv[1])
from branespace.app.runtime.custody.registrations import SharedPackageRegistration
from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths
from branespace.app.runtime.desktop.windows import user_paths
from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
application = Path(sys.argv[2])
user, local = user_paths()
home = user / ("branespace-inventory-" + uuid4().hex)
paths = ServicePaths(home, user, "win32", local)
selection = DesktopSelection(WebShellLaunchSpec(
    compatibility_record_path=application / "release/record.json",
    expected_compatibility_record_sha256="sha256:" + "a" * 64,
    compatibility_lock_path=application / "release/lock.json",
    shell_archive_path=application / "release/shell.tar.gz",
    core_wheel_path=application / "release/core.whl",
    integration_contract_path=application / "release/contract.md",
    app_home=home,
), str(uuid4()), application / "runtime/python.exe")
assert not home.exists() and not paths.directory.exists()
client = SharedPackageRegistration.for_selection(paths, selection)
assert client is not None and client.phase() is None
client.prepare()
assert client.phase() == "preparing"
client.activate()
client.require_active()
client.prepare()  # An explicit idempotent registration is still the same one.
client.activate()
client.retire()
assert client.phase() == "retiring"
client.remove_retired()
assert client.phase() is None
assert not home.exists() and not paths.directory.exists()
print("ACTUAL_WINDOWS_REGISTRATION_CLIENT_PASSED_NO_INSTANCE_CREATED", flush=True)

# Private inventory uses real bootstrap identity, files, locks and native tasks.
# Inventory inspection opens no database, Core, Shell or selected runtime.
# The separate retirement probe below creates its own unrelated SQLite fixture.
from contextlib import contextmanager
from dataclasses import replace
from branespace.app.runtime.custody.registrations import registered_consumers, registered_package_consumers
from branespace.app.runtime.desktop import windows
from branespace.app.runtime.desktop.files import (
    DesktopServiceError, json_bytes, registration_locked, write_bytes,
)
from branespace.app.runtime.desktop.selection import save
from branespace.bootstrap.home.installed_runtime import (
    InstalledRuntimeMetadata, persist_installed_runtime_metadata,
)

@contextmanager
def rejected(code):
    try:
        yield
    except DesktopServiceError as error:
        assert str(error) == code, (str(error), code)
    else:
        raise AssertionError("Expected closed private inventory failure: " + code)

metadata = persist_installed_runtime_metadata(home,
    InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued())
selection = replace(selection, installation_id=metadata.installation_id)
paths.prepare()
save(paths, selection)
client = SharedPackageRegistration.for_selection(paths, selection)
client.prepare()
agent = windows.WindowsUserTask(paths)
agent.publish(selection)
client.activate()
assert windows.user_sid() == client._facts[1]
public = client._record("active")
import hashlib
digest = hashlib.sha256(b"branespace.windows_package_consumers.v1\n" + public).hexdigest()
print("PRIVATE_INVENTORY_READY " + digest, flush=True)
assert input() == "frozen"
from time import monotonic
inspection_started = monotonic()
print("PRIVATE_INSPECTION_STARTED", file=sys.stderr, flush=True)
with registered_package_consumers(paths, application, (public,)) as snapshot:
    assert len(snapshot.consumers) == 1 and snapshot.consumers[0].selection == selection
    snapshot.require_current()
print("PRIVATE_INSPECTION_BASELINE", round(monotonic()-inspection_started, 3), file=sys.stderr, flush=True)
# These inspections run while the elevated fixture retains both the shared
# registry and the two native entry images. No app entry may be launched here.
for index, changed in ((1, b"S-1-5-18"), (4, b"c" * 64), (6, b"retiring")):
    fields = public.split(b"\n")
    fields[index] = changed
    with rejected("registration_changed"), registered_package_consumers(
        paths, application, (b"\n".join(fields),)
    ):
        raise AssertionError("A mismatched public record was accepted")
    print("PRIVATE_INSPECTION_REJECTION", index, round(monotonic()-inspection_started, 3), file=sys.stderr, flush=True)
with rejected("registration_changed"), registered_package_consumers(paths, application, (public, public)):
    raise AssertionError("A duplicate public record was accepted")
with rejected("registration_inventory_unavailable"), registered_package_consumers(paths, application, ()):
    raise AssertionError("A missing public inventory was accepted")
print("PRIVATE_INVENTORY_MATCHED_UNDER_NATIVE_HOLDS", flush=True)
assert input() == "released"
assert paths.label in windows.task_names(paths)
assert agent._request("inspect", selection)["instances"] == 0
with registered_consumers(paths, application) as snapshot:
    assert len(snapshot.consumers) == 1 and snapshot.consumers[0].selection == selection
    assert len(snapshot.sha256) == 64
    snapshot.require_current()
    with rejected("service_busy"), registration_locked(paths.directory.parent):
        raise AssertionError("Private registration custody was not retained")
    changed = replace(selection, spec=replace(selection.spec,
        expected_compatibility_record_sha256="sha256:" + "b" * 64))
    write_bytes(paths.selection, json_bytes(changed.payload()), replace=True)
    with rejected("registration_changed"):
        snapshot.require_current()
    write_bytes(paths.selection, json_bytes(selection.payload()), replace=True)
    snapshot.require_current()
with rejected("registration_inventory_unavailable"):
    snapshot.require_current()
windows.remove_file(paths.selection)
with rejected("registration_changed"), registered_consumers(paths, application):
    raise AssertionError("A hidden orphan startup task was ignored")
save(paths, selection)
agent.remove()
with rejected("registration_changed"), registered_consumers(paths, application):
    raise AssertionError("A missing native task was accepted")
client.retire()
client.remove_retired()
windows.remove_file(paths.selection)
with registered_consumers(paths, application) as snapshot:
    assert not snapshot.consumers
assert paths.label not in windows.task_names(paths)
print("PRIVATE_WINDOWS_INVENTORY_PASSED_REAL_TASKS_NO_DATABASE_OR_RUNTIME")
from tests.unit.release.web_shell_delivery.windows_removal.owner_retirement import exercise
exercise(paths, application, selection)
'@
    $clientScript = Join-Path $guardShared 'bin\inventory-client.py'
    [IO.File]::WriteAllText($clientScript, $clientSource, [Text.UTF8Encoding]::new($false))
    SetFixtureAccess $clientScript $true $false
    for ($i = 0; $i -lt 2; $i++) {
        $start = New-Object Diagnostics.ProcessStartInfo
        $start.FileName = Join-Path $env:pythonLocation 'python.exe'
        # Isolated mode excludes user site/environment; the owner coordinator
        # also imports cryptography from this hosted fixture's pinned site packages.
        $start.Arguments = '-I -B "{0}" "{1}" "{2}"' -f $clientScript,(Get-Location).Path,$guardShared
        $start.WorkingDirectory = [Environment]::SystemDirectory
        $start.EnvironmentVariables.Clear()
        $start.EnvironmentVariables['SYSTEMROOT'] = [IO.Directory]::GetParent([Environment]::SystemDirectory).FullName
        $start.Domain = '.'; $start.UserName = $consumerAccounts[$i].Name
        $start.Password = $consumerAccounts[$i].Credential.Password; $start.LoadUserProfile = $true
        $start.UseShellExecute = $false; $start.CreateNoWindow = $true
        $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
        $start.RedirectStandardInput = $true
        $inputEncoding = [Console]::InputEncoding
        try {
            [Console]::InputEncoding = [Text.UTF8Encoding]::new($false, $true)
            $client = [Diagnostics.Process]::Start($start)
        } finally { [Console]::InputEncoding = $inputEncoding }
        $errors = $client.StandardError.ReadToEndAsync()
        try {
            $line = $client.StandardOutput.ReadLineAsync()
            if (-not $line.Wait(15000) -or $line.Result -cne 'ACTUAL_WINDOWS_REGISTRATION_CLIENT_PASSED_NO_INSTANCE_CREATED') { throw 'Private client did not finish its registration cycle.' }
            $line = $client.StandardOutput.ReadLineAsync()
            if (-not $line.Wait(15000) -or $line.Result -cnotmatch '^PRIVATE_INVENTORY_READY ([0-9a-f]{64})$') { throw 'Private client did not publish its exact readiness digest.' }
            $digest = $Matches[1]
            $null = $stopEvent.Reset()
            $freeze = New-Object Diagnostics.ProcessStartInfo
            $freeze.FileName = $consumerExe
            $freeze.Arguments = 'freeze "{0}" "{1}"' -f $guardShared,$eventName
            $freeze.UseShellExecute = $false; $freeze.CreateNoWindow = $true
            $freeze.RedirectStandardOutput = $true; $freeze.RedirectStandardError = $true
            $consumerHold = [Diagnostics.Process]::Start($freeze)
            $line = $consumerHold.StandardOutput.ReadLineAsync()
            if (-not $line.Wait(5000) -or $line.Result -cne ('1 1 ' + $digest)) { throw 'Native inventory disagrees with the private registration.' }
            StartGuard $guardShared 'private-inspection-fixture'
            GuardHeld
            $bytes = [Text.Encoding]::ASCII.GetBytes("frozen`n")
            $client.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
            $client.StandardInput.BaseStream.Flush()
            $line = $client.StandardOutput.ReadLineAsync()
            if (-not $line.Wait(25000) -or $line.Result -cne 'PRIVATE_INVENTORY_MATCHED_UNDER_NATIVE_HOLDS') { throw 'Private inspection did not finish under both native holds.' }
            $null = $stopEvent.Set()
            GuardExit 0
            if (-not $consumerHold.WaitForExit(5000) -or $consumerHold.ExitCode -ne 0) { throw 'Private inspection changed the frozen native inventory.' }
            $consumerHold.Dispose(); $consumerHold = $null
            # This is fixture cleanup only, never a product completion path.
            if ((ReadGuardRequest) -cne 'private-inspection-fixture') { throw 'Inspection changed the persistent file hold.' }
            Remove-Item -LiteralPath $guardMarker
            $bytes = [Text.Encoding]::ASCII.GetBytes("released`n")
            $client.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
            $client.StandardInput.BaseStream.Close()
            # Inventory plus two new retirement scenarios have separate bounded
            # progress observations; a failure identifies the unfinished phase.
            foreach ($expected in @('PRIVATE_WINDOWS_INVENTORY_PASSED_REAL_TASKS_NO_DATABASE_OR_RUNTIME',
                'WINDOWS_REMOVAL_CANCELLED_WITH_REAL_TASK_AND_DATA_PRESERVED',
                'WINDOWS_STOPPED_OWNER_RETIRED_REAL_TASK_DATABASE_AND_FILES_PRESERVED')) {
                $line=$client.StandardOutput.ReadLineAsync()
                if (-not $line.Wait(30000) -or $line.Result -cne $expected) {throw ('Ordinary client did not complete '+$expected)}
                Write-Host ('ordinary-account-'+$i+': '+$expected)
            }
            $output = $client.StandardOutput.ReadToEndAsync()
            if (-not $client.WaitForExit(10000)) { throw 'Native Python inventory client did not settle after its checks.' }
            if (-not $output.Wait(2000) -or -not $errors.Wait(2000)) { throw 'Python inventory client output did not settle.' }
            [IO.File]::WriteAllText((Join-Path $work ('python-client-'+$i+'.err')), $errors.Result)
            if ($client.ExitCode -ne 0 -or $output.Result.Trim()) {
                throw ('Python inventory client {0}: exit={1}; diagnostics={2}' -f $i,$client.ExitCode,$errors.Result)
            }
        } finally {
            if (-not $client.HasExited) { $client.Kill(); $null = $client.WaitForExit(5000) }
            if ($errors.Wait(2000)) {
                [IO.File]::WriteAllText((Join-Path $work ('python-client-'+$i+'.err')), $errors.Result)
                if ($client.ExitCode -ne 0) { Write-Host $errors.Result.Substring(0, [Math]::Min(3000, $errors.Result.Length)) }
            }
            $client.Dispose()
        }
    }
    $null = RunConsumer 'freeze' '^1 0 [0-9a-f]{64}$'
    Record 'actual-python-registration-adapter-rehearsed-under-both-ordinary-accounts'
    Record 'two-ordinary-accounts-cancel-and-retire-real-tasks-with-database-and-physical-files-preserved'
    Record 'private-windows-inventory-detects-drift-orphan-and-missing-native-tasks'
    Record 'private-registration-matches-native-inventory-while-registry-and-images-are-held'

    $result.stage = 'actual-service-launcher'
    $files = [ordered]@{}
    foreach ($name in @('BranespaceService.exe','QuietProbe.exe','QuietArguments.exe')) {
        $files[$name] = (Get-FileHash -LiteralPath (Join-Path $bundle $name) -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $manifest = [ordered]@{
        schema='branespace.windows_quiet_probe.v1'; release_qualified=$false; files=$files
        test_source_sha256=(Get-FileHash -LiteralPath (Join-Path $tests 'test_windows_quiet_launcher.py') -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    [IO.File]::WriteAllText((Join-Path $bundle 'native-fixtures.json'), ($manifest | ConvertTo-Json -Depth 4))
    $env:BRANESPACE_QUIET_LAUNCHER_FIXTURES = $bundle
    $python = Join-Path $env:pythonLocation 'python.exe'
    if (-not [IO.File]::Exists($python)) { throw 'The pinned native test interpreter is missing.' }
    $stdout = Join-Path $work 'quiet-launcher.stdout.log'
    $stderr = Join-Path $work 'quiet-launcher.stderr.log'
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $python
    $start.Arguments = '-B -m unittest -v tests.unit.release.web_shell_delivery.windows.test_windows_quiet_launcher tests.unit.release.web_shell_delivery.windows.test_windows_application_lease tests.unit.app.runtime.test_web_shell_protocol tests.system.computer.windows.test_native_process'
    $start.WorkingDirectory = (Get-Location).Path
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $testProcess = [Diagnostics.Process]::Start($start)
    $outputRead = $testProcess.StandardOutput.ReadToEndAsync()
    $errorRead = $testProcess.StandardError.ReadToEndAsync()
    try {
        if (-not $testProcess.WaitForExit(60000)) { throw 'Actual launcher checks exceeded their bounded wait.' }
        if (-not $outputRead.Wait(2000) -or -not $errorRead.Wait(2000)) { throw 'Native launcher test output did not settle.' }
        [IO.File]::WriteAllText($stdout, $outputRead.Result)
        [IO.File]::WriteAllText($stderr, $errorRead.Result)
        Write-Host $outputRead.Result
        Write-Host $errorRead.Result
        if ($testProcess.ExitCode -ne 0) { throw ('Actual native launcher checks failed with exit ' + $testProcess.ExitCode) }
    } finally {
        if (-not $testProcess.HasExited) { $testProcess.Kill(); $null = $testProcess.WaitForExit(5000) }
        $testProcess.Dispose()
    }
    Record 'actual-service-entry-retains-quiet-launch-cleanup-and-pending-hold'
    $result.passed = $true
} catch {
    $result.error = $_.Exception.ToString()
    throw
} finally {
    if ($null -ne $process) {
        if (-not $process.HasExited) { $process.Kill(); $null = $process.WaitForExit(5000) }
        $process.Dispose()
    }
    if ($duplicate -ne [IntPtr]::Zero) { $null = [BranespaceLeaseTestNative]::CloseHandle($duplicate) }
    if ($null -ne $consumerHold) {
        if (-not $consumerHold.HasExited) { $consumerHold.Kill(); $null = $consumerHold.WaitForExit(5000) }
        $consumerHold.Dispose()
    }
    foreach ($account in $consumerAccounts) {
        $actual = Get-LocalUser -SID $account.Sid -ErrorAction SilentlyContinue
        if ($null -ne $actual -and $actual.Name -ceq $account.Name) { Remove-LocalUser -SID $account.Sid }
        $account.Credential.Password.Dispose()
    }
    if ([IO.Directory]::Exists($consumerRegistry)) { Remove-Item -LiteralPath $consumerRegistry -Recurse -Force }
    $stopEvent.Dispose()
    if ($null -ne $guardProcess) {
        if (-not $guardProcess.HasExited) { $guardProcess.Kill(); $null = $guardProcess.WaitForExit(5000) }
        $guardProcess.Dispose()
    }
    if ([IO.Directory]::Exists($guardAlias)) { [IO.Directory]::Delete($guardAlias) }
    if ([IO.File]::Exists($guardMarker)) { Remove-Item -LiteralPath $guardMarker -Force }
    foreach ($directory in @($shared,$sharedService,$guardShared,$guardRetained)) {
        if ([IO.Directory]::Exists($directory)) { Remove-Item -LiteralPath $directory -Recurse -Force }
    }
    $report = $result | ConvertTo-Json -Depth 4
    $report | Set-Content -LiteralPath (Join-Path $env:RUNNER_TEMP 'windows-lease-result.json')
    Write-Host $report
}
