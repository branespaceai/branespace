# Installed code and publisher policy, authenticated with the application.
# Never execute a downloaded script or load modules through inherited search paths.
$PSModuleAutoLoadingPreference='None'
foreach ($module in @('Utility','Security','Management')) {
    Import-Module ([IO.Path]::Combine($PSHOME,('Modules\Microsoft.PowerShell.'+$module+'\Microsoft.PowerShell.'+$module+'.psd1'))) -ErrorAction Stop
}
function Get-UpdateBytes([string]$path,[int]$maximum) {
    $stream=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        if ($stream.Length -lt 1 -or $stream.Length -gt $maximum) {throw 'Update input size is invalid.'}
        $buffer=[byte[]]::new([int]$stream.Length);$offset=0
        while ($offset -lt $buffer.Length) {
            $count=$stream.Read($buffer,$offset,$buffer.Length-$offset)
            if ($count -eq 0) {throw 'Update input is incomplete.'}
            $offset+=$count
        }
        return ,$buffer
    } finally {$stream.Dispose()}
}
function Get-UpdateDigest([byte[]]$bytes) {
    $hash=[Security.Cryptography.SHA256]::Create()
    try {return [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-','').ToLowerInvariant()}
    finally {$hash.Dispose()}
}
function Assert-UpdateConfiguration {
    if ((Get-UpdateDigest (Get-UpdateBytes (Join-Path $ApplicationDirectory 'distribution.json') 8192)) -cne $InstalledConfigurationSha256) {
        throw 'The installed update settings changed. Check for updates again.'
    }
}
function Get-ReleaseOrder([string]$value) {
    $match=[regex]::Match($value,'\A([0-9]+)\.([0-9]+)\.([0-9]+)(?:(a|b|rc)([0-9]+))?\z')
    if (-not $match.Success) {throw 'The release version is invalid.'}
    $rank=if ($match.Groups[4].Value -ceq 'a') {0} elseif ($match.Groups[4].Value -ceq 'b') {1} elseif ($match.Groups[4].Value -ceq 'rc') {2} else {3}
    return ,([int[]]@([int]$match.Groups[1].Value,[int]$match.Groups[2].Value,[int]$match.Groups[3].Value,$rank,[int]$('0'+$match.Groups[5].Value)))
}
if ($InstalledOwner -cnotin @('direct','chocolatey')) {throw 'Use the package manager that installed this application.'}
if ($Selection.Length -gt 2048) {throw 'The update selection is invalid.'}
$selectedText=[Text.UTF8Encoding]::new($false,$true).GetString([Convert]::FromBase64String($Selection))
$versionPattern='(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})(?:(?:a|b|rc)[1-9][0-9]{0,3})?'
$hexPattern='[0-9a-f]{64}'
$selectionPattern='\A\["(?<configuration>'+$hexPattern+')","(?<version>'+$versionPattern+')",(?<revision>[1-9][0-9]{0,3}),"(?<compatibility>'+$hexPattern+')","(?<manifest>'+$hexPattern+')",(?<bytes>[1-9][0-9]{0,7})\]\z'
$selected=[regex]::Match($selectedText,$selectionPattern,[Text.RegularExpressions.RegexOptions]::CultureInvariant)
if (-not $selected.Success -or $selected.Groups['configuration'].Value -cne $InstalledConfigurationSha256) {throw 'The update selection no longer matches this application.'}
$ExpectedVersion=$selected.Groups['version'].Value
$ExpectedRevision=[int]$selected.Groups['revision'].Value
$ExpectedCompatibilitySha256=$selected.Groups['compatibility'].Value
$ExpectedManifestSha256=$selected.Groups['manifest'].Value
$ExpectedManifestBytes=[int]$selected.Groups['bytes'].Value
if (($InstalledOwner -ceq 'direct' -and $ExpectedManifestBytes -gt 4096) -or $ExpectedManifestBytes -gt 16777216) {throw 'The selected manifest exceeds its bound.'}
$before=Get-ReleaseOrder $InstalledVersion;$after=Get-ReleaseOrder $ExpectedVersion
$comparison=0
for ($i=0;$i -lt $before.Length -and $comparison -eq 0;++$i) {$comparison=$after[$i].CompareTo($before[$i])}
if ($comparison -lt 0 -or ($comparison -eq 0 -and $ExpectedRevision -le $InstalledRevision)) {throw 'The selected release is not newer than this application.'}
$ApplicationDirectory=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$BaseUrl=$UpdateOrigin+'/downloads/windows/'+$Channel+'/'+$ExpectedVersion+'/'+$ExpectedArchitecture+'/'+$ExpectedRevision
if ($InstalledOwner -ceq 'chocolatey') {$BaseUrl+='/chocolatey'}
Assert-UpdateConfiguration
if ($DesktopProcess -ne 0) {
    if ($DesktopProcess -lt 1 -or $DesktopStarted -lt 1) {throw 'The desktop process identity is invalid.'}
    $desktop=$null
    try {
        try {$desktop=[Diagnostics.Process]::GetProcessById($DesktopProcess)} catch [ArgumentException] {}
        if ($null -ne $desktop) {
            if ($desktop.StartTime.ToUniversalTime().ToFileTimeUtc() -ne $DesktopStarted) {throw 'The desktop process changed.'}
            if ($Interactive) {Write-Host 'Waiting for the Branespace Launcher to close. If prompted in the launcher, choose Yes. Keep this installer open.'}
            if (-not $desktop.WaitForExit(30000)) {throw 'The launcher is still open. No installation was started. Close this installer and the launcher. Do not uninstall Branespace.'}
        }
    } finally {if ($null -ne $desktop) {$desktop.Dispose()}}
} elseif ($DesktopStarted -ne 0) {throw 'The desktop process identity is incomplete.'}
