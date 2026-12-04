    if ($repair -and $original -and $original.Historical) {
        if ($PayloadDirectory -and ![IO.File]::Exists((Join-Path $PayloadDirectory 'install.ps1'))) {
            throw 'Put the original signed install.ps1 beside its offline package files to finish the interrupted update.'
        }
        Copy-BranespaceInput 'install.ps1' 262144
        $originalScript = Join-Path $workspace 'install.ps1'
        $oldPins = Get-BranespaceOriginalPins $originalScript
        [IO.File]::Delete($originalScript)
        $ExpectedArchiveSha256 = $oldPins.Archive
        $ExpectedArchiveBytes = $oldPins.Bytes
        $AllowedSignerSha256 = $oldPins.Signers
    }
    Copy-BranespaceInput 'payload.json' 4096
