# Uses only Microsoft public inputs. No signing credentials, trust changes or install.
param([Parameter(Mandatory=$true)][string]$OutputDirectory)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
. (Join-Path $PSScriptRoot '../../../../../tools/web_shell/windows/signing/nuget_package.ps1')
$root=[IO.Path]::GetFullPath($OutputDirectory)
if($root -cne $OutputDirectory -or (Test-Path -LiteralPath $root)){throw 'Use a fresh absolute native-check directory.'}
$null=New-Item -ItemType Directory -Path $root
$verifier=PrepareNugetVerifier $root
$package=Join-Path $root 'nuget.commandline.7.9.0.nupkg'
Invoke-WebRequest -Uri 'https://api.nuget.org/v3-flatcontainer/nuget.commandline/7.9.0/nuget.commandline.7.9.0.nupkg' -OutFile $package -TimeoutSec 60 -MaximumRedirection 0
if((Get-Item -LiteralPath $package).Length -ne 5142151 -or
    (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant() -cne 'fb2074e4427bbf8105f9a5c3df6dd77105fb82d696c0fc72fc25da903d1a63b2'){throw 'The fixed public signature fixture differs.'}
$config=Join-Path $root 'NuGet.Config'
[IO.File]::WriteAllText($config,'<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>')
$author='566a31882be208be4422f7cfd66ed09f5d4524a5994f50ccc8b05ec0528c1353'
$checks=@()
$accepted=InspectNugetSignature $verifier $package $author $config
if(-not $accepted.accepted){throw 'The exact author and timestamp were not accepted.'}
$checks+=@{case='exact-author-and-timestamp';observation=$accepted}
$selected=InspectNugetSignature $verifier $package @(('0'*64),$author) $config
if(-not $selected.accepted){throw 'The exact author in a bounded allowlist was not accepted.'}
$checks+=@{case='author-in-explicit-allowlist';observation=$selected}
# These are the fixed public package's timestamp and repository certificates.
# Their signatures must not stand in for its Microsoft author signature.
foreach($policy in @(
    @{name='wrong-signer';pin=('0'*64)},
    @{name='timestamp-is-not-author';pin='4aa03fa22cd75c84c55c938f828e676b9caecab33fe36d269aa334f146110a33'},
    @{name='repository-is-not-author';pin='1f4b311d9acc115c8dc8018b5a49e00fce6da8e2855f9f014ca6f34570bc482d'}
)) {
    $wrong=InspectNugetSignature $verifier $package @($policy.pin) $config
    if($wrong.accepted -or $wrong.exit_code -eq 0){throw 'A different signing role was not refused.'}
    $checks+=@{case=$policy.name;observation=$wrong}
}
foreach($case in @('unsigned','changed-content')) {
    $copy=Join-Path $root ($case+'.nupkg')
    [IO.File]::Copy($package,$copy,$false)
    $zip=[IO.Compression.ZipFile]::Open($copy,[IO.Compression.ZipArchiveMode]::Update)
    try {
        if($case -ceq 'unsigned'){$zip.GetEntry('.signature.p7s').Delete()}
        else {
            $zip.GetEntry('README.md').Delete()
            $entry=$zip.CreateEntry('README.md')
            $writer=[IO.StreamWriter]::new($entry.Open())
            try {$writer.Write('Disposable changed package contents.')} finally {$writer.Dispose()}
        }
    } finally {$zip.Dispose()}
    $observed=InspectNugetSignature $verifier $copy $author $config
    if($observed.accepted -or $observed.exit_code -eq 0){throw 'Unauthenticated package contents were not refused.'}
    $checks+=@{case=$case;observation=$observed}
}
$report=[ordered]@{qualified=$false;passed=$true;tool='NuGet-7.9.0';checks=$checks;signatures_requested=0;application_installed=$false;certificate_store_changed=$false}
$json=$report|ConvertTo-Json -Depth 6
[IO.File]::WriteAllText((Join-Path $root 'result.json'),$json)
$json
