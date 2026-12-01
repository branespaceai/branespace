#Requires -Version 5.1
# Actual Chocolatey commands, signed inert applications and a private local feed.
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {throw 'Disposable Windows CI only.'}
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
try {
    if (-not ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {throw 'Disposable administrator runner required.'}
} finally {$identity.Dispose()}
$choco=(Get-Command choco.exe -ErrorAction Stop).Source
$application=Join-Path $env:ProgramFiles 'Branespace'
$registry=Join-Path $env:ProgramFiles '.Branespace.branespace-consumers'
$pending=Join-Path $env:ProgramFiles '.Branespace.branespace-update-pending'
$prior=@(Get-ChildItem -LiteralPath $env:ProgramFiles -Force | Where-Object {
    $_.Name -eq 'Branespace' -or $_.Name -like '.Branespace.branespace-*' -or $_.Name -like 'Branespace.branespace-*'})
if ($prior.Count) {throw 'The fixed application path already contains state; nothing will be changed.'}
$existing=& $choco list --exact branespace --limit-output
if ($LASTEXITCODE -ne 0 -or $existing) {throw 'A Branespace package already exists or its inventory is unavailable.'}
# The package fixtures use the same NTFS directory checks as the installed updater.
$work=Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) ('brane-chocolatey-'+[guid]::NewGuid().ToString('N'))
$feed=Join-Path $work 'feed'
$null=New-Item -ItemType Directory -Path $work,$feed
$utf8=[Text.UTF8Encoding]::new($false)
$certificate=$null;$tls=$null;$store=$null
$servers=[Collections.Generic.List[object]]::new()
$baseline=@([IO.Directory]::GetDirectories($env:ProgramFiles,'BranespaceInstaller-*'))
$result=[ordered]@{qualified=$false;passed=$false;checks=@();instance_opened=$false;candidate_executed=$false;diagnostics=$work}
function Record([string]$name) {$result.checks+=$name;Write-Host ('chocolatey-'+$name)}
function Hash([string]$path) {return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()}
function InvokeChoco([string]$name,[string[]]$arguments,[bool]$success=$true) {
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=$choco
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(120000) -or -not $output.Wait(1000) -or -not $errors.Wait(1000)) {
            throw 'Chocolatey observation deadline; process is not killed or retried.'
        }
        $text=$output.Result+$errors.Result
        [IO.File]::WriteAllText((Join-Path $work ($name+'.log')),$text,$utf8)
        if (($process.ExitCode -eq 0) -ne $success) {throw ('Chocolatey '+$name+' exit='+$process.ExitCode+' '+$text)}
    } finally {$process.Dispose()}
    Record $name
}
function AssertInstalled([string]$core,[string]$package) {
    if ([IO.File]::ReadAllText((Join-Path $application 'release/fixture-version.txt')) -cne $core -or
        [IO.File]::Exists($pending) -or -not [IO.Directory]::Exists($registry)) {throw 'Installed application or coordination state differs.'}
    $inventory=& $choco list --exact branespace --limit-output
    if ($LASTEXITCODE -ne 0 -or $inventory -cne ('branespace|'+$package)) {throw ('Chocolatey inventory differs: '+$inventory)}
}
try {
    Add-Type -Path (Join-Path $PSScriptRoot 'directory_sharing.cs')
    $readOnly=[BranespaceTest.DirectorySharing]::Observe((Join-Path $work 'read-only-parent'),1)
    $writable=[BranespaceTest.DirectorySharing]::Observe((Join-Path $work 'child-publication-parent'),3)
    Write-Host ('directory-sharing='+(@{read_only=$readOnly;child_publication=$writable}|ConvertTo-Json -Compress))
    if ($readOnly[0] -ne 32 -or $readOnly[1] -ne 32 -or $writable[0] -ne 0 -or $writable[1] -ne 32) {
        throw 'Native directory-sharing hypothesis was not reproduced.'
    }
    Record 'parent-relocation-blocked-while-child-publication-is-allowed'
    $result.chocolatey_version=& $choco --version
    if ($LASTEXITCODE -ne 0) {throw 'Chocolatey is unavailable.'}
    $store=[Security.Cryptography.X509Certificates.X509Store]::new('Root','LocalMachine')
    $store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
    $certificate=New-SelfSignedCertificate -Type CodeSigningCert -Subject ('CN=Branespace Chocolatey RnD '+[guid]::NewGuid()) -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
    $tls=New-SelfSignedCertificate -DnsName localhost -Type SSLServerAuthentication -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
    $store.Add($certificate);$store.Add($tls)
    $hash=[Security.Cryptography.SHA256]::Create()
    try {$pin=[BitConverter]::ToString($hash.ComputeHash($certificate.RawData)).Replace('-','').ToLowerInvariant()} finally {$hash.Dispose()}
    $build=Join-Path $work 'native'
    $priorCompilerOptions=$env:CL
    try {
        # Existing native trace macros expose only source lines and OS errors.
        # They are confined to this disposable diagnostic build.
        $env:CL='/DBRANESPACE_CANDIDATE_TRACE /DBRANESPACE_EXTRACT_TRACE /DBRANESPACE_LEASE_TEST_TRACE'
        $null=& ./tools/web_shell/windows/preparation/installer.ps1 -OutputDirectory $build
    } finally {$env:CL=$priorCompilerOptions}
    $installer=Join-Path $build 'BranespaceInstaller.exe'
    $signature=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $installer -Certificate $certificate -HashAlgorithm SHA256
    if ($signature.Status -ne 'Valid') {throw 'Disposable installer signature failed.'}
    & (Join-Path $PSScriptRoot 'protected_probe.ps1') -Installer $installer
    Record 'protected-manager-custody'
    Add-Type -Path (Join-Path $PSScriptRoot 'https_fixture.cs')
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $site=Join-Path $work 'site';$null=New-Item -ItemType Directory -Path $site
    $server=[BranespaceTest.ReleaseServer]::new($tls,$site);$servers.Add($server)
    $server.Prefix='/downloads/windows/staging/';$server.Nested=$true
    $origin='https://localhost:'+$server.Port
    $nugetPackage=Join-Path $work 'nuget.commandline.7.9.0.nupkg'
    Invoke-WebRequest -Uri 'https://api.nuget.org/v3-flatcontainer/nuget.commandline/7.9.0/nuget.commandline.7.9.0.nupkg' -OutFile $nugetPackage -TimeoutSec 60 -MaximumRedirection 0
    $offers=@{}
    foreach ($number in @(1,2,3)) {
        $version=if ($number -eq 1) {'0.1.0rc1'} else {'0.1.0rc2'}
        $revision=if ($number -eq 3) {2} else {1}
        $release=Join-Path $site ($version+'/x86_64/'+$revision+'/chocolatey')
        $parent=[IO.Directory]::GetParent($release).FullName;$null=New-Item -ItemType Directory -Path $parent -Force
        & python.exe -B -m tests.unit.release.web_shell_delivery.windows_bootstrap.update_fixture --single --work $release --source $build --origin $origin --pin $pin --version $version --revision $revision --owner chocolatey --nuget-package $nugetPackage
        if($LASTEXITCODE -ne 0){throw 'Installed updater fixture preparation failed.'}
        $manifest=Join-Path $release 'payload.json';$catalog=Join-Path $release 'payload.cat'
        $document=Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
        $null=Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
        $signature=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $certificate -HashAlgorithm SHA256
        if ($signature.Status -ne 'Valid') {throw 'Disposable catalog signature failed.'}
        $recipe=Join-Path $work ('recipe'+$number)
        $arguments=@('-B','-m','tools.web_shell.windows.chocolatey.render','--channel','staging',
            '--base-url',($origin+$server.Prefix+$version+'/x86_64/'+$revision+'/chocolatey'),'--version',$version,'--revision',[string]$revision,'--architecture','x86_64',
            '--compatibility-sha256',$document.compatibility_sha256,'--archive-sha256',$document.archive_sha256,
            '--archive-bytes',[string]$document.archive_bytes,'--payload-manifest',$manifest,'--signer-sha256',$pin,'--output',$recipe)
        $packageVersion=& python.exe @arguments
        if ($LASTEXITCODE -ne 0) {throw 'Recipe rendering failed.'}
        InvokeChoco ('pack-'+$number) @('pack',(Join-Path $recipe 'branespace.nuspec'),'--outputdirectory',$feed,'--no-progress')
        $package=Join-Path $feed ('branespace.'+$packageVersion+'.nupkg')
        if($number -eq 1){
            & (Join-Path $PSScriptRoot 'admission_probe.ps1') -Package $package -Work (Join-Path $work 'metadata-check') -ExpectedVersion $version -ExpectedRevision $revision -ExpectedCompatibility $document.compatibility_sha256
            & (Join-Path $PSScriptRoot 'admission_native.ps1') -Package $package -Work (Join-Path $work 'admission-check') -Version $version -Revision $revision -Compatibility $document.compatibility_sha256 -Certificate $certificate
            Record 'signed-package-admission'
        }
        . ./tools/web_shell/windows/chocolatey/nuget.ps1
        $verifier=Join-Path $work 'admission-check/nuget.exe';$config=Join-Path $work 'admission-check/NuGet.Config'
        if($number -eq 1) {
            Copy-Item -LiteralPath (Join-Path $work ('admission-check/signed/branespace.'+$packageVersion+'.nupkg')) -Destination $release
        } else {
            $signed=InvokeNuget $verifier @('sign',$package,'-CertificateFingerprint',$pin,'-CertificateStoreLocation','CurrentUser',
                '-CertificateStoreName','My','-Timestamper','http://timestamp.digicert.com','-TimestampHashAlgorithm','SHA256',
                '-OutputDirectory',$release,'-ConfigFile',$config,'-NonInteractive','-ForceEnglishOutput')
            if($signed.exit_code -ne 0){throw 'Disposable update package signing failed.'}
        }
        if($number -eq 1) {
            & (Join-Path $PSScriptRoot 'observation_probe.ps1') -Payload $release `
                -Work (Join-Path $env:RUNNER_TEMP 'chocolatey-hosting') -Verifier $verifier -Config $config -Pin $pin -Chocolatey $choco
            Record 'native-publication-observation'
        }
        $published=Join-Path $release ([IO.Path]::GetFileName($package))
        Copy-Item -LiteralPath $published -Destination $package -Force
        $offers[$number]=@{version=$version;revision=$revision;compatibility=$document.compatibility_sha256;
            digest=(Hash $published);bytes=(Get-Item $published).Length}
    }
    function InvokeInstalledUpdate([int]$number,[bool]$wrongDigest=$false) {
        $offer=$offers[$number]
        $digest=if($wrongDigest){'0'*64}else{$offer.digest}
        $coordinates=@((Hash (Join-Path $application 'distribution.json')),$offer.version,$offer.revision,$offer.compatibility,$digest,$offer.bytes)
        $selection=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $coordinates -Compress)))
        $start=[Diagnostics.ProcessStartInfo]::new((Join-Path $PSHOME 'powershell.exe'))
        $start.Arguments='-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+(Join-Path $application 'desktop/update.ps1')+'" -Selection '+$selection
        $start.UseShellExecute=$false;$start.CreateNoWindow=$true
        $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
        $process=[Diagnostics.Process]::Start($start)
        try {
            $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
            if(-not $process.WaitForExit(120000) -or -not $output.Wait(2000) -or -not $errors.Wait(2000)){throw 'Update observation deadline; no kill or retry.'}
            [IO.File]::WriteAllText((Join-Path $work ('installed-update-'+$number+'-'+$wrongDigest+'.log')),($output.Result+$errors.Result),$utf8)
            if(($process.ExitCode -eq 0) -eq $wrongDigest -or ($wrongDigest -and $output.Result -notmatch 'The package differs from the reviewed update')) {
                # This disposable job has no account credentials or private feed.
                # Preserve the native manager's useful tail alongside the fixed updater error.
                $diagnosticRoot=[Environment]::GetEnvironmentVariable('ChocolateyInstall','Machine')
                if(-not $diagnosticRoot){$diagnosticRoot=Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'chocolatey'}
                $managerLog=Join-Path $diagnosticRoot 'logs/chocolatey.log'
                if(Test-Path -LiteralPath $managerLog){$result.manager_diagnostics=@(Get-Content -LiteralPath $managerLog -Tail 60)}
                throw ('Installed Update exit='+$process.ExitCode+' '+$output.Result+$errors.Result)
            }
        } finally {$process.Dispose()}
    }
    InvokeChoco 'first-install' @('install','branespace','--version','0.1.0-rc0001r0001','--pre','--source',$feed,'--yes','--no-progress')
    AssertInstalled '0.1.0rc1' '0.1.0-rc0001r0001'
    if ($server.Requests -ne 4) {throw 'First installation did not fetch its four exact inputs.'}
    $server.Mode='truncate'
    InvokeChoco 'failed-download-preserves-installed-version' @('upgrade','branespace','--version','0.1.0-rc0002r0001','--pre','--source',$feed,'--yes','--no-progress') $false
    AssertInstalled '0.1.0rc1' '0.1.0-rc0001r0001'
    $server.Mode='normal'
    InvokeInstalledUpdate 2 $true
    AssertInstalled '0.1.0rc1' '0.1.0-rc0001r0001'
    Record 'changed-reviewed-package-refused-before-manager'
    $beforeUpdate=$server.Requests
    InvokeInstalledUpdate 2
    if($server.Requests-$beforeUpdate -ne 4){throw 'Installed Update downloaded the payload twice.'}
    Record 'installed-update-through-chocolatey'

    AssertInstalled '0.1.0rc2' '0.1.0-rc0002r0001'
    $old=@(Get-ChildItem -LiteralPath $env:ProgramFiles -Filter 'Branespace.branespace-previous.*')
    if ($old.Count -ne 1 -or [IO.File]::ReadAllText((Join-Path $old[0].FullName 'release/fixture-version.txt')) -cne '0.1.0rc1') {throw 'Native upgrade did not retain the previous release.'}
    InvokeInstalledUpdate 3
    Record 'same-core-package-revision-upgrade'
    AssertInstalled '0.1.0rc2' '0.1.0-rc0002r0002'
    if ((Get-Content -LiteralPath (Join-Path $application 'distribution.json') -Raw | ConvertFrom-Json).revision -ne 2) {throw 'Revised package did not publish its exact application.'}
    $beforeRemoval=$server.Requests
    InvokeChoco 'explicit-uninstall' @('uninstall','branespace','--yes','--no-progress')
    if ([IO.Directory]::Exists($application) -or [IO.Directory]::Exists($registry) -or [IO.File]::Exists($pending) -or
        $server.Requests-$beforeRemoval -ne 3) {throw 'Uninstall fetched an archive or left application state.'}
    $inventory=& $choco list --exact branespace --limit-output
    if ($LASTEXITCODE -ne 0 -or $inventory) {throw 'Chocolatey did not remove its recipe.'}
    InvokeChoco 'fresh-reinstall' @('install','branespace','--version','0.1.0-rc0002r0002','--pre','--source',$feed,'--yes','--no-progress')
    AssertInstalled '0.1.0rc2' '0.1.0-rc0002r0002'
    InvokeChoco 'reinstalled-package-uninstall' @('uninstall','branespace','--yes','--no-progress')
    if ([IO.Directory]::Exists($application) -or [IO.Directory]::Exists($registry) -or [IO.File]::Exists($pending)) {throw 'Second uninstall did not settle.'}
    foreach ($server in $servers) {if ($server.CredentialsReceived) {throw 'Downloader sent credentials or cookies.'}}
    Record 'real-package-lifecycle-complete-without-candidate-execution'
    $result.passed=$true
} catch {$result.error=$_.Exception.ToString();throw}
finally {
    foreach ($server in $servers) {$server.Dispose()}
    foreach ($cert in @($certificate,$tls)) {
        if ($null -ne $cert) {
            if ($null -ne $store) {$store.Remove($cert)}
            Remove-Item -LiteralPath ('Cert:\CurrentUser\My\'+$cert.Thumbprint)
        }
    }
    if ($null -ne $store) {$store.Dispose()}
    # Only after all observed operations settle, remove this disposable fixture's
    # retained old application/recovery trees and known failed download workspace.
    if ($result.passed) {
        foreach ($item in Get-ChildItem -LiteralPath $env:ProgramFiles -Force | Where-Object {
            $_.Name -like '.Branespace.branespace-*' -or $_.Name -like 'Branespace.branespace-*'}) {
            Remove-Item -LiteralPath $item.FullName -Recurse -Force
        }
        foreach ($path in [IO.Directory]::GetDirectories($env:ProgramFiles,'BranespaceInstaller-*')) {
            if ($path -notin $baseline) {Remove-Item -LiteralPath $path -Recurse -Force}
        }
    }
    [IO.File]::WriteAllText((Join-Path $work 'result.json'),($result | ConvertTo-Json -Depth 4),$utf8)
    Write-Host ($result | ConvertTo-Json -Depth 4)
    if ($result.passed) {$global:LASTEXITCODE=0}
}
