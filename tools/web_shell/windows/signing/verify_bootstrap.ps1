#Requires -Version 5.1
<# Verify one reviewed, locally generated script and its publisher-signed result. #>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$UnsignedPath,
    [Parameter(Mandatory)][string]$SignedPath,
    [Parameter(Mandatory)][ValidatePattern('\A[0-9a-f]{64}\z')][string]$UnsignedSha256,
    [Parameter(Mandatory)][ValidatePattern('\A[0-9a-f]{64}\z')][string]$SignedSha256,
    [Parameter(Mandatory)][ValidatePattern('\A[0-9a-f]{64}\z')][string]$SignerSha256
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
function Read-Bootstrap([IO.FileStream]$stream, [long]$maximum) {
    if ($stream.Length -lt 1 -or $stream.Length -gt $maximum) {throw 'Bootstrap size is outside the release bound.'}
    $reader=[IO.BinaryReader]::new($stream,[Text.Encoding]::ASCII,$true)
    try { $bytes=$reader.ReadBytes([int]$stream.Length) } finally { $reader.Dispose() }
    if ($bytes.Length -ne $stream.Length) {throw 'Could not read the complete bootstrap.'}
    return ,$bytes
}
function Get-Digest([byte[]]$bytes) {
    $sha=[Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
}
if ([IO.Path]::GetExtension($SignedPath) -ine '.ps1') {throw 'Select a PowerShell script.'}
$source=[IO.File]::OpenRead($UnsignedPath)
try {
    $signed=[IO.File]::OpenRead($SignedPath)
    try {
        $body=Read-Bootstrap $source 65536
        $file=Read-Bootstrap $signed ($body.Length + 32768)
        if ((Get-Digest $body) -cne $UnsignedSha256 -or (Get-Digest $file) -cne $SignedSha256) {
            throw 'Bootstrap bytes differ from the selected source or signed artifact.'
        }
        $utf8=[Text.UTF8Encoding]::new($false,$true)
        $original=$utf8.GetString($body); $text=$utf8.GetString($file)
        if ($original -cnotmatch '\A[\x09\x0a\x0d\x20-\x7e]+\n\z' -or
            $original.Contains('# SIG #') -or -not $text.StartsWith($original,[StringComparison]::Ordinal)) {
            throw 'Signed bootstrap does not preserve the reviewed source.'
        }
        $block='\A(?:\r?\n)?# SIG # Begin signature block\r?\n(?:# [A-Za-z0-9+/=]{1,120}\r?\n)+# SIG # End signature block(?:\r?\n)?\z'
        if ($text.Substring($original.Length) -cnotmatch $block) {throw 'Unexpected signed bootstrap suffix.'}
        $signature=Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $signed.Name
        if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
            $null -eq $signature.SignerCertificate -or $null -eq $signature.TimeStamperCertificate -or
            (Get-Digest $signature.SignerCertificate.RawData) -cne $SignerSha256) {
            throw 'Bootstrap Authenticode signature, timestamp or publisher failed verification.'
        }
        [ordered]@{ schema='branespace.windows_bootstrap_signature.v1'; unsigned_sha256=$UnsignedSha256
            unsigned_bytes=$body.Length; signed_sha256=$SignedSha256; signed_bytes=$file.Length
            signer_sha256=$SignerSha256; timestamped=$true; verified=$true; qualified=$false } | ConvertTo-Json -Compress
    } finally { $signed.Dispose() }
} finally { $source.Dispose() }
