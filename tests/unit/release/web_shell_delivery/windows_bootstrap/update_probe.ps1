#Requires -Version 5.1
param([string]$Directory,[hashtable]$Selection,
      [Security.Cryptography.X509Certificates.X509Certificate2]$Certificate)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {throw 'Disposable Windows CI only.'}
# The updater prepares private NTFS directories. The runner's temp drive may use ReFS.
$work=Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) ('brane-updater-'+[guid]::NewGuid().ToString('N'))
$parent=Join-Path $env:ProgramFiles ('BranespaceUpdaterRnD-'+[guid]::NewGuid().ToString('N'))
$null=New-Item -ItemType Directory -Path $work,$parent
$acl=[Security.AccessControl.DirectorySecurity]::new()
$acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
[IO.Directory]::SetAccessControl($parent,$acl)
$baseline=@([IO.Directory]::GetDirectories($env:ProgramFiles,'BranespaceInstaller-*'))
$application=Join-Path $parent 'Branespace'
$tls=$null;$server=$null;$store=$null
$utf8=[Text.UTF8Encoding]::new($false)
$result=[ordered]@{qualified=$false;passed=$false;checks=@();instance_opened=$false;uac_rehearsed=$false}
function Sign([string]$directory) {
    $catalog=Join-Path $directory 'payload.cat'
    if ([IO.File]::Exists($catalog)) {[IO.File]::Delete($catalog)}
    $null=Microsoft.PowerShell.Security\New-FileCatalog -Path (Join-Path $directory 'payload.json') -CatalogFilePath $catalog -CatalogVersion 2
    $null=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $Certificate -HashAlgorithm SHA256
}
function InvokeUpdater([string]$name,[string]$selection,[bool]$success,[string]$required,[string]$extra='') {
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
    $start.Arguments='-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+(Join-Path $application 'desktop/update.ps1')+'" -Selection '+$selection+' '+$extra
    $start.WorkingDirectory=[Environment]::SystemDirectory
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    # Poisoned module lookup cannot load code ahead of the protected updater.
    $start.EnvironmentVariables['PSModulePath']=Join-Path $work 'untrusted-modules'
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(90000) -or -not $output.Wait(1000) -or -not $errors.Wait(1000)) {throw 'Updater fixture deadline; attempt not retried.'}
        $text=$output.Result+$errors.Result
        [IO.File]::WriteAllText((Join-Path $work ($name+'.log')),$text,$utf8)
        if (($process.ExitCode -eq 0) -ne $success -or -not $text.Contains($required)) {throw ('Updater '+$name+' exit='+$process.ExitCode+' diagnostics='+$text)}
        if (-not $success -and $text.Contains('Running authenticated')) {throw 'Refused update reached the installer.'}
    } finally {$process.Dispose()}
    $result.checks+=$name;Write-Host ('windows-updater-'+$name)
}
try {
    if (-not ('BranespaceTest.ReleaseServer' -as [type])) {Add-Type -Path (Join-Path $PSScriptRoot 'https_fixture.cs')}
    $tls=New-SelfSignedCertificate -DnsName localhost -Type SSLServerAuthentication -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
    $store=[Security.Cryptography.X509Certificates.X509Store]::new('Root','LocalMachine')
    $store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite);$store.Add($tls)
    $server=[BranespaceTest.ReleaseServer]::new($tls,(Join-Path $work 'new'))
    $server.Prefix='/downloads/windows/staging/0.1.0rc1/x86_64/2/'
    $origin='https://localhost:'+$server.Port
    & python.exe -B -m tests.unit.release.web_shell_delivery.windows_bootstrap.update_fixture --work $work --source $Directory --origin $origin --pin $Selection.AllowedSignerSha256[0]
    if ($LASTEXITCODE -ne 0) {throw 'Updater fixture preparation failed.'}
    Sign (Join-Path $work 'old');Sign (Join-Path $work 'new')
    $plan=Get-Content -LiteralPath (Join-Path $work 'selection.json') -Raw | ConvertFrom-Json
    $initial=Join-Path $work 'install.ps1'
    & python.exe -B -m tools.web_shell.windows.delivery.render --channel staging --base-url ($origin+'/old') --version $plan.old.version --architecture x86_64 --compatibility-sha256 $plan.old.compatibility_sha256 --archive-sha256 $plan.old.archive_sha256 --archive-bytes $plan.old.archive_bytes --signer-sha256 $Selection.AllowedSignerSha256[0] --output $initial
    if ($LASTEXITCODE -ne 0) {throw 'Initial bootstrap rendering failed.'}
    & $initial -ApplicationDirectory $application -PayloadDirectory (Join-Path $work 'old') | Out-Host
    $original=(Get-FileHash -LiteralPath (Join-Path $application 'distribution.json')).Hash
    $parts=$utf8.GetString([Convert]::FromBase64String($plan.selection)) | ConvertFrom-Json
    $changed=$parts.Clone();$changed[0]='0'*64
    $encoded=[Convert]::ToBase64String($utf8.GetBytes(($changed | ConvertTo-Json -Compress)))
    InvokeUpdater 'changed-settings-refused-before-acquisition' $encoded $false 'selection no longer matches'
    $thisProcess=[Diagnostics.Process]::GetCurrentProcess()
    try {$extra='-DesktopProcess '+$thisProcess.Id+' -DesktopStarted '+($thisProcess.StartTime.ToUniversalTime().ToFileTimeUtc()+1)} finally {$thisProcess.Dispose()}
    InvokeUpdater 'changed-desktop-identity-refused-before-acquisition' $plan.selection $false 'desktop process changed' $extra
    if ($server.Requests -ne 0) {throw 'Rejected selection acquired files.'}
    $changed=$parts.Clone();$changed[4]='0'*64
    $encoded=[Convert]::ToBase64String($utf8.GetBytes(($changed | ConvertTo-Json -Compress)))
    InvokeUpdater 'changed-manifest-refused-before-native-verification' $encoded $false 'differs from the reviewed update'
    if ($server.Requests -ne 1) {throw 'Changed manifest fetched additional inputs.'}
    $payload=Join-Path $work 'new'
    $saved=@{}
    foreach ($name in @('application.zip','payload.json','payload.cat')) {$saved[$name]=[IO.File]::ReadAllBytes((Join-Path $payload $name))}
    $zip=[IO.Compression.ZipFile]::Open((Join-Path $payload 'application.zip'),[IO.Compression.ZipArchiveMode]::Update)
    try {
        $entry=$zip.GetEntry('distribution.json');$entry.Delete()
        $entry=$zip.CreateEntry('distribution.json');$stream=$entry.Open()
        try {$wrong=$utf8.GetBytes('{"signer_sha256":["different"]}');$stream.Write($wrong,0,$wrong.Length)} finally {$stream.Dispose()}
    } finally {$zip.Dispose()}
    $manifest=$utf8.GetString($saved['payload.json']) | ConvertFrom-Json
    $manifest.archive_sha256=(Get-FileHash -LiteralPath (Join-Path $payload 'application.zip')).Hash.ToLowerInvariant()
    $manifest.archive_bytes=(Get-Item -LiteralPath (Join-Path $payload 'application.zip')).Length
    $raw=$utf8.GetBytes(($manifest | ConvertTo-Json -Compress)+"`n")
    [IO.File]::WriteAllBytes((Join-Path $payload 'payload.json'),$raw);Sign $payload
    $changed=$parts.Clone();$changed[4]=(Get-FileHash -LiteralPath (Join-Path $payload 'payload.json')).Hash.ToLowerInvariant();$changed[5]=$raw.Length
    $encoded=[Convert]::ToBase64String($utf8.GetBytes(($changed | ConvertTo-Json -Compress)))
    InvokeUpdater 'signed-candidate-cannot-change-update-policy' $encoded $false 'candidate changes the installed update policy'
    foreach ($name in $saved.Keys) {[IO.File]::WriteAllBytes((Join-Path $payload $name),$saved[$name])}
    if ((Get-FileHash -LiteralPath (Join-Path $application 'distribution.json')).Hash -cne $original -or [IO.File]::Exists((Join-Path $parent '.Branespace.branespace-update-pending'))) {throw 'Refused update changed the installed application.'}
    InvokeUpdater 'authenticated-selection-completes-native-update' $plan.selection $true 'updated.'
    if ([IO.File]::ReadAllText((Join-Path $application 'distribution.json')) -cne [IO.File]::ReadAllText((Join-Path $payload 'content/distribution.json')) -or
        @(Get-ChildItem -LiteralPath $parent -Filter 'Branespace.branespace-completed.*' | Where-Object {$_.Name -notlike '*.files'}).Count -ne 1 -or
        [IO.File]::Exists((Join-Path $parent '.Branespace.branespace-update-pending'))) {throw 'Native update did not publish the exact candidate and completion receipt.'}
    if ($server.Requests -ne 9 -or $server.CredentialsReceived) {throw 'Updater acquired unexpected inputs or sent credentials.'}
    $result.passed=$true
} catch {$result.error=$_.Exception.ToString();throw}
finally {
    if ($null -ne $server) {$server.Dispose()}
    if ($null -ne $tls) {
        $store.Remove($tls)
        Remove-Item -LiteralPath ('Cert:\CurrentUser\My\'+$tls.Thumbprint) -DeleteKey -Force -Confirm:$false
    }
    if ($null -ne $store) {$store.Close()}
    $result.fixture_files_retained=$parent
    $result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $work 'result.json')
    Write-Host ($result | ConvertTo-Json -Depth 4)
}
