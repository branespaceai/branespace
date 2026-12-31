    # The accepted index binds this small manifest. Native signature verification
    # below still authenticates all bytes before candidate execution or disruption.
    $manifestBytes=Get-UpdateBytes (Join-Path $workspace 'payload.json') 4096
    if ($manifestBytes.Length -ne $ExpectedManifestBytes -or (Get-UpdateDigest $manifestBytes) -cne $ExpectedManifestSha256) {throw 'The downloaded manifest differs from the reviewed update.'}
    $manifestText=[Text.UTF8Encoding]::new($false,$true).GetString($manifestBytes)
    $manifestPattern='\A\{"schema":"branespace\.windows_download\.v1","version":"(?<version>'+$versionPattern+')","architecture":"'+$ExpectedArchitecture+'","compatibility_sha256":"(?<compatibility>'+$hexPattern+')","archive_sha256":"(?<archive>'+$hexPattern+')","archive_bytes":(?<archiveBytes>[1-9][0-9]{0,18}),"installer_sha256":"'+$hexPattern+'","installer_bytes":(?<installerBytes>[1-9][0-9]{0,18})\}\n\z'
    $manifest=[regex]::Match($manifestText,$manifestPattern,[Text.RegularExpressions.RegexOptions]::CultureInvariant)
    if (-not $manifest.Success -or $manifest.Groups['version'].Value -cne $ExpectedVersion -or $manifest.Groups['compatibility'].Value -cne $ExpectedCompatibilitySha256) {throw 'The update manifest is invalid.'}
    [long]$ExpectedArchiveBytes=$manifest.Groups['archiveBytes'].Value
    [long]$installerBytes=$manifest.Groups['installerBytes'].Value
    if ($ExpectedArchiveBytes -gt 2147483648 -or $installerBytes -gt 67108864) {throw 'The update exceeds its acquisition bound.'}
    $ExpectedArchiveSha256=$manifest.Groups['archive'].Value
