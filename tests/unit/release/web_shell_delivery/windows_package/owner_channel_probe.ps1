#Requires -Version 5.1
# Native transport rehearsal only; no instance, database or application update.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_WINDOWS_OWNER_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the explicitly enabled disposable Windows CI runner.'
}
$work = Join-Path $env:RUNNER_TEMP ('brane-owner-channel-' + [Guid]::NewGuid().ToString('N'))
$shared = Join-Path $env:ProgramFiles ('BranespaceOwnerRnD-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work
$accounts = @()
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
    $admin = New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')
    $acl.SetOwner($admin)
    foreach ($value in @('S-1-5-32-544','S-1-5-18','S-1-5-32-545')) {
        $sid = New-Object Security.Principal.SecurityIdentifier($value)
        $rights = if ($value -ceq 'S-1-5-32-545') {[Security.AccessControl.FileSystemRights]::ReadAndExecute} else {[Security.AccessControl.FileSystemRights]::FullControl}
        $null = $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($sid,$rights,[Security.AccessControl.AccessControlType]::Allow)))
    }
    if ($directory) { [IO.Directory]::SetAccessControl($path,$acl) } else { [IO.File]::SetAccessControl($path,$acl) }
}
function StartProbe([string]$mode, [string]$sid, [string]$id, [string]$scenario, [int]$account=-1) {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = Join-Path $shared 'OwnerChannelProbe.exe'
    $start.Arguments = '{0} {1} {2} {3}' -f $mode,$sid,$id,$scenario
    $start.WorkingDirectory = [Environment]::SystemDirectory
    $start.EnvironmentVariables.Clear()
    $start.EnvironmentVariables['SYSTEMROOT'] = [IO.Directory]::GetParent([Environment]::SystemDirectory).FullName
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true; $start.RedirectStandardError = $true
    $start.RedirectStandardInput = ($mode -ceq 'access-server' -or $scenario -ceq 'silent')
    if ($account -ge 0) {
        $start.Domain = '.'; $start.UserName = $accounts[$account].Name
        $start.Password = $accounts[$account].Password; $start.LoadUserProfile = $true
    }
    # .NET Framework takes redirected stdin's encoding from Console at Start,
    # including its preamble. The native fixture protocol is plain UTF-8 bytes.
    $priorEncoding = [Console]::InputEncoding
    try {
        [Console]::InputEncoding = [Text.UTF8Encoding]::new($false, $true)
        $process = [Diagnostics.Process]::Start($start)
    } finally { [Console]::InputEncoding = $priorEncoding }
    $child = [pscustomobject]@{Process=$process; Errors=$process.StandardError.ReadToEndAsync(); Closed=$false; Role=($mode+'-'+$scenario)}
    $children.Add($child)
    if ($start.RedirectStandardInput -and $process.StandardInput.Encoding.GetPreamble().Length -ne 0) {
        throw 'Inert fixture stdin unexpectedly contains an encoding preamble.'
    }
    return $child
}
function Ready($child) {
    $line = $child.Process.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(10000) -or $line.Result -cne 'ready') {
        $text = if ($line.IsCompleted) { $line.Result } else { 'deadline' }
        throw ('Native listener was not ready: {0}, {1}' -f $child.Role,$text)
    }
}
function Finished($child) {
    if (-not $child.Process.WaitForExit(10000)) { throw ('Native fixture deadline: ' + $child.Role) }
    $output = $child.Process.StandardOutput.ReadToEnd()
    if ($child.Role.StartsWith('access-client-')) { Write-Host $output }
    if (-not $child.Errors.Wait(2000)) { throw 'Native fixture diagnostics did not settle.' }
    $code = $child.Process.ExitCode
    [IO.File]::WriteAllText((Join-Path $work ($child.Process.Id.ToString()+'.log')), $output+$child.Errors.Result)
    $child.Process.Dispose(); $child.Closed = $true
    if ($code -ne 0) { throw ('Native {0}: exit={1}; output={2}; errors={3}' -f $child.Role,$code,$output,$child.Errors.Result) }
}
try {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $vs) { throw 'A native C compiler is required.' }
    $developer = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
    $custody = (Resolve-Path './tools/web_shell/windows/custody').Path
    $probe = (Resolve-Path './tests/unit/release/web_shell_delivery/windows_package/owner_channel_probe.c').Path
    $build = Join-Path $work 'build.cmd'
    $command = @(
        '@echo off',
        ('call "{0}" -no_logo -arch=amd64 -host_arch=amd64' -f $developer),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DBRANESPACE_OWNER_CHANNEL_TRACE /DUNICODE /D_UNICODE /I"{0}" "{0}\owner_channel.c" "{0}\application_files.c" "{1}" advapi32.lib /Fe:"{2}\OwnerChannelProbe.exe" /Fo:"{2}\\"' -f $custody,$probe,$work),
        'exit /b %errorlevel%'
    ) -join "`r`n"
    [IO.File]::WriteAllText($build,$command,[Text.ASCIIEncoding]::new())
    & $env:ComSpec /d /c $build
    if ($LASTEXITCODE -ne 0) { throw 'Native channel compilation failed.' }
    $null = New-Item -ItemType Directory -Path $shared
    $exe = Join-Path $shared 'OwnerChannelProbe.exe'
    Copy-Item -LiteralPath (Join-Path $work 'OwnerChannelProbe.exe') -Destination $exe
    Seal $exe $false
    Seal $shared $true
    for ($i=0; $i -lt 2; $i++) {
        $name = 'brn' + [guid]::NewGuid().ToString('N').Substring(0,12)
        $random = New-Object byte[] 32
        $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $generator.GetBytes($random) } finally { $generator.Dispose() }
        $password = ConvertTo-SecureString ('Aa1!'+[Convert]::ToBase64String($random)) -AsPlainText -Force
        $account = New-LocalUser -Name $name -Password $password -AccountNeverExpires -PasswordNeverExpires -Description 'Disposable Branespace native owner channel'
        Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $account
        $accounts += @{Name=$name; Sid=$account.SID; Password=$password}
    }
    # Profile creation is OS account setup, not time in an established channel.
    # Finish it for both accounts before beginning either five-second exchange.
    for ($i=0; $i -lt 2; $i++) {
        Finished (StartProbe 'cannot-listen' $accounts[$i].Sid.Value ([guid]::NewGuid().ToString()) 'ordinary' $i)
    }
    Record 'ordinary-owner-profiles-ready-with-no-listener-authority'
    # Compare inert pipes before the product path; no protocol or private state.
    foreach ($mask in @('120003','120083','12000b','120103','120183','1f01ff')) {
        $id = [guid]::NewGuid().ToString()
        $sid = $accounts[0].Sid.Value
        $server = StartProbe 'access-server' $sid $id $mask
        Ready $server
        # Exercise launch latency beyond the previous one-second fixture sleep.
        if ($mask -ceq '1f01ff') { Start-Sleep -Milliseconds 1500 }
        Finished (StartProbe 'access-client' $sid $id $mask 0)
        $server.Process.StandardInput.WriteLine('release')
        $server.Process.StandardInput.Flush()
        Finished $server
    }
    Record 'inert-access-probe-retains-listener-until-client-completes'
    for ($i=0; $i -lt 2; $i++) {
        $id = [guid]::NewGuid().ToString()
        $sid = $accounts[$i].Sid.Value
        $server = StartProbe 'server' $sid $id 'exchange'
        Ready $server
        Finished (StartProbe 'raw' $sid $id 'foreign' (1-$i))
        Finished (StartProbe 'raw' $sid $id 'low' $i)
        $client = StartProbe 'client' $sid $id 'exchange' $i
        Finished $client
        Finished $server
    }
    Record 'two-ordinary-owners-exchange-maximum-frames-with-only-the-administrator'
    Record 'foreign-account-low-integrity-access-and-duplicate-listeners-refused'
    foreach ($scenario in @('silent','impersonation','elevated','partial','oversized','empty','deadline')) {
        $id = [guid]::NewGuid().ToString()
        $sid = $accounts[0].Sid.Value
        $server = StartProbe 'server' $sid $id $scenario
        Ready $server
        $mode = if ($scenario -ceq 'deadline') {'client'} else {'raw'}
        $account = if ($scenario -ceq 'elevated') {-1} else {0}
        $client = StartProbe $mode $sid $id $scenario $account
        if ($scenario -ceq 'silent') {
            Ready $client
            $server.Process.StandardInput.WriteLine('accept'); $server.Process.StandardInput.Flush()
            Finished $server
            $client.Process.StandardInput.WriteLine('release'); $client.Process.StandardInput.Flush()
            Finished $client
        } else {
            Finished $client
            Finished $server
        }
        Record ('closed-channel-refuses-' + $scenario + '-without-replay')
    }
    $id = [guid]::NewGuid().ToString()
    $sid = $accounts[0].Sid.Value
    $server = StartProbe 'rogue' $sid $id 'reject' 0
    Ready $server
    Finished (StartProbe 'client' $sid $id 'reject' 0)
    Finished $server
    Record 'ordinary-owned-forged-listener-rejected-before-any-payload'
    Finished (StartProbe 'client' $sid ([guid]::NewGuid().ToString()) 'reject' 0)
    Finished (StartProbe 'cannot-listen' $sid 'not-a-request-id' 'invalid')
    Record 'missing-and-malformed-requests-create-no-channel'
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
    foreach ($account in $accounts) {
        $actual = Get-LocalUser -SID $account.Sid -ErrorAction SilentlyContinue
        if ($null -ne $actual -and $actual.Name -ceq $account.Name) { Remove-LocalUser -SID $account.Sid }
        $account.Password.Dispose()
    }
    if ([IO.Directory]::Exists($shared)) { Remove-Item -LiteralPath $shared -Recurse -Force }
    $report = $result | ConvertTo-Json -Depth 4
    $report | Set-Content -LiteralPath (Join-Path $work 'result.json')
    Write-Host $report
}
