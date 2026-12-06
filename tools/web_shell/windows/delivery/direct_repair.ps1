# Only select an explicit, same-owner public release identified by the original
# update record. A previous release supplies its pins as signed inert data.
function Get-BranespaceDirectRepair($Pending) {
    $root = 'https://branespace.ai/downloads/windows/production'
    $versionPattern = '[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}'
    $target = [regex]::Match($BaseUrl, ('\A' + [regex]::Escape($root) +
        '/(?<version>' + $versionPattern + ')/' + [regex]::Escape($ExpectedArchitecture) + '/(?<revision>[1-9][0-9]{0,3})\z'))
    if ($Channel -cne 'production' -or !$target.Success -or $target.Groups['version'].Value -cne $ExpectedVersion -or
        $Pending.Record -cne 'branespace.windows_package_reservation.v1' -or
        $Pending.RunningInstallers -ne 0 -or $Pending.Owner -cne 'direct' -or
        $Pending.Journal -in @('absent','unrecognized') -or $Pending.Receipt -or $Pending.RemovalHelper -or
        $Pending.Request -cnotmatch '\A[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\z' -or
        !$Pending.RecoveryInstaller) {return}
    $version = $Pending.Version
    $revision = $Pending.Revision
    if ($version -isnot [string] -or $version -cnotmatch ('\A' + $versionPattern + '\z') -or
        ($revision -isnot [int] -and $revision -isnot [long]) -or $revision -lt 1 -or $revision -gt 9999) {return}
    $original = "$root/$version/$ExpectedArchitecture/$revision"
    if ($Pending.RecoveryInstaller -cne ($original + '/install.ps1') -or
        $Pending.RecoveryCompatibilitySha256 -cnotmatch '\A[0-9a-f]{64}\z') {return}
    if ($original -ceq $BaseUrl) {
        if ($Pending.RecoveryCompatibilitySha256 -cne $ExpectedCompatibilitySha256) {return}
        return @{Historical=$false; BaseUrl=$BaseUrl; Version=$ExpectedVersion; Compatibility=$ExpectedCompatibilitySha256}
    }

    if ([version]$version -gt [version]$ExpectedVersion -or
        ([version]$version -eq [version]$ExpectedVersion -and $revision -ge [int]$target.Groups['revision'].Value)) {return}
    return @{Historical=$true; BaseUrl=$original; Version=$version; Compatibility=$Pending.RecoveryCompatibilitySha256}
}

function Read-BranespaceOriginalPins([string]$Text,[string]$VerifiedSigner) {
    # Match the generated literal header. No part of the old script is evaluated.
    $header = @(
        ('$Channel=''production'''), ('$BaseUrl=''' + $BaseUrl + ''''),
        ('$ExpectedVersion=''' + $ExpectedVersion + ''''), ('$ExpectedArchitecture=''' + $ExpectedArchitecture + ''''),
        ('$ExpectedCompatibilitySha256=''' + $ExpectedCompatibilitySha256 + '''')
    ) -join [char]10
    $pattern = '(?m)^' + [regex]::Escape($header) + '\n' +
        '\$ExpectedArchiveSha256=''(?<archive>[0-9a-f]{64})''\n' +
        '\[long\]\$ExpectedArchiveBytes=(?<bytes>[1-9][0-9]{0,18})\n' +
        '\$AllowedSignerSha256=@\(''(?<pin>[0-9a-f]{64})''(?:,''(?<pin>[0-9a-f]{64})''){0,7}\)$'
    $records = [regex]::Matches($Text.Replace(([string][char]13 + [char]10),[string][char]10),$pattern)
    if ($records.Count -ne 1) {throw 'The original signed installer does not match the recorded update.'}
    $fields = $records[0].Groups
    $size = [long]0
    if (![long]::TryParse($fields['bytes'].Value,[ref]$size) -or $size -le 0) {throw 'The original release size is invalid.'}
    $declared = @($fields['pin'].Captures | ForEach-Object {$_.Value})
    $signers = @($AllowedSignerSha256 | Where-Object {$declared -ccontains $_})
    if ($signers -cnotcontains $VerifiedSigner) {throw 'The original installer does not match the allowed publisher.'}
    return @{Archive=$fields['archive'].Value; Bytes=$size; Signers=$signers}
}

function Get-BranespaceOriginalPins([string]$Path) {
    # The protected staging directory is held. Keep this file immutable across
    # Windows signature validation and reading the exact same bytes.
    $stream = [IO.File]::Open($Path,'Open','Read','Read')
    try {
        if ($stream.Length -lt 1 -or $stream.Length -gt 262144) {throw 'The original installer has an invalid size.'}
        $signature = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $Path
        if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
            !$signature.SignerCertificate -or !$signature.TimeStamperCertificate) {throw 'Windows could not verify the original installer signature.'}
        $hash = [Security.Cryptography.SHA256]::Create()
        try {$pin = [BitConverter]::ToString($hash.ComputeHash($signature.SignerCertificate.RawData)).Replace('-','').ToLowerInvariant()}
        finally {$hash.Dispose()}
        if ($AllowedSignerSha256 -cnotcontains $pin) {throw 'The original installer publisher is no longer allowed.'}
        $reader = [IO.StreamReader]::new($stream,[Text.UTF8Encoding]::new($false,$true),$true)
        try {return Read-BranespaceOriginalPins ($reader.ReadToEnd()) $pin}
        finally {$reader.Dispose()}
    } finally {$stream.Dispose()}
}

function Confirm-BranespaceDirectRepair([string]$Question) {
    if ($Host.Name -ne 'ConsoleHost' -or ![Environment]::UserInteractive -or
        [Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {return $false}
    try {return (Read-Host ($Question + ' [y/N]')) -in @('y','yes')}
    catch [System.Management.Automation.PSInvalidOperationException] {return $false}
}
