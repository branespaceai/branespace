# The current download always has its own release pins. These older selections
# come from the issued direct installers, so a newer bootstrap can finish their
# original transactions without fetching or executing another PowerShell script.
function Get-BranespaceDirectRepair($Pending) {
    $root = 'https://branespace.ai/downloads/windows/production'
    $versionPattern = '[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}'
    $target = [regex]::Match($BaseUrl, ('\A' + [regex]::Escape($root) +
        '/(?<version>' + $versionPattern + ')/x86_64/(?<revision>[1-9][0-9]{0,3})\z'))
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
    $original = "$root/$version/x86_64/$revision"
    if ($Pending.RecoveryInstaller -cne ($original + '/install.ps1')) {return}
    if ($original -ceq $BaseUrl) {
        if ($Pending.RecoveryCompatibilitySha256 -cne $ExpectedCompatibilitySha256) {return}
        return @{BaseUrl=$BaseUrl; Version=$ExpectedVersion; Compatibility=$ExpectedCompatibilitySha256
            Archive=$ExpectedArchiveSha256; Bytes=$ExpectedArchiveBytes; Signers=$AllowedSignerSha256}
    }

    $signer = 'c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af'
    if ($AllowedSignerSha256 -cnotcontains $signer -or [version]$version -gt [version]$ExpectedVersion -or
        ([version]$version -eq [version]$ExpectedVersion -and $revision -ge [int]$target.Groups['revision'].Value)) {return}
    $releases = @{
        '0.1.0/1' = @{Compatibility='aaf5d3914b0efb7e73ffba438d3474e4f050e88748c964e49016f48b05dfbd2f'
            Archive='eebcdce40c7d6f183acf24f8bdbd0f835cecf1e805ec3bc203633c1bb3411bd2'; Bytes=95293098}
        '0.1.0/2' = @{Compatibility='c4c81a95c97982632a328f5b16bc39b593c51d1164b3a7e2cd50a609f1b5e542'
            Archive='4bd2bf22b3d0884a99ab6c9cd415769c9f5087e39c1d47477d48c57ceb50bbbc'; Bytes=95305389}
        '0.1.0/3' = @{Compatibility='46dba8bf52e3cbe82f2c7dc077adb4952333361df595b01162eabe94aa834641'
            Archive='d5372cc1a265d0f8791c5880f1a0ffb17a7a1ee8bc2ee918f1432e1689d30cea'; Bytes=95387374}
    }
    $release = $releases["$version/$revision"]
    if (!$release -or $release.Compatibility -cne $Pending.RecoveryCompatibilitySha256) {return}
    return @{BaseUrl=$original; Version=$version; Compatibility=$release.Compatibility
        Archive=$release.Archive; Bytes=$release.Bytes; Signers=@($signer)}
}

function Confirm-BranespaceDirectRepair([string]$Question) {
    if ($Host.Name -ne 'ConsoleHost' -or ![Environment]::UserInteractive -or
        [Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {return $false}
    try {return (Read-Host ($Question + ' [y/N]')) -in @('y','yes')}
    catch [System.Management.Automation.PSInvalidOperationException] {return $false}
}
