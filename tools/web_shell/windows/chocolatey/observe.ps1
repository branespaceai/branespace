#Requires -Version 5.1
<#
Read-only release-preparation observation from an operator-controlled workspace.
The caller keeps the workspace and these trusted tools protected during use.
Reuses native package admission; no recipe is executed or installed. Returned
JSON is diagnostic input for the publisher, never authority to execute a package.
The installer must verify the actual bytes again under its own retained custody.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][string]$ExpectedSha256,
    [Parameter(Mandatory=$true)][long]$ExpectedBytes,
    [Parameter(Mandatory=$true)][string]$ExpectedVersion,
    [Parameter(Mandatory=$true)][int]$ExpectedRevision,
    [Parameter(Mandatory=$true)][string]$ExpectedCompatibilitySha256,
    [Parameter(Mandatory=$true)][string[]]$AllowedSignerSha256,
    [Parameter(Mandatory=$true)][string]$Verifier,
    [Parameter(Mandatory=$true)][string]$Config
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if($env:OS -cne 'Windows_NT'){throw 'Windows native verification is required.'}
. (Join-Path $PSScriptRoot 'nuget.ps1')
. (Join-Path $PSScriptRoot 'admission.ps1')
function Digest([IO.Stream]$stream) {
    $hash=[Security.Cryptography.SHA256]::Create()
    try {$stream.Position=0;return [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-','').ToLowerInvariant()}
    finally {$hash.Dispose()}
}
$verifierInput=$null;$configInput=$null;$selected=$null
try {
    $verifierInput=[IO.File]::Open($Verifier,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    if($verifierInput.Length -ne 8695632 -or
        (Digest $verifierInput) -cne '992d70cac5b06c38efec91806caba64cdcc07e6d963a0959dbbbaf264d33b800') {
        throw 'The fixed NuGet verifier differs.'
    }
    $configInput=[IO.File]::Open($Config,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    $configBytes=[Text.Encoding]::UTF8.GetBytes('<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>')
    $expectedConfig=[IO.MemoryStream]::new($configBytes,$false)
    try {
        if($configInput.Length -ne $configBytes.Length -or (Digest $configInput) -cne (Digest $expectedConfig)) {
            throw 'The package verifier requires the fixed source-free configuration.'
        }
    } finally {$expectedConfig.Dispose()}
    $selected=OpenChocolateyPackage $Package $ExpectedSha256 $ExpectedBytes $ExpectedVersion $ExpectedRevision `
        $ExpectedCompatibilitySha256 $Verifier $AllowedSignerSha256 $Config
    $manifest=[IO.MemoryStream]::new($selected.manifest_bytes,$false)
    try {$manifestDigest=Digest $manifest} finally {$manifest.Dispose()}
    $selected.custody.Position=0
    $zip=[IO.Compression.ZipArchive]::new($selected.custody,[IO.Compression.ZipArchiveMode]::Read,$true)
    try {$bootstrap=ReadChocolateyEntry ($zip.GetEntry('tools/branespace.ps1')) 65536} finally {$zip.Dispose()}
    $script=[IO.MemoryStream]::new($bootstrap,$false)
    try {$bootstrapDigest=Digest $script} finally {$script.Dispose()}
    [pscustomobject][ordered]@{
        schema='branespace.chocolatey_package_observation.v1';qualified=$false;verified=$true
        version=$ExpectedVersion;revision=$ExpectedRevision;package_version=$selected.package_version
        compatibility_sha256=$ExpectedCompatibilitySha256;manifest_sha256=$manifestDigest
        bootstrap_sha256=$bootstrapDigest;bootstrap_bytes=$bootstrap.Length
        package_sha256=$ExpectedSha256;package_bytes=$ExpectedBytes;allowed_signer_sha256=@($AllowedSignerSha256)
    }
} finally {
    if($null -ne $selected){$selected.custody.Dispose()}
    if($null -ne $configInput){$configInput.Dispose()}
    if($null -ne $verifierInput){$verifierInput.Dispose()}
}
