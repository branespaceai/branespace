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
$work=Join-Path $env:RUNNER_TEMP ('brane-chocolatey-'+[guid]::NewGuid().ToString('N'))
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
    $null=[Reflection.Assembly]::LoadFrom($choco)
    $previousVersion=$null
    foreach ($value in @('0.1.0-alpha0001r0001','0.1.0-alpha0001r9999','0.1.0-alpha0002r0001',
        '0.1.0-alpha9999r9999','0.1.0-beta0001r0001','0.1.0-beta9999r9999',
        '0.1.0-rc0001r0001','0.1.0-rc0001r0002','0.1.0-rc0009r9999','0.1.0-rc0010r0001',
        '0.1.0-rc9999r9999','0.1.0.1','0.1.0.9','0.1.0.10','0.1.0.9999','0.1.1-alpha0001r0001')) {
        $parsed=[NuGet.Versioning.NuGetVersion]::Parse($value)
        if ($parsed.ToNormalizedString() -cne $value -or
            ($null -ne $previousVersion -and $previousVersion.CompareTo($parsed) -ge 0)) {throw 'Package release/revision order differs.'}
        $previousVersion=$parsed
    }
    Record 'release-and-revision-order-preserved-by-native-package-parser'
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
    Add-Type -Path (Join-Path $PSScriptRoot 'https_fixture.cs')
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    foreach ($number in @(1,2,3)) {
        $version=if ($number -eq 1) {'0.1.0rc1'} else {'0.1.0rc2'}
        $revision=if ($number -eq 3) {2} else {1}
        $expectedPackage=if ($number -eq 1) {'0.1.0-rc0001r0001'} elseif ($number -eq 2) {'0.1.0-rc0002r0001'} else {'0.1.0-rc0002r0002'}
        $release=Join-Path $work ('release'+$number);$content=Join-Path $work ('content'+$number)
        $null=New-Item -ItemType Directory -Path $release,$content
        foreach ($name in @('bin','runtime','release')) {$null=New-Item -ItemType Directory -Path (Join-Path $content $name)}
        foreach ($name in @('bin/Branespace.exe','bin/BranespaceService.exe','runtime/python.exe')) {
            Copy-Item -LiteralPath $installer -Destination (Join-Path $content $name)
        }
        $compatibility=Join-Path $content 'release/shell-compatibility.json'
        [IO.File]::WriteAllText($compatibility,('Inert compatibility fixture '+$version+' revision '+$revision),$utf8)
        [IO.File]::WriteAllText((Join-Path $content 'release/fixture-version.txt'),$version,$utf8)
        $archive=Join-Path $release 'application.zip'
        # Preserve the framework-generated archive's names for diagnosis. Windows
        # PowerShell's legacy framework target may emit backslashes in this API.
        $legacy=Join-Path $work ('framework-archive'+$number+'.zip')
        [IO.Compression.ZipFile]::CreateFromDirectory($content,$legacy)
        $read=[IO.Compression.ZipFile]::OpenRead($legacy)
        try {Write-Host ('framework-archive-names='+(@($read.Entries | ForEach-Object {$_.FullName}) | ConvertTo-Json -Compress))}
        finally {$read.Dispose()}
        # Author the same canonical ZIP paths required of production payloads.
        $file=[IO.File]::Open($archive,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
        $zip=[IO.Compression.ZipArchive]::new($file,[IO.Compression.ZipArchiveMode]::Create,$true)
        try {
            foreach ($name in @('bin/Branespace.exe','bin/BranespaceService.exe','runtime/python.exe',
                'release/shell-compatibility.json','release/fixture-version.txt')) {
                $entry=$zip.CreateEntry($name,[IO.Compression.CompressionLevel]::Optimal)
                $output=$entry.Open();$inputFile=[IO.File]::OpenRead((Join-Path $content $name))
                try {$inputFile.CopyTo($output,65536)} finally {$inputFile.Dispose();$output.Dispose()}
            }
        } finally {$zip.Dispose();$file.Dispose()}
        Copy-Item -LiteralPath $installer -Destination $release
        $manifest=Join-Path $release 'payload.json';$catalog=Join-Path $release 'payload.cat'
        $document=[ordered]@{schema='branespace.windows_download.v1';version=$version;architecture='x86_64'
            compatibility_sha256=(Hash $compatibility);archive_sha256=(Hash $archive);archive_bytes=(Get-Item $archive).Length
            installer_sha256=(Hash $installer);installer_bytes=(Get-Item $installer).Length}
        [IO.File]::WriteAllText($manifest,($document | ConvertTo-Json -Compress)+[char]10,$utf8)
        $null=Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
        $signature=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $certificate -HashAlgorithm SHA256
        if ($signature.Status -ne 'Valid') {throw 'Disposable catalog signature failed.'}
        $server=[BranespaceTest.ReleaseServer]::new($tls,$release);$servers.Add($server)
        $recipe=Join-Path $work ('recipe'+$number)
        $arguments=@('-B','-m','tools.web_shell.windows.chocolatey.render','--channel','staging',
            '--base-url',('https://localhost:'+$server.Port+'/release'),'--version',$version,'--revision',[string]$revision,'--architecture','x86_64',
            '--compatibility-sha256',$document.compatibility_sha256,'--archive-sha256',$document.archive_sha256,
            '--archive-bytes',[string]$document.archive_bytes,'--signer-sha256',$pin,'--output',$recipe)
        $packageVersion=& python.exe @arguments
        if ($LASTEXITCODE -ne 0 -or $packageVersion -cne $expectedPackage) {throw 'Recipe rendering failed.'}
        foreach ($script in Get-ChildItem -LiteralPath (Join-Path $recipe 'tools') -Filter '*.ps1') {
            $tokens=$null;$errors=$null
            $null=[Management.Automation.Language.Parser]::ParseFile($script.FullName,[ref]$tokens,[ref]$errors)
            if ($errors.Count) {throw ('Recipe PowerShell syntax: '+($errors.Message -join '; '))}
        }
        InvokeChoco ('pack-'+$number) @('pack',(Join-Path $recipe 'branespace.nuspec'),'--outputdirectory',$feed,'--no-progress')
    }
    InvokeChoco 'first-install' @('install','branespace','--version','0.1.0-rc0001r0001','--pre','--source',$feed,'--yes','--no-progress')
    AssertInstalled '0.1.0rc1' '0.1.0-rc0001r0001'
    if ($servers[0].Requests -ne 4) {throw 'First installation did not fetch its four exact inputs.'}
    $servers[1].Mode='truncate'
    InvokeChoco 'failed-download-preserves-installed-version' @('upgrade','branespace','--version','0.1.0-rc0002r0001','--pre','--source',$feed,'--yes','--no-progress') $false
    AssertInstalled '0.1.0rc1' '0.1.0-rc0001r0001'
    $servers[1].Mode='normal'
    InvokeChoco 'normal-upgrade' @('upgrade','branespace','--version','0.1.0-rc0002r0001','--pre','--source',$feed,'--yes','--no-progress')
    AssertInstalled '0.1.0rc2' '0.1.0-rc0002r0001'
    $old=@(Get-ChildItem -LiteralPath $env:ProgramFiles -Filter 'Branespace.branespace-previous.*')
    if ($old.Count -ne 1 -or [IO.File]::ReadAllText((Join-Path $old[0].FullName 'release/fixture-version.txt')) -cne '0.1.0rc1') {throw 'Native upgrade did not retain the previous release.'}
    InvokeChoco 'same-core-package-revision-upgrade' @('upgrade','branespace','--version','0.1.0-rc0002r0002','--pre','--source',$feed,'--yes','--no-progress')
    AssertInstalled '0.1.0rc2' '0.1.0-rc0002r0002'
    if ([IO.File]::ReadAllText((Join-Path $application 'release/shell-compatibility.json')) -cne 'Inert compatibility fixture 0.1.0rc2 revision 2') {throw 'Revised package did not publish its exact application.'}
    $beforeRemoval=$servers[2].Requests
    InvokeChoco 'explicit-uninstall' @('uninstall','branespace','--yes','--no-progress')
    if ([IO.Directory]::Exists($application) -or [IO.Directory]::Exists($registry) -or [IO.File]::Exists($pending) -or
        $servers[2].Requests-$beforeRemoval -ne 3) {throw 'Uninstall fetched an archive or left application state.'}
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
