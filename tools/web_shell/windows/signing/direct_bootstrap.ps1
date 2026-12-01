function ReadDirectScriptCms([string]$signed,[int]$bodyLength,[string]$pin) {
    $observed=Get-AuthenticodeSignature -LiteralPath $signed
    if ($observed.Status -ne 'Valid' -or $observed.SignatureType -ne 'Authenticode' -or -not $observed.TimeStamperCertificate -or
        (CertificateHash $observed.SignerCertificate) -cne $pin) { throw 'Unexpected embedded signature, publisher or timestamp.' }
    $signedBytes=[IO.File]::ReadAllBytes($signed)
    $block=[Text.Encoding]::ASCII.GetString($signedBytes,$bodyLength,$signedBytes.Length-$bodyLength)
    $parts=@([regex]::Matches($block,'(?m)^# ([A-Za-z0-9+/=]{1,64})\r$') | ForEach-Object {$_.Groups[1].Value})
    if ($PSVersionTable.PSVersion.Major -ge 7) {Add-Type -AssemblyName System.Security.Cryptography.Pkcs} else {Add-Type -AssemblyName System.Security}
    $cms=[Security.Cryptography.Pkcs.SignedCms]::new();$cms.Decode([Convert]::FromBase64String(($parts -join '')))
    if ($cms.ContentInfo.ContentType.Value -cne '1.3.6.1.4.1.311.2.1.4' -or $cms.SignerInfos.Count -ne 1 -or
        $cms.SignerInfos[0].DigestAlgorithm.Value -cne '2.16.840.1.101.3.4.2.1' -or
        (CertificateHash $cms.SignerInfos[0].Certificate) -cne $pin -or
        @($cms.SignerInfos[0].UnsignedAttributes | Where-Object {$_.Oid.Value -in @('1.3.6.1.4.1.311.3.3.1','1.2.840.113549.1.9.16.2.14')}).Count -ne 1) {
        throw 'The script does not carry one SHA-256 Authenticode signature and an RFC 3161 timestamp.'
    }
    return (CertificateHash $observed.TimeStamperCertificate)
}

function SignFrozenDirectBootstrap($scanner) {
    $root=$env:GITHUB_WORKSPACE
    $inputFile=Join-Path $root 'install.ps1'
    $expected='67d16477233255ec7968439aab2a66c0b5f46e2911bfba9d45c1267b292f586d'
    $script:stage='capture-unsigned-direct-bootstrap'
    $item=Get-Item -LiteralPath $inputFile -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.Length -ne 29375 -or $item.Length -gt 65536 -or
        @(Get-Item -LiteralPath $inputFile -Stream * | Where-Object {$_.Stream -ne ':$DATA'}).Count -or
        (Get-AuthenticodeSignature -LiteralPath $inputFile).Status -ne 'NotSigned') {
        throw 'Expected the ordinary unsigned direct bootstrap.'
    }
    $raw=[IO.File]::ReadAllBytes($inputFile)
    if ([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($raw)).ToLowerInvariant() -cne $expected) {
        throw 'The independently selected bootstrap changed.'
    }
    $in=Join-Path $work 'selected';$out=Join-Path $work 'bootstrap'
    $null=New-Item -ItemType Directory -Path $in,$out
    $captured=Join-Path $in 'install.ps1';[IO.File]::WriteAllBytes($captured,$raw)
    & python -I -B (Join-Path $root 'bootstrap_body.py') --original $captured --expected $expected
    if ($LASTEXITCODE) {throw 'The release renderer input was refused.'}
    $script:stage='scan-and-sign-direct-bootstrap'
    $candidate=SignScannedFile $scanner $captured (Join-Path $work 'vendor-bootstrap')
    $script:stage='verify-direct-bootstrap'
    $candidateInfo=Get-Item -LiteralPath $candidate -Force
    if ($candidateInfo.PSIsContainer -or ($candidateInfo.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $candidateInfo.Length -le $raw.Length -or $candidateInfo.Length -gt 65536) { throw 'Unsupported returned script size.' }
    $signed=Join-Path $out 'install.ps1';[IO.File]::Copy($candidate,$signed,$false)
    & python -I -B (Join-Path $root 'bootstrap_body.py') --original $captured --expected $expected --signed $signed
    if ($LASTEXITCODE) {throw 'The returned script changed its original body.'}
    VerifySigned $signed
    $timestampSigner=ReadDirectScriptCms $signed $raw.Length $pin
    $digest=(Get-FileHash -LiteralPath $signed).Hash.ToLowerInvariant()
    $proofText=@(& (Join-Path $PSScriptRoot 'verify_bootstrap.ps1') -UnsignedPath $captured -SignedPath $signed -UnsignedSha256 $expected -SignedSha256 $digest -SignerSha256 $pin)
    if ($proofText.Count -ne 1) {throw 'The native product verifier did not return one bootstrap receipt.'}
    $proof=$proofText[0] | ConvertFrom-Json -AsHashtable
    if ($proof.Keys.Count -ne 9 -or $proof.schema -cne 'branespace.windows_bootstrap_signature.v1' -or
        $proof.unsigned_sha256 -cne $expected -or $proof.unsigned_bytes -ne $raw.Length -or
        $proof.signed_sha256 -cne $digest -or $proof.signed_bytes -ne $candidateInfo.Length -or
        $proof.signer_sha256 -cne $pin -or $proof.timestamped -ne $true -or $proof.verified -ne $true -or $proof.qualified -ne $false) {
        throw 'Native product and private script verification disagree.'
    }
    [IO.File]::WriteAllText((Join-Path $out 'verification.json'),$proofText[0]+"`n",[Text.UTF8Encoding]::new($false))
    $script:report.bootstrap=$proof
    $script:report.timestamp_signer_sha256=$timestampSigner
    $script:report.checks+='exact-rendered-body-and-one-valid-timestamped-authenticode-signature'
    $script:report.checks+='first-party-bootstrap-verifier-agreed'
    $script:report.signing_outcome='verified'
}
