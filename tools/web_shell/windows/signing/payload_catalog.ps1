# Exactly one public manifest representation is admitted. Encoded input preserves
# the builder's final LF through GitHub job outputs; it carries no credentials.
function WriteSelectedPayloadManifest([string]$file,[string]$text,[string]$encoded,[string]$expected) {
    if(([string]::IsNullOrEmpty($text)) -eq ([string]::IsNullOrEmpty($encoded))) {
        throw 'Select exactly one payload manifest representation.'
    }
    if($encoded) {
        if($encoded.Length -gt 5464 -or $encoded -cnotmatch '\A[A-Za-z0-9+/]+={0,2}\z') {
            throw 'Encoded payload manifest is invalid.'
        }
        $bytes=[Convert]::FromBase64String($encoded)
        if([Convert]::ToBase64String($bytes) -cne $encoded){throw 'Encoded payload manifest is not canonical.'}
    } else {
        $bytes=[Text.UTF8Encoding]::new($false,$true).GetBytes($text)
    }
    if($bytes.Length -lt 1 -or $bytes.Length -gt 4096){throw 'Payload manifest exceeds its bound.'}
    $stream=[IO.File]::Open($file,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try {$stream.Write($bytes,0,$bytes.Length);$stream.Flush($true)} finally {$stream.Dispose()}
    $null=CapturePayloadManifest $file $expected
}

# The trusted build supplies one closed manifest and its independently selected hash.
# This stage signs no executable, downloads no application and runs no candidate.
function CapturePayloadManifest([string]$file,[string]$expected) {
    if($expected -cnotmatch '\A[0-9a-f]{64}\z' -or $file -cne [IO.Path]::GetFullPath($file)) {
        throw 'An explicit manifest path and SHA-256 are required.'
    }
    $item=Get-Item -LiteralPath $file -Force
    if($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.Length -lt 1 -or $item.Length -gt 4096 -or
        @(Get-Item -LiteralPath $file -Stream *|Where-Object {$_.Stream -ne ':$DATA'}).Count) {
        throw 'The manifest must be one bounded ordinary file.'
    }
    $bytes=[IO.File]::ReadAllBytes($file)
    $algorithm=[Security.Cryptography.SHA256]::Create()
    try {$digest=[BitConverter]::ToString($algorithm.ComputeHash($bytes)).Replace('-','').ToLowerInvariant()} finally {$algorithm.Dispose()}
    if($digest -cne $expected){throw 'The manifest differs from its explicit selection.'}
    $text=[Text.UTF8Encoding]::new($false,$true).GetString($bytes)
    $version='(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})(?:(?:a|b|rc)[1-9][0-9]{0,3})?'
    $hex='[0-9a-f]{64}'
    $pattern='\A\{"schema":"branespace\.windows_download\.v1","version":"'+$version+
        '","architecture":"x86_64","compatibility_sha256":"'+$hex+'","archive_sha256":"'+$hex+
        '","archive_bytes":(?<archive>[1-9][0-9]{0,18}),"installer_sha256":"'+$hex+
        '","installer_bytes":(?<installer>[1-9][0-9]{0,18})\}\n\z'
    $match=[regex]::Match($text,$pattern,[Text.RegularExpressions.RegexOptions]::CultureInvariant)
    if(-not $match.Success -or [long]$match.Groups['archive'].Value -lt 1 -or
        [long]$match.Groups['installer'].Value -lt 256 -or [long]$match.Groups['installer'].Value -gt 4194304) {
        throw 'The manifest does not describe a supported Windows application payload.'
    }
    return @{bytes=$bytes;sha256=$digest}
}
function SignPayloadCatalog($captured,$scanner) {
    $output=Join-Path $work 'payload'
    $null=New-Item -ItemType Directory -Path $output
    $manifest=Join-Path $output 'payload.json';$catalog=Join-Path $output 'payload.cat'
    [IO.File]::WriteAllBytes($manifest,$captured.bytes)
    $null=Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
    $script:stage='scan-and-sign-application-catalog'
    SignCatalog $scanner $catalog
    $script:stage='verify-application-catalog'
    VerifySigned $catalog
    $observed=Microsoft.PowerShell.Security\Test-FileCatalog -Path $manifest -CatalogFilePath $catalog -Detailed
    if($observed.Status -ne 'Valid' -or $observed.HashAlgorithm -ne 'SHA256' -or
        $observed.CatalogItems.Count -ne 1 -or $observed.PathItems.Count -ne 1 -or
        -not $observed.CatalogItems.ContainsKey('payload.json') -or
        $observed.CatalogItems['payload.json'].ToLowerInvariant() -cne $captured.sha256 -or
        (Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash.ToLowerInvariant() -cne $captured.sha256) {
        throw 'The signed catalog does not authenticate the selected manifest.'
    }
    $script:report.manifest_sha256=$captured.sha256
    $script:report.catalog_sha256=(Get-FileHash -LiteralPath $catalog -Algorithm SHA256).Hash.ToLowerInvariant()
    $script:report.checks+='catalog-authenticates-exact-selected-manifest'
    $script:report.signing_outcome='verified'
}
