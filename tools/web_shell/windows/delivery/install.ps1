#Requires -Version 5.1
<# Generated explicit-release Windows bootstrap. The initial script/source is a
trust input; downloading a feed cannot select a signer or a command to execute. #>
[CmdletBinding()]
param([string]$ApplicationDirectory='', [string]$PayloadDirectory='',
    [ValidateSet('Install','Uninstall','Repair')][string]$Action='Install',
    [string]$RepairRequestId='')
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$uninstall=$Action -eq 'Uninstall'
$repair=$Action -eq 'Repair'
if ($repair) {
    if ($RepairRequestId -cnotmatch '\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z') {
        throw 'Repair requires the original request ID printed by the interrupted update.'
    }
} elseif ($PSBoundParameters.ContainsKey('RepairRequestId')) {
    throw 'RepairRequestId is accepted only with -Action Repair.'
}
# RELEASE_PINS
function Get-BranespaceVerifiedPayload {
# EMBEDDED_VERIFIER
}
if ($env:OS -cne 'Windows_NT') {throw 'Use the Windows PowerShell installer on Windows.'}
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
try {
    $principal=[Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this installation from an administrator PowerShell window. Branespace instances run under their ordinary accounts.'
    }
} finally {$identity.Dispose()}
if (-not ('Branespace.BootstrapStaging' -as [type])) {
    Add-Type -TypeDefinition @'
# EMBEDDED_STAGING
'@
}
if (-not [Branespace.BootstrapStaging]::SupportedHost()) {throw 'This download requires 64-bit PowerShell on Windows x64.'}
if (-not $ApplicationDirectory) {$ApplicationDirectory=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Branespace'}
if ($ApplicationDirectory -cne [IO.Path]::GetFullPath($ApplicationDirectory) -or
    $ApplicationDirectory -match '["\r\n]' -or $ApplicationDirectory.EndsWith('\')) {
    throw 'Choose an absolute application directory without a trailing separator.'
}
if ($PayloadDirectory) {$PayloadDirectory=[IO.Path]::GetFullPath($PayloadDirectory)}
$staging=$null;$verified=$null;$process=$null;$client=$null;$handler=$null
$nativeCompleted=$false;$workspace=''
$request=if ($repair) {$RepairRequestId} else {[guid]::NewGuid().ToString()}
function Copy-BranespaceInput([string]$name,[long]$maximum,[long]$exact=0) {
    $source=$null;$output=$null;$response=$null;$cancel=[Threading.CancellationTokenSource]::new()
    try {
        $cancel.CancelAfter(600000)
        $output=$staging.Create($name)
        if ($PayloadDirectory) {
            $source=[IO.File]::Open((Join-Path $PayloadDirectory $name),[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        } else {
            $response=$client.GetAsync(($BaseUrl+'/'+$name),[Net.Http.HttpCompletionOption]::ResponseHeadersRead,$cancel.Token).GetAwaiter().GetResult()
            if ([int]$response.StatusCode -ne 200) {throw 'The release server did not return the selected file; redirects are not accepted.'}
            if ($null -ne $response.Content.Headers.ContentLength -and $response.Content.Headers.ContentLength -gt $maximum) {throw 'The release file exceeds its expected size.'}
            $source=$response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        }
        $buffer=[byte[]]::new(65536);$total=[long]0
        while ($true) {
            $count=$source.ReadAsync($buffer,0,$buffer.Length,$cancel.Token).GetAwaiter().GetResult()
            if ($count -eq 0) {break}
            if ($count -gt ($maximum-$total)) {throw 'The release file exceeds its expected size.'}
            $output.Write($buffer,0,$count);$total+=$count
        }
        if ($total -eq 0 -or ($exact -gt 0 -and $total -ne $exact)) {throw 'The release file is incomplete.'}
        $output.Flush($true)
    } finally {
        if ($null -ne $source) {$source.Dispose()}
        if ($null -ne $output) {$output.Dispose()}
        if ($null -ne $response) {$response.Dispose()}
        $cancel.Dispose()
    }
}
try {
    $staging=[Branespace.BootstrapStaging]::new();$workspace=$staging.Root
    if (-not $PayloadDirectory) {
        Add-Type -AssemblyName System.Net.Http
        $handler=[Net.Http.HttpClientHandler]::new()
        $handler.AllowAutoRedirect=$false;$handler.UseCookies=$false;$handler.UseDefaultCredentials=$false
        $handler.Credentials=$null;$handler.PreAuthenticate=$false
        $handler.SslProtocols=[Security.Authentication.SslProtocols]::Tls12
        $client=[Net.Http.HttpClient]::new($handler)
        $client.Timeout=[TimeSpan]::FromSeconds(30)
    }
    Write-Host ('Acquiring Branespace '+$ExpectedVersion+' ('+$Channel+').')
    Copy-BranespaceInput 'payload.json' 4096
    Copy-BranespaceInput 'payload.cat' 16777216
    Copy-BranespaceInput 'BranespaceInstaller.exe' 67108864
    if (-not $uninstall) {Copy-BranespaceInput 'application.zip' $ExpectedArchiveBytes $ExpectedArchiveBytes}
    $selection=@{Directory=$workspace;ExpectedVersion=$ExpectedVersion;ExpectedArchitecture=$ExpectedArchitecture
        ExpectedCompatibilitySha256=$ExpectedCompatibilitySha256;ExpectedArchiveSha256=$ExpectedArchiveSha256
        ExpectedArchiveBytes=$ExpectedArchiveBytes;AllowedSignerSha256=$AllowedSignerSha256;RetainInputs=$true;InstallerOnly=$uninstall}
    $verified=Get-BranespaceVerifiedPayload @selection
    $scope=if ($uninstall) {'installer'} else {'payload'}
    if (-not $verified.verified -or $verified.scope -cne $scope -or $null -eq $verified.custody) {throw 'Native verification did not retain the selected inputs.'}
    $operation=if ($uninstall) {'remove'} elseif ($repair) {'repair'} elseif ([IO.Directory]::Exists($ApplicationDirectory)) {'update'} else {'install'}
    $arguments=@($operation,$ApplicationDirectory,$request)
    if (-not $uninstall) {$arguments+=@($ExpectedVersion,$ExpectedArchitecture,
        $ExpectedCompatibilitySha256,$ExpectedArchiveSha256,[string]$ExpectedArchiveBytes)+$AllowedSignerSha256}
    # Only the application path needs quoting beyond inert ASCII coordinates;
    # its trailing slash and quote/control characters were rejected above.
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=Join-Path $workspace 'BranespaceInstaller.exe'
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    $start.WorkingDirectory=[Environment]::SystemDirectory
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    Write-Host ('Running authenticated Branespace '+$operation+'.')
    $process=[Diagnostics.Process]::Start($start)
    # The native command emits only fixed phase/status lines and a request UUID;
    # ordinary participants never forward private data through these streams.
    $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
    # Native phase waits remain bounded. A verified backup can legitimately take
    # longer than ten minutes; observing it must not impose a total file-size limit.
    # Cancelling this observer never kills or retries an uncertain native update.
    while (-not $process.WaitForExit(10000)) {
        Write-Progress -Id 1 -Activity ('Branespace '+$operation) -Status 'Waiting for the authenticated installer to finish.'
    }
    if (-not $output.Wait(2000) -or -not $errors.Wait(2000)) {throw 'Installer output did not settle; retain this attempt for inspection.'}
    if ($process.ExitCode -ne 0) {throw ('Native installer exit '+$process.ExitCode+': '+$errors.Result.Trim())}
    $expected=if ($uninstall) {'removal-complete-instance-data-retained'} elseif ($repair) {'update-repair-complete'} elseif ($operation -ceq 'install') {'installation-complete'} else {'update-complete'}
    if (($output.Result -split '\r?\n') -cnotcontains $expected) {throw 'Installer did not confirm completion; retain this attempt for inspection.'}
    $nativeCompleted=$true
    Write-Host ('Branespace '+$ExpectedVersion+' '+$(if ($uninstall) {'removed; instance data retained.'} elseif ($repair) {'repaired.'} elseif ($operation -ceq 'install') {'installed.'} else {'updated.'}))
    [pscustomobject]@{completed=$true;operation=$operation;request_id=$request;version=$ExpectedVersion;architecture=$ExpectedArchitecture;application=$ApplicationDirectory}
} catch {
    if ($workspace) {Write-Warning ('Installer files retained at '+$workspace+'. Request '+$request+'.')}
    throw
} finally {
    Write-Progress -Id 1 -Activity 'Branespace installation' -Completed
    # Closing observation handles must never terminate an uncertain native update.
    if ($null -ne $process) {$process.Dispose()}
    if ($null -ne $verified -and $null -ne $verified.custody) {$verified.custody.Dispose()}
    if ($null -ne $staging) {$staging.Dispose()}
    if ($null -ne $client) {$client.Dispose()}
    if ($null -ne $handler) {$handler.Dispose()}
    if ($nativeCompleted) {
        try {
            foreach ($name in @('payload.json','payload.cat','BranespaceInstaller.exe','application.zip')) {[IO.File]::Delete((Join-Path $workspace $name))}
            [IO.Directory]::Delete($workspace)
        } catch {Write-Warning ('Installation completed; temporary installer files remain at '+$workspace+'.')}
    }
}
