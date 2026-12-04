if (!$original) {
    Invoke-BranespacePackageTransaction
    return
}

# Keep the original pins and request scoped to this repair. A subsequent
# update uses the pins in the running installer and allocates its own request.
$completed = & {
    $Action = 'Repair'
    $repair = $true
    $RepairRequestId = $pending.Request
    $BaseUrl = $original.BaseUrl
    $ExpectedVersion = $original.Version
    $ExpectedCompatibilitySha256 = $original.Compatibility
    $ExpectedArchiveSha256 = $original.Archive
    $ExpectedArchiveBytes = $original.Bytes
    $AllowedSignerSha256 = $original.Signers
    Invoke-BranespacePackageTransaction
}
if ($completed.completed -ne $true -or $completed.operation -cne 'repair' -or
    $completed.request_id -cne $pending.Request -or $completed.application -cne $ApplicationDirectory -or
    $completed.version -cne $original.Version -or $completed.architecture -cne $ExpectedArchitecture) {
    throw 'The original update has no matching completion. Keep the installer files.'
}
Write-Host ('Finished the interrupted update to Branespace ' + $label + '.')
if (!$continueUpdate) {
    $completed
    return
}

$now = Get-BranespacePackageStatus $ApplicationDirectory
if ($now.Record -cne 'absent' -or $now.RunningInstallers -ne 0 -or ![IO.Directory]::Exists($ApplicationDirectory)) {
    throw 'The earlier update finished, but the application is no longer ready for the newer build.'
}
$directory = Get-Item -LiteralPath $ApplicationDirectory -Force
$distribution = Get-Item -LiteralPath (Join-Path $directory.FullName 'distribution.json') -Force
if (($directory.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $distribution.PSIsContainer -or
    ($distribution.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $distribution.Length -gt 8192 -or
    (Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath $distribution.FullName -Algorithm SHA256).Hash -ine $pending.RecoveryDistributionSha256) {
    throw 'The earlier update finished, but the installed release changed before the newer update.'
}
# The second native operation must be an update even if a concurrent removal
# changes the installation after this check. It cannot become a fresh install.
$requireExistingApplication = $true
Invoke-BranespacePackageTransaction
