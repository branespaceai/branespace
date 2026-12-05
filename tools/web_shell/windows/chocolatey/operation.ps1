    # Fixed package and source; no dependencies, remembered arguments or fallback.
    # The process-only handoff avoids saving a temporary path in package parameters.
    Assert-ChocolateyInventory (GetChocolateyVersion $InstalledVersion $InstalledRevision)
    Assert-UpdateConfiguration
    $handoff=[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject @($workspace,$ApplicationDirectory) -Compress)))
    # Keep Chocolatey's file log active. Its 2.7.5 --no-color switch detaches that log.
    $arguments=@('upgrade','branespace','--version',$packageVersion,'--source',$workspace,
        '--yes','--pre','--no-progress','--ignore-dependencies','--ignore-remembered-arguments',
        '--fail-on-not-installed','--fail-on-unfound','--execution-timeout','0')
    $process=[Diagnostics.Process]::Start((New-ChocolateyProcess $arguments $handoff))
    $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
    # Observe without killing or retrying an uncertain native operation/backup.
    while(-not $process.WaitForExit(10000)) {
        Write-Progress -Id 1 -Activity 'Branespace update' -Status 'Waiting for Chocolatey and the native installer.'
    }
    if(-not $output.Wait(2000) -or -not $errors.Wait(2000) -or $process.ExitCode -ne 0) {
        throw 'Chocolatey did not confirm the update. Retain this attempt and inspect its installation log before repair.'
    }
    Assert-ChocolateyInventory $packageVersion
    if((Get-UpdateDigest (Get-UpdateBytes (Join-Path $ApplicationDirectory 'distribution.json') 8192)) -cne
        (Get-UpdateDigest ([Text.Encoding]::UTF8.GetBytes($expected)))) {throw 'The installed application differs from the selected update.'}
    $nativeCompleted=$true
    Write-Host ('Branespace '+$ExpectedVersion+' updated through Chocolatey.')
    [pscustomobject]@{completed=$true;operation='update';version=$ExpectedVersion;revision=$ExpectedRevision;application=$ApplicationDirectory}
