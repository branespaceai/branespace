# Signed, inert fixture through the actual native install/remove commands.
# It never executes the packaged runtime, creates an instance or opens a database.
$content=Join-Path $work 'reinstall-content'
$null=New-Item -ItemType Directory -Path $content,$payload
foreach ($directory in @('bin','runtime','release')) {$null=New-Item -ItemType Directory -Path (Join-Path $content $directory)}
Copy-Item -LiteralPath (Join-Path $work 'Branespace.exe') -Destination (Join-Path $content 'bin\Branespace.exe')
Copy-Item -LiteralPath (Join-Path $work 'OwnerInspectionProbe.exe') -Destination (Join-Path $content 'bin\BranespaceService.exe')
Copy-Item -LiteralPath (Join-Path $env:pythonLocation 'python.exe') -Destination (Join-Path $content 'runtime\python.exe')
$compatibility=Join-Path $content 'release\shell-compatibility.json'
$utf8=[Text.UTF8Encoding]::new($false)
[IO.File]::WriteAllText($compatibility,"Inert reinstall fixture; not a release`n",$utf8)
Add-Type -AssemblyName System.IO.Compression
$zip=Join-Path $payload 'application.zip'
$output=[IO.File]::Open($zip,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
$archive=$null
try {
    $archive=[IO.Compression.ZipArchive]::new($output,[IO.Compression.ZipArchiveMode]::Create,$true)
    foreach ($file in Get-ChildItem -LiteralPath $content -File -Recurse) {
        $entry=$archive.CreateEntry($file.FullName.Substring($content.Length+1).Replace('\','/'))
        $source=[IO.File]::OpenRead($file.FullName)
        try {$destination=$entry.Open();try {$source.CopyTo($destination,65536)} finally {$destination.Dispose()}}
        finally {$source.Dispose()}
    }
} finally {if ($null -ne $archive) {$archive.Dispose()};$output.Dispose()}
$downloadInstaller=Join-Path $payload 'BranespaceInstaller.exe'
Copy-Item -LiteralPath $installer -Destination $downloadInstaller
$doc=[ordered]@{schema='branespace.windows_download.v1';version='0.1.0';architecture='x86_64'
    compatibility_sha256=(Get-FileHash $compatibility).Hash.ToLowerInvariant()
    archive_sha256=(Get-FileHash $zip).Hash.ToLowerInvariant();archive_bytes=(Get-Item $zip).Length
    installer_sha256=(Get-FileHash $downloadInstaller).Hash.ToLowerInvariant();installer_bytes=(Get-Item $downloadInstaller).Length}
$manifest=Join-Path $payload 'payload.json';$catalog=Join-Path $payload 'payload.cat'
[IO.File]::WriteAllText($manifest,($doc|ConvertTo-Json -Compress)+"`n",$utf8)
$null=Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
$signature=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $certificate -HashAlgorithm SHA256
if ($signature.Status -ne 'Valid') {throw 'Reinstall fixture catalog signature failed.'}
$sha=[Security.Cryptography.SHA256]::Create()
try {$pin=[BitConverter]::ToString($sha.ComputeHash($certificate.RawData)).Replace('-','').ToLowerInvariant()} finally {$sha.Dispose()}
foreach ($file in Get-ChildItem -LiteralPath $payload -File) {Seal $file.FullName $false}
Seal $payload $true

function InstallFixture([string]$app,[int]$expected=0) {
    $id=[guid]::NewGuid().ToString()
    $completionFiles.Add($app+'.branespace-installed.'+$id)
    InvokeRemoval $downloadInstaller @('install',$app,$id,$doc.version,'x86_64',
        $doc.compatibility_sha256,$doc.archive_sha256,$doc.archive_bytes.ToString(),$pin) $expected
    if ($expected -eq 0) {
        foreach ($file in Get-ChildItem -LiteralPath $content -File -Recurse) {
            $installed=Join-Path $app ($file.FullName.Substring($content.Length+1))
            if ((Get-FileHash $installed).Hash -cne (Get-FileHash $file.FullName).Hash) {throw 'Reinstalled bytes differ.'}
        }
        $entries=@(Get-ChildItem -LiteralPath (RegistryPath $app) -Force)
        if ($entries.Count -ne 1 -or $entries[0].Name -cne 'registry.lock' -or
            [IO.File]::ReadAllText($entries[0].FullName) -cne '1') {throw 'New installation inventory is not empty.'}
    }
}

$app=Join-Path $env:ProgramFiles ('BranespaceReinstallRnD-'+[guid]::NewGuid().ToString('N'))
$materializations.Add($app);$materializations.Add((RegistryPath $app))
InstallFixture $app
Record 'authenticated-native-first-install-with-empty-inventory'
$id=[guid]::NewGuid().ToString();$oldHelper=RecoveryPath $app $id
InvokeRemoval $downloadInstaller @('remove',$app,$id) 0
RequireRemoved $app $id $oldHelper
InstallFixture $app # No fixture cleanup or registry adoption between installations.
$lock=Join-Path (RegistryPath $app) 'registry.lock'
$before=(Get-FileHash $lock).Hash
InvokeRemoval $oldHelper @('finish-remove') 75
if (-not [IO.Directory]::Exists($app) -or (Get-FileHash $lock).Hash -cne $before) {throw 'Old repair affected the reinstallation.'}
Record 'authenticated-native-reinstall-after-removal-refuses-old-repair'
$id=[guid]::NewGuid().ToString();$helper=RecoveryPath $app $id
InvokeRemoval $downloadInstaller @('remove',$app,$id) 0
RequireRemoved $app $id $helper
Record 'reinstalled-application-removes-cleanly-with-fresh-receipt'

# A leftover empty registry without a completed uninstall remains uncertain.
$app=Join-Path $env:ProgramFiles ('BranespaceUncertainRnD-'+[guid]::NewGuid().ToString('N'))
$materializations.Add($app);$materializations.Add((RegistryPath $app))
InvokeRemoval $probe @('initialize',$app) 0
$lock=Join-Path (RegistryPath $app) 'registry.lock'
$before=(Get-FileHash $lock).Hash
InstallFixture $app 75
if ([IO.Directory]::Exists($app) -or (Get-FileHash $lock).Hash -cne $before) {throw 'Initial install adopted an uncertain registry.'}
Record 'initial-install-still-refuses-an-unproven-existing-empty-registry'
