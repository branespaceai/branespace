# Read-only metadata/signature checks; never executes a package recipe.
param([Parameter(Mandatory=$true)][string]$Package,[Parameter(Mandatory=$true)][string]$Work,
    [string]$ExpectedVersion='0.1.0rc1',[int]$ExpectedRevision=2,[string]$ExpectedCompatibility=('a'*64))
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
. (Join-Path $PSScriptRoot '../../../../../tools/web_shell/windows/chocolatey/admission.ps1')
$null=New-Item -ItemType Directory -Path $Work
$checks=@()
function ReadPackage([string]$path,[string]$version=$ExpectedVersion,[int]$revision=$ExpectedRevision,[string]$compatibility=$ExpectedCompatibility) {
    $stream=[IO.File]::OpenRead($path)
    try {return ReadChocolateyPackage $stream $version $revision $compatibility}
    finally {$stream.Dispose()}
}
function Rewrite([string]$path,[string]$name,[string]$text) {
    $zip=[IO.Compression.ZipFile]::Open($path,[IO.Compression.ZipArchiveMode]::Update)
    try {
        $prior=$zip.GetEntry($name)
        if($null -ne $prior){$prior.Delete()}
        $entry=$zip.CreateEntry($name)
        $writer=[IO.StreamWriter]::new($entry.Open(),[Text.UTF8Encoding]::new($false))
        try {$writer.Write($text)} finally {$writer.Dispose()}
    } finally {$zip.Dispose()}
}
# This is a parser-only fixture. Dummy signature bytes authorize nothing; the
# separate native signature tests below/CI must run before admission returns.
$parsed=Join-Path $Work 'metadata.nupkg'
[IO.File]::Copy($Package,$parsed,$false)
Rewrite $parsed '.signature.p7s' 'parser fixture, not a valid signature'
$selected=ReadPackage $parsed
if($selected.package_version -cne (GetChocolateyVersion $ExpectedVersion $ExpectedRevision) -or $selected.manifest_bytes.Length -lt 1){throw 'Native package metadata did not match.'}
$checks+='actual-packed-recipe-metadata'
foreach($case in @('different-version','different-revision','different-compatibility','dependencies','extra-script','case-alias','wrong-manifest','duplicate-key','dtd')) {
    $copy=Join-Path $Work ($case+'.nupkg');[IO.File]::Copy($parsed,$copy,$false)
    $version=$ExpectedVersion;$revision=$ExpectedRevision;$compatibility=$ExpectedCompatibility
    switch($case){
        'different-version' {$version='9999.0.0'}
        'different-revision' {$revision++}
        'different-compatibility' {$compatibility='0'*64}
        'extra-script' {Rewrite $copy 'tools/chocolateyBeforeModify.ps1' 'throw "must never execute"'}
        'case-alias' {Rewrite $copy 'tools/Payload.json' '{}'}
        'wrong-manifest' {Rewrite $copy 'tools/payload.json' '{}'}
        'duplicate-key' {
            $text=[Text.Encoding]::UTF8.GetString($selected.manifest_bytes).Replace('"schema":','"schema":"wrong","schema":')
            Rewrite $copy 'tools/payload.json' $text
        }
        default {
            $zip=[IO.Compression.ZipFile]::OpenRead($copy)
            try {$reader=[IO.StreamReader]::new($zip.GetEntry('branespace.nuspec').Open());try {$text=$reader.ReadToEnd()} finally {$reader.Dispose()}} finally {$zip.Dispose()}
            if($case -ceq 'dependencies'){$text=$text.Replace('</metadata>','<dependencies><dependency id="unreviewed" version="1.0" /></dependencies></metadata>')}
            else {$text=$text.Replace('<package','<!DOCTYPE package [<!ENTITY content SYSTEM "file:///not-read">]><package')}
            Rewrite $copy 'branespace.nuspec' $text
        }
    }
    $refused=$false
    try {$null=ReadPackage $copy $version $revision $compatibility} catch {$refused=$true}
    if(-not $refused){throw ('Unsupported package accepted: '+$case)}
    $checks+=$case
}
@{qualified=$false;passed=$true;checks=$checks;recipe_executed=$false;signatures_requested=0}|ConvertTo-Json -Depth 4
