#Requires -Version 5.1
<# Generated explicit-release Windows bootstrap. The initial script/source is a
trust input; downloading a feed cannot select a signer or a command to execute. #>
[CmdletBinding()]
# COMMAND_PARAMETERS
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$uninstall=$Action -eq 'Uninstall'
$repair=$Action -eq 'Repair'
$requireExistingApplication=$false
if ($repair -and $PSBoundParameters.ContainsKey('RepairRequestId')) {
    if ($RepairRequestId -cnotmatch '\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z') {
        throw 'The supplied repair request ID is invalid.'
    }
} elseif ($PSBoundParameters.ContainsKey('RepairRequestId')) {
    throw 'RepairRequestId is accepted only with -Action Repair.'
}
# RELEASE_PINS
function Get-BranespaceVerifiedPayload {
# EMBEDDED_VERIFIER
}
if ($env:OS -cne 'Windows_NT') {throw 'Use the Windows PowerShell installer on Windows.'}
if (-not $ApplicationDirectory) {$ApplicationDirectory=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Branespace'}
if ($ApplicationDirectory -cne [IO.Path]::GetFullPath($ApplicationDirectory) -or
    $ApplicationDirectory -match '["\r\n]' -or $ApplicationDirectory.EndsWith('\')) {
    throw 'Choose an absolute application directory without a trailing separator.'
}
# PENDING_STATUS
# TRANSACTION_START
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
try {
    $principal=[Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this installation from an administrator PowerShell window. Branespace instances run under their ordinary accounts.'
    }
} finally {$identity.Dispose()}
if (-not ('Branespace.BootstrapStagingV2' -as [type])) {
    Add-Type -TypeDefinition @'
# EMBEDDED_STAGING
'@
}
if (-not [Branespace.BootstrapStagingV2]::SupportedHost($ExpectedArchitecture)) {
    throw ('This download requires 64-bit PowerShell on Windows '+$ExpectedArchitecture+'.')
}
if ($Action -eq 'Install' -and -not [IO.Directory]::Exists($ApplicationDirectory)) {
    # The packaged vector index imports this system DLL. Check the host without
    # loading code into the administrator's PowerShell process.
    $cppRuntime=[IO.Path]::Combine([Environment]::SystemDirectory,'msvcp140.dll')
    if (-not [IO.File]::Exists($cppRuntime)) {
        $redistributable=if ($ExpectedArchitecture -ceq 'arm64') {'https://aka.ms/vc14/vc_redist.arm64.exe'} else {'https://aka.ms/vc14/vc_redist.x64.exe'}
        throw ('Branespace needs the Microsoft Visual C++ v14 Redistributable for '+$ExpectedArchitecture+'. ' +
            'Windows is missing MSVCP140.dll. Download '+$redistributable+' ' +
            'from Microsoft, run it, and choose Install or Repair. Then rerun this Branespace installation. ' +
            'For an offline PC, transfer the Microsoft installer from another computer.')
    }
}
if ($PayloadDirectory) {$PayloadDirectory=[IO.Path]::GetFullPath($PayloadDirectory)}
$staging=$null;$verified=$null;$process=$null;$client=$null;$handler=$null
$nativeCompleted=$false;$workspace=''
$deliveryInputs=[Collections.Generic.List[IDisposable]]::new()
$temporaryNames=[Collections.Generic.List[string]]::new()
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
    $staging=[Branespace.BootstrapStagingV2]::new();$workspace=$staging.Root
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
# ACQUIRE_MANIFEST
# MANIFEST_SELECTION
    Copy-BranespaceInput 'payload.cat' 16777216
    Copy-BranespaceInput 'BranespaceInstaller.exe' 67108864
    if (-not $uninstall) {Copy-BranespaceInput 'application.zip' $ExpectedArchiveBytes $ExpectedArchiveBytes}
    $verificationInputs=@{Directory=$workspace;ExpectedVersion=$ExpectedVersion;ExpectedArchitecture=$ExpectedArchitecture
        ExpectedCompatibilitySha256=$ExpectedCompatibilitySha256;ExpectedArchiveSha256=$ExpectedArchiveSha256
        ExpectedArchiveBytes=$ExpectedArchiveBytes;AllowedSignerSha256=$AllowedSignerSha256;RetainInputs=$true;InstallerOnly=$uninstall}
    $verified=Get-BranespaceVerifiedPayload @verificationInputs
    $scope=if ($uninstall) {'installer'} else {'payload'}
    if (-not $verified.verified -or $verified.scope -cne $scope -or $null -eq $verified.custody) {throw 'Native verification did not retain the selected inputs.'}
# VERIFIED_SELECTION
# INSTALL_OPERATION
} catch {
    if ($workspace) {Write-Warning ('Installer files retained at '+$workspace+'. Request '+$request+'.')}
    throw
} finally {
    Write-Progress -Id 1 -Activity 'Branespace installation' -Completed
    # Closing observation handles must never terminate an uncertain native update.
    if ($null -ne $process) {$process.Dispose()}
    if ($null -ne $verified -and $null -ne $verified.custody) {$verified.custody.Dispose()}
    for ($i=$deliveryInputs.Count-1;$i -ge 0;--$i) {$deliveryInputs[$i].Dispose()}
    if ($null -ne $staging) {$staging.Dispose()}
    if ($null -ne $client) {$client.Dispose()}
    if ($null -ne $handler) {$handler.Dispose()}
    if ($nativeCompleted) {
        try {
            foreach ($name in @('payload.json','payload.cat','BranespaceInstaller.exe','application.zip')) {[IO.File]::Delete((Join-Path $workspace $name))}
            foreach ($name in $temporaryNames) {[IO.File]::Delete((Join-Path $workspace $name))}
            [IO.Directory]::Delete($workspace)
        } catch {Write-Warning ('Installation completed; temporary installer files remain at '+$workspace+'.')}
    }
# COMMAND_FINISH
}
# TRANSACTION_END
