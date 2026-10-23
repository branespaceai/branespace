    # A signed candidate must preserve the selected distribution and trust policy.
    # This inspection reads one bounded inert ZIP entry and executes no candidate.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive=[IO.Compression.ZipFile]::OpenRead((Join-Path $workspace 'application.zip'))
    try {
        $entry=$null
        foreach ($item in $archive.Entries) {
            if ([string]::Equals($item.FullName,'distribution.json',[StringComparison]::OrdinalIgnoreCase)) {
                if ($null -ne $entry -or $item.FullName -cne 'distribution.json') {throw 'The candidate has ambiguous update settings.'}
                $entry=$item
            }
        }
        if ($null -eq $entry -or $entry.Length -lt 1 -or $entry.Length -gt 8192) {throw 'The candidate has no bounded update settings.'}
        $stream=$entry.Open()
        try {
            $bytes=[byte[]]::new([int]$entry.Length);$offset=0
            while ($offset -lt $bytes.Length) {
                $count=$stream.Read($bytes,$offset,$bytes.Length-$offset)
                if ($count -eq 0) {throw 'The candidate update settings are incomplete.'}
                $offset+=$count
            }
            if ($stream.ReadByte() -ne -1) {throw 'The candidate update settings exceed their declared size.'}
        } finally {$stream.Dispose()}
        $expected=[Text.UTF8Encoding]::new($false,$true).GetString([Convert]::FromBase64String($DistributionTemplate))
        $expected=$expected.Replace('~VERSION~',$ExpectedVersion).Replace('"~REVISION~"',[string]$ExpectedRevision).Replace('~COMPAT~',$ExpectedCompatibilitySha256)
        if ((Get-UpdateDigest $bytes) -cne (Get-UpdateDigest ([Text.Encoding]::UTF8.GetBytes($expected)))) {throw 'The candidate changes the installed update policy or differs from the selected release.'}
    } finally {$archive.Dispose()}
    Assert-UpdateConfiguration
