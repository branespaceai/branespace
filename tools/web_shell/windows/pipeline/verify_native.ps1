param([Parameter(Mandatory)][string]$Directory,[Parameter(Mandatory)][string]$SignerSha256)
$ErrorActionPreference='Stop'
foreach($name in @('Branespace.exe','BranespaceService.exe','BranespaceInstaller.exe')) {
    $signature=Get-AuthenticodeSignature -LiteralPath (Join-Path $Directory $name)
    if($signature.Status -ne 'Valid' -or $null -eq $signature.TimeStamperCertificate -or
       $signature.SignerCertificate.GetCertHashString('SHA256').ToLowerInvariant() -cne $SignerSha256) {
        throw 'Selected native image signature, timestamp or owner pin differs.'
    }
}
Write-Output 'THREE_PINNED_NATIVE_SIGNATURES_VERIFIED'
