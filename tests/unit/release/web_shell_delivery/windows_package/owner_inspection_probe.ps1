#Requires -Version 5.1
# Disposable installer/ordinary-owner integration, including retained application replacement.
param([ValidateSet('all','files','inspection','preparation','completion','continuation','removal','registration','recovery','pending','early')][string]$Scope='all')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_WINDOWS_OWNER_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the explicitly enabled disposable Windows CI runner.'
}
$work = Join-Path $env:RUNNER_TEMP ('brane-owner-inspection-' + [Guid]::NewGuid().ToString('N'))
$shared = Join-Path $env:ProgramFiles ('BranespaceInspectionRnD-' + [Guid]::NewGuid().ToString('N'))
$candidate = $shared + '-candidate'
$null = New-Item -ItemType Directory -Path $work
$account = $null
$accounts = New-Object Collections.Generic.List[object]
$reservation = $null; $reservationWriter = $null
$certificate = $null; $store = $null
$payload = $shared + '-payload'
$materializations = New-Object Collections.Generic.List[string]
$completionFiles = New-Object Collections.Generic.List[string]
$children = New-Object Collections.Generic.List[object]
$result = [ordered]@{qualified=$false; passed=$false; stage='compile'; scope=$Scope; checks=@()}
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
function CreateOrdinaryAccount {
    $name = 'brn' + [guid]::NewGuid().ToString('N').Substring(0,12)
    $random = New-Object byte[] 32
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($random) } finally { $generator.Dispose() }
    $password = ConvertTo-SecureString ('Aa1!'+[Convert]::ToBase64String($random)) -AsPlainText -Force
    $user = New-LocalUser -Name $name -Password $password -AccountNeverExpires -PasswordNeverExpires -Description 'Disposable Branespace read-only inspection'
    $script:account = @{Name=$name; Sid=$user.SID; Password=$password}
    $accounts.Add($script:account)
    Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $user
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
        $text = if (-not $line.IsCompleted) {'deadline'} elseif ($null -eq $line.Result) {'end of output'} else {$line.Result}
        throw ('Fixture {0} expected {1}, got {2}' -f $child.Role,$expected,$text)
    }
}
# The hosted fixture manually launches the ordinary account because it has no
# interactive login. Candidate-ready precedes native listener creation; it is
# not a signal that this manual peer may connect. Observe without connecting.
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class BranespaceFixtureListener {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, ExactSpelling=true, SetLastError=true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool WaitNamedPipeW(string name, uint timeout);
}
'@
function AwaitOwnerListener($server, [string]$identity, [long]$timeout = 10000) {
    $name = '\\.\pipe\Branespace.PackageOwner.'+$account.Sid.Value+'.'+$identity
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $missing = 0
    while (-not [BranespaceFixtureListener]::WaitNamedPipeW($name,50)) {
        $code = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        if ($code -eq 2) { ++$missing }
        if ($code -notin @(2,121,231) -or $server.Process.HasExited -or $clock.ElapsedMilliseconds -ge $timeout) {
            throw ('Fixture listener unavailable: role={0}; native={1}; elapsed_ms={2}' -f $server.Role,$code,$clock.ElapsedMilliseconds)
        }
        Start-Sleep -Milliseconds 10
    }
    Write-Host ('fixture-listener-observed role={0} absent_observations={1} waited_ms={2}' -f $server.Role,$missing,$clock.ElapsedMilliseconds)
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
    # No account password is passed to the product's native scheduler adapter.
    # The hosted fixture account has no desktop login; an accepted request is
    # intentionally not sufficient evidence that inspection ran.
    $id = [guid]::NewGuid().ToString()
    $server = StartChild $probe ('schedule "{0}" {1} {2} valid' -f $shared,$account.Sid.Value,$id) $false 'installer-interactive-token'
    Line $server 'ready'
    if (-not $server.Process.WaitForExit(30000)) { throw 'Native interactive inspection did not settle.' }
    $response = $server.Process.StandardOutput.ReadToEnd().Trim()
    if (-not $server.Errors.Wait(2000)) { throw 'Native scheduler diagnostics did not settle.' }
    [IO.File]::WriteAllText((Join-Path $work 'native-interactive-inspection.log'),$response+"`n"+$server.Errors.Result)
    $observation = [ordered]@{password_supplied=$false;server_exit=$server.Process.ExitCode;verified=$false;task_removed=$false}
    if ($server.Process.ExitCode -eq 0 -and $response -ceq "verified-public-request-only`r`ntemporary-task-cleanup=1") {
        $observation.verified = $true
    } elseif ($server.Process.ExitCode -ne 4 -or $response -cne 'temporary-task-cleanup=1') {
        throw ('Native scheduler check failed: '+$response+' '+$server.Errors.Result)
    }
    $observation.task_removed = $true
    $server.Process.Dispose(); $server.Closed = $true
    $result['interactive_token_probe'] = $observation
    Write-Host ($observation | ConvertTo-Json -Compress)
    Record $(if ($observation.verified) {'scheduler-launched-native-owner-without-password'} else {'interactive-token-unavailable-no-inspection-or-file-change'})
}

function ProbeCurrentInteractiveOwner {
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $session = [Diagnostics.Process]::GetCurrentProcess().SessionId
    $id = [guid]::NewGuid().ToString()
    $server = StartChild $probe ('launch-native "{0}" {1} {2}' -f $shared,$owner,$id) $false 'current-interactive-owner'
    Line $server 'ready'
    if (-not $server.Process.WaitForExit(30000)) { throw 'Current-owner native launch did not settle.' }
    $response = $server.Process.StandardOutput.ReadToEnd().Trim()
    if (-not $server.Errors.Wait(2000)) { throw 'Current-owner diagnostics did not settle.' }
    $success = $server.Process.ExitCode -eq 0 -and $response -ceq "native-owner-launched-and-rejected-malformed-request`r`ntemporary-task-cleanup=1"
    if (-not $success -and ($server.Process.ExitCode -ne 4 -or $response -cne 'temporary-task-cleanup=1')) {
        throw ('Current-owner native check failed: '+$response+' '+$server.Errors.Result)
    }
    $result['native_current_session_probe'] = [ordered]@{process_session=$session;password_supplied=$false;verified_native_peer=$success;task_removed=$true;server_exit=$server.Process.ExitCode}
    $server.Process.Dispose(); $server.Closed=$true
    Record $(if ($success) {'native-scheduler-launched-verified-ordinary-peer-without-password'} else {'host-runner-has-no-usable-interactive-token'})
}

function ProbeLaunchControls {
    $scheduler = New-Object -ComObject 'Schedule.Service'
    $scheduler.Connect(); $folder = $scheduler.GetFolder('\')
    foreach ($scenario in @('repeat','collision','changed','security','missing')) {
        $id = [guid]::NewGuid().ToString()
        $path = '\ai.branespace.package-inspect.'+$id
        $operation = if ($scenario -ceq 'security') {'changed'} else {$scenario}
        $server = StartChild $probe ('launch-control "{0}" {1} {2} {3}' -f $shared,$account.Sid.Value,$id,$operation) $false ('native-task-'+$scenario)
        Line $server 'started'
        if ($scenario -in @('changed','security','missing')) {
            $task = $folder.GetTask($path)
            if ($scenario -ceq 'changed') {
                $definition = $task.Definition
                $definition.RegistrationInfo.Description = 'Deliberately changed disposable task'
                $null = $folder.RegisterTaskDefinition($path,$definition,20,$account.Sid.Value,$null,3,'O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)')
            } elseif ($scenario -ceq 'security') {
                $task.SetSecurityDescriptor(('O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;FR;;;{0})' -f $account.Sid.Value),16)
            } else { $task.Stop(0); $folder.DeleteTask($path,0) }
            $beforeXml = if ($scenario -cne 'missing') { $folder.GetTask($path).Xml } else { $null }
            $beforeSecurity = if ($scenario -cne 'missing') { $folder.GetTask($path).GetSecurityDescriptor(5) } else { $null }
            $server.Process.StandardInput.WriteLine('finish'); $server.Process.StandardInput.Flush()
            Line $server 'control-verified'; Finished $server
            if ($scenario -cne 'missing') {
                $retained = $folder.GetTask($path)
                if ($retained.Xml -cne $beforeXml -or $retained.GetSecurityDescriptor(5) -cne $beforeSecurity) {
                    throw 'Native cleanup changed a task after interference.'
                }
                # This fixture owns the deliberate change; product code must not
                # clean it up. Retire only the UUID created in this iteration.
                $retained.Stop(0); $folder.DeleteTask($path,0)
            }
        } else { Line $server 'control-verified'; Finished $server }
        $missing = $false
        try { $null=$folder.GetTask($path) } catch {
            $cause=$_.Exception; while ($null -ne $cause.InnerException) { $cause=$cause.InnerException }
            $missing=$cause.HResult -eq -2147024894
        }
        if (-not $missing) { throw 'Disposable task was not removed.' }
        Record ('native-inspection-task-'+$scenario)
    }
    $rejected = StartChild $probe ('launch-control "{0}" {1} malformed reject' -f $shared,$account.Sid.Value) $false 'malformed-task-request'
    Line $rejected 'control-verified'; Finished $rejected
    $ordinary = StartChild (Join-Path $bin 'BranespaceService.exe') ('launch-control "{0}" {1} {2} reject' -f $shared,$account.Sid.Value,[guid]::NewGuid().ToString()) $true 'ordinary-task-owner-refused'
    Line $ordinary 'control-verified'; Finished $ordinary
    Record 'native-inspection-task-malformed-and-nonadmin-refused'
}

try {
    if ($Scope -ceq 'registration') {
        # Three independent first-user requests distinguish cold startup from
        # the later warm calls. No signing, native build or task execution.
        foreach ($sample in 1..3) {
            CreateOrdinaryAccount
            $code = "import sys;sys.path.insert(0,sys.argv[1]);from tests.unit.release.web_shell_delivery.windows_registration.cold_registration import main;main()"
            $arguments = '-I -B -c "{0}" "{1}"' -f $code,(Get-Location).Path
            $client = StartChild (Join-Path $env:pythonLocation 'python.exe') $arguments $true ('cold-registration-'+$sample)
            Line $client 'cold-task-registration-complete' 90000
            Finished $client
            Write-Host $client.Errors.Result
            Record ('fresh-account-first-task-publication-'+$sample)
        }
        $result.passed=$true
        return
    }
    if ($Scope -ceq 'continuation') {
        # Real binding contention plus resource/real-child checks substitute Scheduler
        # dispatch and package admission. They do not use the native installer
        # fixture's unrelated signed app, registry or startup-task publication.
        CreateOrdinaryAccount
        $code = @(
            "import sys,unittest;sys.path.insert(0,sys.argv[1])"
            "from tests.unit.release.web_shell_delivery.windows_tasks import test_service_resume as fixture"
            "result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(fixture.SelectedResumeAuthorityTests))"
            "assert result.wasSuccessful();fixture.exercise_native_resume();print('service-authority-and-custody-passed',flush=True)"
            "fixture.exercise_native_resume(running=True);print('installed-service-resume-passed',flush=True)"
            "from tests.unit.release.web_shell_delivery.windows_registration.test_running_repair import exercise_native_recovery"
            "exercise_native_recovery();print('ordinary-process-service-resume-checks-passed',flush=True)"
        ) -join ';'
        $arguments = '-I -B -c "{0}" "{1}"' -f $code,(Get-Location).Path
        $client = StartChild (Join-Path $env:pythonLocation 'python.exe') $arguments $true 'ordinary-continuation'
        Line $client 'service-authority-and-custody-passed' 120000
        Line $client 'installed-service-resume-passed' 120000
        Line $client 'ordinary-process-service-resume-checks-passed' 120000
        Finished $client
        Write-Host $client.Errors.Result
        Record 'real-core-shell-continuation-at-retained-origin-and-cooperative-shutdown'
        $result.passed=$true
        return
    }
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $vs) { throw 'A native C compiler is required.' }
    $developer = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
    $custody = (Resolve-Path './tools/web_shell/windows/custody').Path
    $launchers = (Resolve-Path './tools/web_shell/windows/launchers').Path
    $installation = (Resolve-Path './tools/web_shell/windows/installation').Path
    $fixtures = (Resolve-Path './tests/unit/release/web_shell_delivery/windows_package').Path
    $build = Join-Path $work 'build.cmd'
    $commands = @(
        '@echo off',
        ('call "{0}" -no_logo -arch=amd64 -host_arch=amd64' -f $developer),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /wd4996 /DUNICODE /D_UNICODE /DBRANESPACE_OWNER_CHANNEL_TRACE /I"{0}" /I"{1}" "{1}\Branespace.c" "{0}\consumer_command.c" "{0}\consumer_registry.c" "{0}\consumer_record.c" "{0}\application_lease.c" "{0}\application_files.c" "{0}\owner_channel.c" "{0}\owner_command.c" advapi32.lib shell32.lib user32.lib bcrypt.lib /Fe:"{2}\Branespace.exe" /Fo:"{2}\\" /link /SUBSYSTEM:WINDOWS' -f $custody,$launchers,$work),
        'if errorlevel 1 exit /b %errorlevel%',
        ('rc /nologo /I"{0}" /fo"{1}\extract.res" "{0}\extract.rc"' -f $installation,$work),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /DBRANESPACE_OWNER_LAUNCH_TRACE /DBRANESPACE_CANDIDATE_TRACE /DBRANESPACE_PAYLOAD_TRACE /DBRANESPACE_EXTRACT_TRACE /I"{0}" /I"{3}" "{3}\owner_launch.c" "{3}\owner_inspection.c" "{3}\owner_preparation.c" "{3}\owner_group.c" "{3}\..\removal\files.c" "{3}\..\removal\recovery.c" "{3}\..\removal\start_menu.c" "{3}\..\removal\tree.c" "{0}\application_lease.c" "{0}\application_recovery.c" "{3}\candidate.c" "{3}\payload.c" "{3}\extract.c" "{2}\extract.res" /I"{4}" "{0}\owner_channel.c" "{0}\application_files.c" "{0}\consumer_registry.c" "{0}\consumer_record.c" "{1}\owner_inspection_probe.c" advapi32.lib bcrypt.lib crypt32.lib wintrust.lib ole32.lib oleaut32.lib shell32.lib taskschd.lib uuid.lib /Fe:"{2}\OwnerInspectionProbe.exe" /Fo:"{2}\\"' -f $custody,$fixtures,$work,$installation,$launchers),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /I"{0}" /I"{3}" "{3}\owner_launch.c" "{0}\owner_channel.c" "{0}\application_files.c" "{1}\..\windows_tasks\lifecycle_probe.c" advapi32.lib bcrypt.lib ole32.lib oleaut32.lib taskschd.lib uuid.lib /Fe:"{2}\OwnerTaskLifecycle.exe" /Fo:"{2}\\"' -f $custody,$fixtures,$work,$installation),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /I"{0}" /I"{3}" "{0}\application_files.c" "{1}\..\windows_tasks\enumeration_probe.c" advapi32.lib bcrypt.lib ole32.lib oleaut32.lib taskschd.lib uuid.lib /Fe:"{2}\OwnerTaskEnumeration.exe" /Fo:"{2}\\"' -f $custody,$fixtures,$work,$installation),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /I"{0}" /I"{3}" "{3}\owner_inspection.c" "{0}\consumer_record.c" "{0}\application_files.c" "{1}\owner_inspection_contract.c" advapi32.lib bcrypt.lib /Fe:"{2}\OwnerInspectionContract.exe" /Fo:"{2}\\"' -f $custody,$fixtures,$work,$installation),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /I"{0}" /I"{3}" "{0}\consumer_record.c" "{1}\..\windows_tasks\owner_group_contract.c" advapi32.lib /Fe:"{2}\OwnerGroupContract.exe" /Fo:"{2}\\"' -f $custody,$fixtures,$work,$installation),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /DBRANESPACE_PUBLICATION_TEST_FAULTS /I"{0}" "{0}\application_lease.c" "{0}\application_recovery.c" "{0}\application_files.c" "{1}\..\windows_tasks\directory_custody_probe.c" advapi32.lib /Fe:"{2}\DirectoryCustodyProbe.exe" /Fo:"{2}\\"' -f $custody,$fixtures,$work),
        'exit /b %errorlevel%'
    ) -join "`r`n"
    [IO.File]::WriteAllText($build,$commands,[Text.ASCIIEncoding]::new())
    & $env:ComSpec /d /c $build
    if ($LASTEXITCODE -ne 0) { throw 'Native inspection compilation failed.' }
    $installerBuild=Join-Path $work 'installer-build'
    $null=& ./tools/web_shell/windows/preparation/installer.ps1 -OutputDirectory $installerBuild
    $directoryFixture=$shared+'-directory-custody'; $materializations.Add($directoryFixture)
    & (Join-Path $work 'DirectoryCustodyProbe.exe') $directoryFixture
    $result['native_directory_exit'] = $LASTEXITCODE
    if ($LASTEXITCODE -ne 0) { throw ('Native directory custody regression failed; exit='+$LASTEXITCODE) }
    Record 'native-directory-custody-rename-and-release'
    & (Join-Path $work 'OwnerInspectionContract.exe')
    if ($LASTEXITCODE -ne 0) { throw 'Native coordinator contract regression failed.' }
    Record 'native-inspection-coordinator-contracts'
    & (Join-Path $work 'OwnerGroupContract.exe')
    if ($LASTEXITCODE -ne 0) { throw 'Native all-account coordination regression failed.' }
    Record 'native-all-account-preparation-stop-and-failure-contracts'
    if ($Scope -ceq 'files') { $result.passed=$true; return }
    if ($Scope -ceq 'recovery') {
        CreateOrdinaryAccount
        $code = "import sys;sys.path.insert(0,sys.argv[1]);from tests.unit.release.web_shell_delivery.windows_registration.recovery_gap_probe import main;main()"
        $arguments = '-I -B -c "{0}" "{1}" "{2}"' -f $code,(Get-Location).Path,$directoryFixture
        $client = StartChild (Join-Path $env:pythonLocation 'python.exe') $arguments $true 'ordinary-gap-recovery'
        Line $client 'ordinary-unmoved-checkpoint-and-changed-object-refusals-verified'
        Line $client 'ordinary-recovery-gap-record-held'
        & (Join-Path $work 'DirectoryCustodyProbe.exe') $directoryFixture recover-gap
        if ($LASTEXITCODE -ne 0) { throw 'Native publication could not continue under ordinary pending-record read.' }
        $client.Process.StandardInput.WriteLine('placed'); $client.Process.StandardInput.Flush()
        Line $client 'ordinary-recovery-gap-record-survived-native-moves'
        Finished $client
        Record 'ordinary-recovery-record-exact-through-absent-and-placed-application'
        $result.passed=$true
        return
    }
    # The disposable certificate is local to this hosted runner and removed in
    # finally. It authenticates actual native entries; no release trust is set.
    Write-Host 'preflight-fixture-create-disposable-certificate'
    $certificate = New-SelfSignedCertificate -Type CodeSigningCert -Subject ('CN=Branespace owner RnD '+[guid]::NewGuid()) `
        -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
    # Match authenticode_probe.ps1: CurrentUser Root insertion can wait for a
    # desktop confirmation in headless Windows. This entire VM is disposable.
    Write-Host 'preflight-fixture-trust-disposable-machine-certificate'
    $store = [Security.Cryptography.X509Certificates.X509Store]::new('Root','LocalMachine')
    $store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite); $store.Add($certificate)
    Write-Host 'preflight-fixture-sign-native-entries'
    foreach ($name in @('Branespace.exe','OwnerInspectionProbe.exe')) {
        $signed = Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath (Join-Path $work $name) -Certificate $certificate -HashAlgorithm SHA256
        if ($signed.Status -ne 'Valid') { throw 'Disposable native signature failed.' }
    }
    $signed=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath (Join-Path $installerBuild 'BranespaceInstaller.exe') -Certificate $certificate -HashAlgorithm SHA256
    if ($signed.Status -ne 'Valid') {throw 'Product installer signature failed.'}
    Write-Host 'preflight-fixture-native-entries-signed'
    $bin = Join-Path $shared 'bin'
    $runtime = Join-Path $shared 'runtime'
    $null = New-Item -ItemType Directory -Path $bin,$runtime, $candidate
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
    $pth = @((Join-Path $env:pythonLocation 'Lib'),(Join-Path $env:pythonLocation 'DLLs'),(Join-Path $env:pythonLocation 'Lib/site-packages'),(Get-Location).Path) -join "`r`n"
    [IO.File]::WriteAllText((Join-Path $runtime 'python314._pth'),$pth+"`r`n",[Text.UTF8Encoding]::new($false))
    foreach ($file in Get-ChildItem -LiteralPath $shared -File -Recurse) { Seal $file.FullName $false }
    Seal $bin $true; Seal $runtime $true; Seal $shared $true; Seal $candidate $true
    & $probe initialize $shared
    if ($LASTEXITCODE -ne 0) { throw 'Shared registration setup failed.' }
    if ($Scope -notin @('preparation','completion','pending','early','continuation','removal')) { ProbeCurrentInteractiveOwner }
    CreateOrdinaryAccount
    $arguments = '-I -S -B "{0}" "{1}" "{2}"' -f (Join-Path $bin 'client.py'),(Get-Location).Path,$shared
    $client = StartChild (Join-Path $env:pythonLocation 'python.exe') $arguments $true 'ordinary-owner'
    # Ready follows private profile setup, the first scheduler publication and activation.
    Line $client 'ready' 90000
    Record 'ordinary-owner-published-real-private-selection-and-task'
    if ($Scope -ceq 'removal') {
        . (Join-Path $fixtures '..\windows_removal\native_owner.ps1')
        $result.passed=$true
        return
    }
    . (Join-Path $fixtures '..\windows_tasks\task_controls.ps1')
    if ($Scope -notin @('preparation','completion','pending','early')) {
        ProbeInteractiveInspection
        ProbeLaunchControls
        & (Join-Path $work 'OwnerTaskEnumeration.exe')
        if ($LASTEXITCODE -ne 0) { throw 'Native task enumeration regressions failed.' }
        Record 'native-task-enumeration-exit-race-and-failure-regressions'
        ProbeUpdateTaskDefinition
        foreach ($scenario in @('valid','changed')) {
            $id = [guid]::NewGuid().ToString()
            $server = StartChild $probe ('coordinate "{0}" {1} {2} {3}' -f $shared,$account.Sid.Value,$id,$scenario) $false ('coordinator-'+$scenario)
            Line $server 'ready'
            # This hosted account has no desktop login. The separate credentialed
            # fixture launches the same real ordinary native peer; this tests full
            # coordination, not password-free interactive-token launch evidence.
            Send $client @{operation='inspect';scenario=$scenario;id=$id}
            Line $client 'checked' 45000
            Line $server $(if ($scenario -ceq 'valid') {'inspection-result=1'} else {'inspection-result=-1'})
            Finished $server
            Record ('native-installer-coordinator-'+$scenario)
        }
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
        # Restore the fixture runtime after the hostile-output case. The preflight
        # API's portable runtime/release checks are explicitly substituted; native
        # shared/private ACLs, account identity, task and database inspection are real.
        Copy-Item -LiteralPath (Join-Path $work 'retained-python.exe') -Destination (Join-Path $runtime 'python.exe') -Force
        Seal (Join-Path $runtime 'python.exe') $false
        $held = StartChild $probe ('hold "{0}"' -f $shared) $false 'preflight-public-inventory'
        Line $held 'ready'
        Send $client @{operation='preflight';candidate=$candidate}
        foreach ($check in @('ordinary-account-inspects-exact-selected-storage-without-mutation',
                            'ordinary-windows-preparation-excludes-startup-and-storage-then-releases',
                            'failed-windows-preparation-retains-partial-custody-without-replay',
                            'private-candidate-refused','rejected-release-preserves-storage-and-registration',
                            'unsettled-runtime-postponed','prior-update-hold-preserved')) {
            Line $client $check 90000
            Record $check
        }
        Line $client 'preflight-checked'
        $held.Process.StandardInput.WriteLine('release'); $held.Process.StandardInput.Flush()
        Line $held 'public-inventory-unchanged'; Finished $held
        Send $client @{operation='storage-transfer'}
        Line $client 'ordinary-process-storage-transfer-checks-passed' 90000
        Record 'ordinary-windows-storage-admission-transfer-between-processes'
        Send $client @{operation='service-resume'}
        Line $client 'ordinary-process-service-resume-checks-passed' 90000
        Record 'ordinary-windows-service-resume-preserves-listeners-and-private-custody'
        Send $client @{operation='listener-transfer'}
        Line $client 'ordinary-process-listener-transfer-checks-passed' 90000
        Record 'ordinary-windows-supervisor-listener-transfer-between-processes'
        # Administrator-owned pending record, with the same read/write ownership
        # and FILE_SHARE_READ lifetime as the native reservation. No file replacement.
        foreach ($mode in @('retirement','removal-retirement')) {
            $id = 'b9e6149a-8324-4fab-aa59-037e3fe1a955'
            $digest = 'a'*64
            if ($mode -ceq 'removal-retirement') {
                $prefix = "branespace.windows_package_retirement.v1`n"+$id+"`n"+('a'*64)+"`n"+$shared+"`n"
                $hash = [Security.Cryptography.SHA256]::Create()
                try { $digest = -join ($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($prefix)) | ForEach-Object {$_.ToString('x2')}) }
                finally { $hash.Dispose() }
            }
            $reservation = Join-Path $env:ProgramFiles ('.'+[IO.Path]::GetFileName($shared)+'.branespace-update-pending')
            $request = "branespace.windows_package_reservation.v1`n"+$id+"`n"+$digest+"`n"
            [IO.File]::WriteAllBytes($reservation,[Text.Encoding]::ASCII.GetBytes($request))
            Seal $reservation $false
            $reservationWriter = [IO.FileStream]::new($reservation,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::Read)
            Send $client @{operation=$mode}
            $expected = if ($mode -ceq 'retirement') {'ordinary-process-retirement-checks-passed'} else {'ordinary-running-removal-checks-passed'}
            Line $client $expected 90000
            $reservationWriter.Dispose(); $reservationWriter = $null
            if ([IO.File]::ReadAllText($reservation) -cne $request) { throw 'Retirement modified the protected pending record.' }
            Remove-Item -LiteralPath $reservation -Force
            $reservation = $null
            if ($mode -ceq 'retirement') { Record 'ordinary-windows-supervisor-retires-after-exact-listener-receipt-with-reservation' }
            else { Record $expected }
        }
    }
    if ($Scope -in @('preparation','completion','pending','early')) {
        Send $client @{operation='prepare-storage'}
        Line $client 'ordinary-owner-stopped-storage-prepared' 90000
        Record 'ordinary-owner-stopped-storage-prepared'
    }
    # Construct one authenticated R&D package. Its explicit Python sitecustomize
    # substitutes only release-byte/runtime admission, as the internal fixture
    # above does. Native verification, extraction and private storage remain real.
    $content = Join-Path $work 'candidate-content'
    $null = New-Item -ItemType Directory -Path $content,$payload
    Copy-Item -LiteralPath $bin,$runtime -Destination $content -Recurse
    $release = Join-Path $content 'release'; $null = New-Item -ItemType Directory -Path $release
    $utf8 = [Text.UTF8Encoding]::new($false)
    $compatibility = Join-Path $release 'shell-compatibility.json'
    [IO.File]::WriteAllText($compatibility,"Disposable R&D compatibility bytes`n",$utf8)
    $candidateRuntime = Join-Path $content 'runtime'
    $candidatePth = @('.',(Join-Path $env:pythonLocation 'Lib'),(Join-Path $env:pythonLocation 'DLLs'),(Join-Path $env:pythonLocation 'Lib/site-packages'),(Get-Location).Path,'import site') -join "`r`n"
    [IO.File]::WriteAllText((Join-Path $candidateRuntime 'python314._pth'),$candidatePth+"`r`n",$utf8)
    [IO.File]::WriteAllText((Join-Path $candidateRuntime 'sitecustomize.py'),
        ("from tests.unit.release.web_shell_delivery.windows_package.owner_preflight_fixture import native_candidate_substitutions`nnative_candidate_substitutions(fail_stopped_checkpoint={0})`n" -f $(if ($Scope -ceq 'early') {'True'} else {'False'})),$utf8)
    Add-Type -AssemblyName System.IO.Compression
    $zip = Join-Path $payload 'application.zip'
    # .NET Framework CreateFromDirectory emits Windows separators. Use the
    # canonical package format also exercised by extract_probe.ps1.
    $output=[IO.File]::Open($zip,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    $archive=$null
    try {
        $archive=[IO.Compression.ZipArchive]::new($output,[IO.Compression.ZipArchiveMode]::Create,$true)
        foreach ($file in Get-ChildItem -LiteralPath $content -File -Recurse) {
            $name=$file.FullName.Substring($content.Length+1).Replace('\','/')
            if ($name.Contains('\') -or $name.StartsWith('/')) { throw 'Noncanonical fixture archive name.' }
            $entry=$archive.CreateEntry($name,[IO.Compression.CompressionLevel]::Optimal)
            $source=[IO.File]::OpenRead($file.FullName)
            try {
                $destination=$entry.Open()
                try { $source.CopyTo($destination,65536) } finally { $destination.Dispose() }
            } finally { $source.Dispose() }
        }
    } finally { if ($null -ne $archive) { $archive.Dispose() }; $output.Dispose() }
    Write-Host 'preflight-fixture-canonical-archive-written'
    $installer = Join-Path $payload 'BranespaceInstaller.exe'
    Copy-Item -LiteralPath (Join-Path $installerBuild 'BranespaceInstaller.exe') -Destination $installer
    $doc = [ordered]@{schema='branespace.windows_download.v1';version='0.1.0';architecture='x86_64'
        compatibility_sha256=(Get-FileHash $compatibility -Algorithm SHA256).Hash.ToLowerInvariant()
        archive_sha256=(Get-FileHash $zip -Algorithm SHA256).Hash.ToLowerInvariant();archive_bytes=(Get-Item $zip).Length
        installer_sha256=(Get-FileHash $installer -Algorithm SHA256).Hash.ToLowerInvariant();installer_bytes=(Get-Item $installer).Length}
    $manifest=Join-Path $payload 'payload.json'; $catalog=Join-Path $payload 'payload.cat'
    [IO.File]::WriteAllText($manifest,($doc|ConvertTo-Json -Compress)+"`n",$utf8)
    $null=Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
    $null=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $certificate -HashAlgorithm SHA256
    $sha=[Security.Cryptography.SHA256]::Create()
    try { $pin=[BitConverter]::ToString($sha.ComputeHash($certificate.RawData)).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
    foreach ($file in Get-ChildItem -LiteralPath $payload -File) { Seal $file.FullName $false }
    Seal $payload $true
    $preflights = if ($Scope -in @('preparation','completion','pending','early')) {@()} else {@('valid','busy','changed')}
    foreach ($scenario in $preflights) {
        $id=[guid]::NewGuid().ToString(); $destination=$shared+'-materialized-'+$scenario
        $materializations.Add($destination)
        $arguments='preflight "{0}" {1} {2} "{3}" "{4}" {5} {6} {7} {8} {9} {10}' -f $shared,$account.Sid.Value,$id,$payload,$destination,$doc.version,$doc.compatibility_sha256,$doc.archive_sha256,$doc.archive_bytes,$pin,$scenario
        $server=StartChild $probe $arguments $false ('authenticated-preflight-'+$scenario)
        Line $server 'candidate-ready' 45000
        AwaitOwnerListener $server $id
        Send $client @{operation='native-preflight';candidate=$destination;id=$id;scenario=$scenario}
        Line $client 'native-owner-command-returned' 60000
        if (-not $server.Process.WaitForExit(30000)) { throw 'Native coordinator did not settle before public observation.' }
        Send $client @{operation='owner-scope-released';id=$id}
        Line $client 'native-preflight-checked' 60000
        Line $server $(if ($scenario -ceq 'valid') {'preflight-result=1'} else {'preflight-result=-1'})
        Finished $server
        Record ('authenticated-native-candidate-private-storage-preflight-'+$scenario)
    }
    $oldInventory=@{}
    foreach ($file in Get-ChildItem -LiteralPath $shared -File -Recurse) { $oldInventory[$file.FullName.Substring($shared.Length+1)]=(Get-FileHash -LiteralPath $file.FullName).Hash }
    $preparations = switch ($Scope) {
        'completion' {@('complete')}
        'pending' {@('retain-published','complete')}
        'early' {@('early-stop','complete')}
        'inspection' {@()}
        'preparation' {@('valid','disconnect','unreserved','stop')}
        default {@('valid','disconnect','unreserved','stop','complete')}
    }
    $retainedUpdate=$null; $retainedTask=$null; $retainedTaskXml=$null
    foreach ($scenario in $preparations) {
        $id=if ($Scope -in @('pending','early') -and $scenario -ceq 'complete') {$retainedUpdate} else {[guid]::NewGuid().ToString()}; $destination=$shared+'-materialized-preparation-'+$scenario
        if ($scenario -ceq 'complete') {$destination=$shared+'.branespace-worker.'+$id}
        $materializations.Add($destination)
        $materializations.Add($shared+'.branespace-next.'+$id)
        if ($scenario -ceq 'complete') {
            $receipt=$shared+'.branespace-completed.'+$id
            $completionFiles.Add($receipt); $completionFiles.Add($receipt+'.files')
        }
        $arguments='prepare "{0}" {1} {2} "{3}" "{4}" {5} {6} {7} {8} {9} {10}' -f $shared,$account.Sid.Value,$id,$payload,$destination,$doc.version,$doc.compatibility_sha256,$doc.archive_sha256,$doc.archive_bytes,$pin,$scenario
        if ($scenario -ceq 'complete') {
            $operation=if ($Scope -in @('pending','early')) {'repair'} else {'update'}
            $arguments='{0} "{1}" {2} {3} x86_64 {4} {5} {6} {7}' -f $operation,$shared,$id,$doc.version,$doc.compatibility_sha256,$doc.archive_sha256,$doc.archive_bytes,$pin
            $server=StartChild $installer $arguments $false 'product-installer-command-update'
        } else {
            $server=StartChild $probe $arguments $false ('authenticated-preparation-'+$scenario)
        }
        Line $server 'candidate-ready' 45000
        $transport=$id
        $ownerOperation='native-prepare'
        if ($Scope -in @('pending','early') -and $scenario -ceq 'complete') {
            $line=$server.Process.StandardOutput.ReadLineAsync()
            if (-not $line.Wait(10000) -or $line.Result -cnotmatch '^repair-attempt=([0-9a-f-]{36})$') {throw 'Missing fresh repair transport.'}
            $transport=$Matches[1]
            if ([guid]::ParseExact($transport,'D').ToString() -cne $transport -or $transport -ceq $id) {throw 'Repair reused an earlier attempt.'}
            $destination=$shared+'.branespace-worker.'+$transport
            $materializations.Add($destination)
            $ownerOperation='native-recover'
        }
        AwaitOwnerListener $server $transport
        Send $client @{operation=$ownerOperation;candidate=$destination;id=$id;transport=$transport;scenario=$scenario}
        Line $client 'native-owner-command-returned' $(if ($scenario -ceq 'complete') {190000} else {60000})
        if (-not $server.Process.WaitForExit(30000)) { throw 'Native coordinator did not settle before public observation.' }
        Send $client @{operation='owner-scope-released';id=$id}
        if ($scenario -ceq 'valid') {
            Line $client 'native-preparation-cancelled-with-private-data-unchanged' 60000
            Line $server 'preparation-result=1' 60000
            Finished $server
            Record 'authenticated-native-preparation-cancellation-private-custody-and-task-cleanup'
        } else {
            if ($scenario -in @('stop','complete','retain-published','early-stop')) {
                if ($scenario -ceq 'complete') {
                    # Observe each independent repair check, rather than charging
                    # five complete inspect/apply calls to one opaque wait. The
                    # job/step deadlines and each individual wait remain bounded.
                    foreach ($phase in @('initial-state','completed-inspection','interrupted-inspection','private-completion','completed-readback','explicit-completed-readback','unchanged-state','finished')) {
                        Line $client ('native-private-repair-'+$phase) 60000
                    }
                }
                Line $client $(if ($scenario -ceq 'complete') {'native-stopped-private-update-completed-with-state-unchanged'} elseif ($scenario -ceq 'retain-published') {'native-preparation-published-retained-with-private-data-unchanged'} elseif ($scenario -ceq 'early-stop') {'native-preparation-early-stop-retained-with-private-data-unchanged'} else {'native-preparation-stop-retained-with-private-data-unchanged'}) 60000
                Line $server $(if ($scenario -ceq 'complete') {if ($Scope -in @('pending','early')) {'update-repair-complete'} else {'update-complete'}} elseif ($scenario -ceq 'retain-published') {'preparation-published-and-reservation-retained=1'} elseif ($scenario -ceq 'early-stop') {'preparation-early-stop-reservation-retained=1'} else {'preparation-stopped-and-reservation-retained=1'}) 60000
            } elseif ($scenario -ceq 'unreserved') {
                Line $client 'native-preparation-unreserved-cancelled-with-private-data-unchanged' 60000
                Line $server 'preparation-unreserved-stop-refused=1' 60000
            } else {
                Line $client 'native-preparation-disconnect-cancelled-with-private-data-unchanged' 60000
                Line $server 'preparation-disconnected-after-ready=1' 60000
            }
            Finished $server
            # The product must retain this unconfirmed task. Only this fixture,
            # after its separate private-custody verification, retires it.
            $scheduler=New-Object -ComObject 'Schedule.Service'
            $scheduler.Connect(); $folder=$scheduler.GetFolder('\')
            $path=UpdateTaskPath $account.Sid.Value $transport
            if ($ownerOperation -ceq 'native-recover') {$path=$path.Replace('package-update.','package-repair.')}
            if ($scenario -ceq 'complete') {
                if (@($folder.GetTasks(1) | Where-Object {$_.Path -ceq $path}).Count -ne 0) {
                    throw 'Confirmed completion did not remove its exact participant task.'
                }
            } else {
                $task=$folder.GetTask($path)
                if ($task.State -eq 4 -or @($scheduler.GetRunningTasks(1) | Where-Object {$_.Path -ceq $path}).Count -ne 0 -or
                    $task.Definition.Actions.Count -ne 1 -or
                    $task.Definition.Actions.Item(1).Path -cne ($destination+'\bin\Branespace.exe') -or
                    $task.Definition.Actions.Item(1).Arguments -cne ('--branespace-package-update '+$id)) {
                    throw 'Unconfirmed disposable preparation task has unexpected live state or definition.'
                }
                [ordered]@{request_id=$id;state=$task.State;xml=$task.Xml;security=$task.GetSecurityDescriptor(5)} |
                    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $work ('retained-preparation-task-'+$scenario+'.json'))
                if ($scenario -in @('retain-published','early-stop')) {
                    $retainedTask=$path; $retainedTaskXml=$task.Xml; $retainedUpdate=$id
                } else {$folder.DeleteTask($path,0)}
            }
            if ($scenario -in @('stop','complete','retain-published','early-stop')) {
                $marker = Join-Path $env:ProgramFiles ('.'+[IO.Path]::GetFileName($shared)+'.branespace-update-pending')
                $retained = [IO.File]::ReadAllText($(if ($scenario -ceq 'complete') {$receipt} else {$marker}))
                if ($retained -cnotmatch ('\Abranespace\.windows_package_reservation\.v1\n'+$id+'\n[0-9a-f]{64}\n\z')) { throw 'Native stop hold changed.' }
                [IO.File]::WriteAllText((Join-Path $work 'retained-stop-reservation.txt'),$retained)
                if ($scenario -ceq 'complete') {
                    $previous=$shared+'.branespace-previous.'+$id
                    $exchange=$shared+'.branespace-exchange.'+$id
                    $materializations.Add($previous); $materializations.Add($exchange)
                    if ([IO.Directory]::Exists($shared+'.branespace-next.'+$id) -or
                        -not [IO.Directory]::Exists($previous) -or @(Get-ChildItem -LiteralPath $exchange).Count -ne 0 -or
                        [IO.File]::Exists($marker) -or [IO.File]::Exists($marker+'.files') -or
                        -not [IO.File]::ReadAllText($receipt+'.files').EndsWith("complete-files`n")) { throw 'Completion layout/journal mismatch.' }
                    if (@(Get-ChildItem -LiteralPath $previous -File -Recurse).Count -ne $oldInventory.Count) { throw 'Retained tree file count changed.' }
                    foreach ($relative in $oldInventory.Keys) {
                        if ($oldInventory[$relative] -cne (Get-FileHash -LiteralPath (Join-Path $previous $relative)).Hash) { throw 'Retained application bytes changed.' }
                    }
                    $newFiles=@(Get-ChildItem -LiteralPath $content -File -Recurse)
                    if (@(Get-ChildItem -LiteralPath $shared -File -Recurse).Count -ne $newFiles.Count) { throw 'Published tree file count changed.' }
                    foreach ($file in $newFiles) {
                        $relative=$file.FullName.Substring($content.Length+1)
                        if ((Get-FileHash -LiteralPath $file.FullName).Hash -cne (Get-FileHash -LiteralPath (Join-Path $shared $relative)).Hash) { throw 'Published authenticated bytes changed.' }
                    }
                    foreach ($tree in @($shared,$previous)) {
                        $hold=Join-Path ([IO.Path]::GetDirectoryName($tree)) ('.'+[IO.Path]::GetFileName($tree)+'.branespace-update-pending')
                        if ($tree -ceq $previous -and [IO.File]::ReadAllText($hold) -cne $retained) { throw 'Retained startup reservation changed.' }
                        $entry=StartChild (Join-Path $tree 'bin/BranespaceService.exe') ('lease "{0}"' -f $tree) $true 'file-completion-lease'
                        $expected=$(if ($tree -ceq $shared) {0} else {75})
                        if (-not $entry.Process.WaitForExit(10000) -or $entry.Process.ExitCode -ne $expected) { throw 'Native file completion lease mismatch.' }
                        $entry.Process.Dispose(); $entry.Closed=$true
                    }
                    Copy-Item -LiteralPath ($receipt+'.files') -Destination (Join-Path $work 'retained-publication-journal.txt')
                    if ($Scope -in @('pending','early')) {
                        $oldTask=$folder.GetTask($retainedTask)
                        if ($oldTask.Xml -cne $retainedTaskXml -or $oldTask.State -eq 4 -or
                            @($scheduler.GetRunningTasks(1) | Where-Object {$_.Path -ceq $retainedTask}).Count -ne 0) {throw 'Repair changed the uncertain original task.'}
                        $folder.DeleteTask($retainedTask,0)
                        Record 'product-installer-explicit-repair-preserved-original-task-and-finished-private-admission'
                    } else {Record 'product-installer-command-authenticated-stopped-update-and-native-task-settlement'}
                } elseif ($scenario -ceq 'retain-published') {
                    Record 'native-publication-retained-before-storage-admission'
                } elseif ($scenario -ceq 'early-stop') {
                    Record 'native-checkpoint-retained-after-private-stop-before-backup-or-file-move'
                } else {
                    # Explicit teardown of this data-free stopped fixture only.
                    Remove-Item -LiteralPath ($marker+'.files') -Force
                    Remove-Item -LiteralPath $marker -Force
                    Send $client @{operation='fixture-stop-hold-removed';id=$id}
                    Line $client 'native-stop-public-registration-unchanged'
                    Record 'authenticated-native-stop-retained-private-journal-and-reservation'
                }
            } elseif ($scenario -ceq 'unreserved') {
                Record 'native-stop-without-exact-reservation-refused'
            } else {
                Record 'installer-disconnect-cancelled-private-custody-and-retained-unconfirmed-task'
            }
        }
    }
    Send $client @{operation='finish'}
    Line $client 'ordinary-owner-cleanup-complete'
    Finished $client
    Write-Host $client.Errors.Result # Closed temporary-directory and first-task timing diagnostics.
    Record 'private-task-and-public-registration-removed-without-starting-runtime'
    $result.passed = $true
} catch {
    $result.error = $_.Exception.ToString()
    Write-Host ('preflight-fixture-failure: '+$result.error)
    throw
} finally {
    if ($null -ne $reservationWriter) { $reservationWriter.Dispose() }
    if ($null -ne $reservation -and [IO.File]::Exists($reservation)) { Remove-Item -LiteralPath $reservation -Force }
    foreach ($child in $children) {
        if (-not $child.Closed) {
            if (-not $child.Process.HasExited) { $child.Process.Kill(); $null=$child.Process.WaitForExit(5000) }
            if ($child.Errors.Wait(2000)) { Write-Host $child.Errors.Result }
            Write-Host ('unfinished-fixture role={0} exit={1}' -f $child.Role,$child.Process.ExitCode)
            Write-Host $child.Process.StandardOutput.ReadToEnd()
            $child.Process.Dispose()
        }
    }
    foreach ($account in $accounts) {
        $actual = Get-LocalUser -SID $account.Sid -ErrorAction SilentlyContinue
        if ($null -ne $actual -and $actual.Name -ceq $account.Name) { Remove-LocalUser -SID $account.Sid }
        $account.Password.Dispose()
    }
    if ($null -ne $certificate) {
        if ($null -ne $store) { $store.Remove($certificate); $store.Close() }
        Remove-Item -LiteralPath ('Cert:\CurrentUser\My\'+$certificate.Thumbprint) -DeleteKey -Force -Confirm:$false
        $result['disposable_certificate_removed']=$true
    }
    foreach ($path in $completionFiles) {
        if ([IO.File]::Exists($path)) {
            Copy-Item -LiteralPath $path -Destination (Join-Path $work ([IO.Path]::GetFileName($path)))
            Remove-Item -LiteralPath $path -Force
        }
    }
    foreach ($path in $materializations) {
        if ([IO.Directory]::Exists($path)) { Remove-Item -LiteralPath $path -Recurse -Force }
        $hold=Join-Path ([IO.Path]::GetDirectoryName($path)) ('.'+[IO.Path]::GetFileName($path)+'.branespace-update-pending')
        if ([IO.File]::Exists($hold)) { Remove-Item -LiteralPath $hold -Force }
    }
    if ([IO.Directory]::Exists($payload)) { Remove-Item -LiteralPath $payload -Recurse -Force }
    if ([IO.Directory]::Exists($shared)) { Remove-Item -LiteralPath $shared -Recurse -Force }
    if ([IO.Directory]::Exists($candidate)) { Remove-Item -LiteralPath $candidate -Recurse -Force }
    $report = $result | ConvertTo-Json -Depth 4
    $report | Set-Content -LiteralPath (Join-Path $work 'result.json')
    Write-Host $report
    # Expected native refusals are asserted at their call sites. Report success
    # only after all scenarios and cleanup finish, not the last refusal's code.
    if ($result.passed) {$global:LASTEXITCODE=0}
}
