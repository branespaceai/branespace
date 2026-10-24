# Native NuGet signing for inert checks and exact generated recipes. No installation.
function PrepareNugetVerifier([string]$directory) {
    $file=Join-Path $directory 'nuget.exe'
    if(Test-Path -LiteralPath $file){throw 'The NuGet input must be fresh.'}
    Invoke-WebRequest -Uri 'https://dist.nuget.org/win-x86-commandline/v7.9.0/nuget.exe' -OutFile $file -TimeoutSec 60 -MaximumRedirection 0
    if((Get-Item -LiteralPath $file).Length -ne 8695632 -or
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -cne '992d70cac5b06c38efec91806caba64cdcc07e6d963a0959dbbbaf264d33b800') {
        throw 'The pinned NuGet verifier differs.'
    }
    $signature=Get-AuthenticodeSignature -LiteralPath $file
    if($signature.Status -ne 'Valid' -or $null -eq $signature.TimeStamperCertificate -or
        $signature.SignerCertificate.Subject -notmatch 'CN=Microsoft Corporation(?:,|$)') {
        throw 'Native NuGet publisher verification failed.'
    }
    return $file
}
. (Join-Path $PSScriptRoot '../chocolatey/nuget.ps1')
function NewNugetProbe([string]$verifier) {
    $directory=Join-Path $work 'nuget-input'
    $null=New-Item -ItemType Directory -Path $directory
    $utf8=[Text.UTF8Encoding]::new($false)
    $config=Join-Path $directory 'NuGet.Config'
    [IO.File]::WriteAllText($config,'<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>',$utf8)
    [IO.File]::WriteAllText((Join-Path $directory 'README.txt'),'Disposable signing check. This package is never installed.',$utf8)
    $nuspec=Join-Path $directory 'branespace-signing-probe.nuspec'
    $xml='<?xml version="1.0" encoding="utf-8"?><package><metadata><id>branespace-signing-probe</id><version>0.0.0</version><authors>Branespace</authors><description>Inert native signing feasibility check; never published or installed.</description></metadata><files><file src="README.txt" target="tools" /></files></package>'
    [IO.File]::WriteAllText($nuspec,$xml,$utf8)
    $packed=InvokeNuget $verifier @('pack',$nuspec,'-OutputDirectory',$directory,'-ConfigFile',$config,'-NonInteractive','-NoPackageAnalysis','-ForceEnglishOutput')
    $file=Join-Path $directory 'branespace-signing-probe.0.0.0.nupkg'
    if($packed.exit_code -ne 0 -or -not (Test-Path -LiteralPath $file -PathType Leaf)){throw 'Inert package construction failed.'}
    return @{file=$file;config=$config}
}
function SignNugetPackage($scanner,[string]$verifier,$probeInput) {
    $properties=Join-Path $scanner.directory 'conf/code_sign_tool.properties'
    $lines=[IO.File]::ReadAllLines($properties)
    $legacy=@($lines|Where-Object {$_ -match '^TSA_LEGACY_URL='})
    if($legacy.Count -gt 1 -or ($legacy.Count -eq 1 -and $legacy[0] -cne 'TSA_LEGACY_URL=http://ts.ssl.com/legacy')){throw 'The NuGet timestamp endpoint differs.'}
    if($legacy.Count -eq 0){[IO.File]::AppendAllText($properties,"`nTSA_LEGACY_URL=http://ts.ssl.com/legacy`n")}
    $script:stage='scan-and-sign-nuget-package'
    $signed=SignScannedFile $scanner $probeInput.file (Join-Path $work 'nuget-output')
    $script:stage='verify-nuget-package'
    $observed=InspectNugetSignature $verifier $signed $pin $probeInput.config
    $script:report.nuget_verification=$observed
    if(-not $observed.accepted){throw 'Native NuGet signature, exact author or timestamp verification failed.'}
    $script:report.package_sha256=(Get-FileHash -LiteralPath $signed -Algorithm SHA256).Hash.ToLowerInvariant()
    $script:report.checks+='native-nuget-exact-author-and-timestamp-verified'
    $script:report.signing_outcome='verified'
    return $signed
}

function CaptureNugetRecipe([string]$file,[string]$expected,$manifest,[int]$revision) {
    if($expected -cnotmatch '\A[0-9a-f]{64}\z' -or $file -cne [IO.Path]::GetFullPath($file)) {
        throw 'An exact recipe path and independently captured hash are required.'
    }
    $item=Get-Item -LiteralPath $file -Force
    if($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.Length -lt 1 -or $item.Length -gt 16777216 -or
        @(Get-Item -LiteralPath $file -Stream *|Where-Object {$_.Stream -ne ':$DATA'}).Count -or
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -cne $expected) {
        throw 'The recipe differs from its independently captured input.'
    }
    . (Join-Path $PSScriptRoot '../chocolatey/admission.ps1')
    $document=[Text.Encoding]::UTF8.GetString($manifest.bytes)|ConvertFrom-Json
    $version=GetChocolateyVersion $document.version $revision
    if([IO.Path]::GetFileName($file) -cne ('branespace.'+$version+'.nupkg')) {
        throw 'The recipe filename differs from its selected release.'
    }
    return @{file=$file;sha256=$expected;version=$document.version;revision=$revision;
        package_version=$version;compatibility=$document.compatibility_sha256;manifest=$manifest}
}
function SignChocolateyRecipe($captured,$scanner,[string]$verifier) {
    . (Join-Path $PSScriptRoot '../chocolatey/admission.ps1')
    $config=Join-Path $work 'NuGet.Config'
    [IO.File]::WriteAllText($config,'<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>',[Text.UTF8Encoding]::new($false))
    if((Get-FileHash -LiteralPath $captured.file -Algorithm SHA256).Hash.ToLowerInvariant() -cne $captured.sha256) {
        throw 'The recipe changed after capture.'
    }
    $script:report.unsigned_package_sha256=$captured.sha256
    $signed=SignNugetPackage $scanner $verifier @{file=$captured.file;config=$config}
    $script:report.signing_outcome='unconfirmed'
    $script:stage='verify-selected-chocolatey-recipe'
    $selected=OpenChocolateyPackage $signed $report.package_sha256 (Get-Item -LiteralPath $signed).Length `
        $captured.version $captured.revision $captured.compatibility $verifier @($pin) $config
    try {
        if([Convert]::ToBase64String($selected.manifest_bytes) -cne [Convert]::ToBase64String($captured.manifest.bytes)) {
            throw 'The signed recipe carries a different payload manifest.'
        }
    } finally {$selected.custody.Dispose()}
    $script:report.manifest_sha256=$captured.manifest.sha256
    $script:report.version=$captured.version;$script:report.revision=$captured.revision
    $script:report.package_version=$captured.package_version
    $script:report.checks+='signed-recipe-admits-exact-selected-payload'
    $script:report.signing_outcome='verified'
}
