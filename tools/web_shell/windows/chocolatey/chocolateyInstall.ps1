#Requires -Version 5.1
$ErrorActionPreference='Stop'
# Chocolatey replaces only this recipe. The native owner keeps the installed
# application available until every registered instance permits replacement.
$inputs=@{}
$handoff=[Environment]::GetEnvironmentVariable('BRANESPACE_UPDATE_INPUTS','Process')
if($handoff) {
    if($handoff.Length -gt 8192){throw 'The update input handoff is oversized.'}
    $paths=ConvertFrom-Json ([Text.UTF8Encoding]::new($false,$true).GetString([Convert]::FromBase64String($handoff)))
    if($paths -isnot [array] -or $paths.Count -ne 2){throw 'The update input handoff is malformed.'}
    foreach($path in $paths) {
        if($path -isnot [string] -or $path -cne [IO.Path]::GetFullPath($path) -or
            $path -match '["\r\n]' -or $path.EndsWith('\')){throw 'The update input path is invalid.'}
    }
    $parent=[Environment]::GetFolderPath('ProgramFiles')
    if([IO.Path]::GetDirectoryName($paths[0]) -cne $parent -or
        [IO.Path]::GetFileName($paths[0]) -cnotmatch '\ABranespaceInstaller-[0-9a-f]{32}\z') {throw 'The update input directory is not a bootstrap workspace.'}
    if(-not [string]::Equals($paths[1],(Join-Path $parent 'Branespace'),[StringComparison]::OrdinalIgnoreCase)) {throw 'The handoff differs from the managed application directory.'}
    $inputs=@{PayloadDirectory=$paths[0];ApplicationDirectory=$paths[1]}
}
# The bootstrap copies and natively authenticates these bytes again. The handoff
# supplies no trust, command, instance path or authority to skip verification.
$result=& (Join-Path $PSScriptRoot 'branespace.ps1') -Action Install @inputs
if ($null -eq $result -or -not $result.completed -or
    $result.operation -cnotin @('install','update')) {
    throw 'Branespace installation did not confirm completion. Inspect the retained installer diagnostics before retrying.'
}
