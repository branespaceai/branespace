    $operation=if ($uninstall) {'remove'} elseif ($repair) {'repair'} elseif ($requireExistingApplication -or [IO.Directory]::Exists($ApplicationDirectory)) {'update'} else {'install'}
    $arguments=@($operation,$ApplicationDirectory,$request)
    if (-not $uninstall) {$arguments+=@($ExpectedVersion,$ExpectedArchitecture,
        $ExpectedCompatibilitySha256,$ExpectedArchiveSha256,[string]$ExpectedArchiveBytes)+$AllowedSignerSha256}
    # Only the application path needs quoting beyond inert ASCII coordinates;
    # its trailing slash and quote/control characters were rejected above.
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=Join-Path $workspace 'BranespaceInstaller.exe'
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    $start.WorkingDirectory=[Environment]::SystemDirectory
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    Write-Host ('Running authenticated Branespace '+$operation+'.')
    $process=[Diagnostics.Process]::Start($start)
    # The native command emits only fixed phase/status lines and a request UUID;
    # ordinary participants never forward private data through these streams.
    $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
    # Native phase waits remain bounded. A verified backup can legitimately take
    # longer than ten minutes; observing it must not impose a total file-size limit.
    # Cancelling this observer never kills or retries an uncertain native update.
    while (-not $process.WaitForExit(10000)) {
        Write-Progress -Id 1 -Activity ('Branespace '+$operation) -Status 'Waiting for the authenticated installer to finish.'
    }
    if (-not $output.Wait(2000) -or -not $errors.Wait(2000)) {throw 'Installer output did not settle; retain this attempt for inspection.'}
    if ($process.ExitCode -ne 0) {throw ('Native installer exit '+$process.ExitCode+': '+$errors.Result.Trim())}
    $expected=if ($uninstall) {'removal-complete-instance-data-retained'} elseif ($repair) {'update-repair-complete'} elseif ($operation -ceq 'install') {'installation-complete'} else {'update-complete'}
    if (($output.Result -split '\r?\n') -cnotcontains $expected) {throw 'Installer did not confirm completion; retain this attempt for inspection.'}
    $nativeCompleted=$true
    Write-Host ('Branespace '+$ExpectedVersion+' '+$(if ($uninstall) {'removed; instance data retained.'} elseif ($repair) {'repaired.'} elseif ($operation -ceq 'install') {'installed.'} else {'updated.'}))
    [pscustomobject]@{completed=$true;operation=$operation;request_id=$request;version=$ExpectedVersion;architecture=$ExpectedArchitecture;application=$ApplicationDirectory}
