# DIRECT_REPAIR
$original = $null
$continueUpdate = $false
if ($Resume -and $Action -ne 'Install') {throw 'Use -Resume with the normal install command.'}
function Get-BranespacePackageStatus([string]$Directory) {
    & {
# EMBEDDED_STATUS_REPORT
    } -ApplicationDirectory $Directory
}
if ($Action -in @('Status','Install','Repair')) {
    $pending = try {
        Get-BranespacePackageStatus $ApplicationDirectory
    } catch {
        # Preserve the explicit operator path on older/private distributions.
        if (!$repair -or !$RepairRequestId) {throw}
        $null
    }
    if ($Action -eq 'Status') {return $pending}
    if ($pending -and $pending.Record -ceq 'installer-running-with-reservation') {throw $pending.Guidance}
    if ($pending -and $pending.RecoveryInstaller) {
        if ($RepairRequestId -and $RepairRequestId -cne $pending.Request) {
            throw 'The supplied request ID belongs to a different update. Run this installer with -Action Repair to finish the recorded update.'
        }
        $original = Get-BranespaceDirectRepair $pending
        if (!$original) {
            if ($Channel -ceq 'production' -and $BaseUrl -cmatch '\Ahttps://branespace\.ai/downloads/windows/production/[^/]+/x86_64/[1-9][0-9]{0,3}/chocolatey\z') {
                throw 'An earlier direct Branespace update needs to finish before switching to Chocolatey. Use the uninstall button at https://docs.branespace.ai/windows-installation#windows-update-recovery.'
            }
            throw ('Use the original signed installer: ' + $pending.RecoveryInstaller + ' Arguments: ' + $pending.RepairArguments)
        }
        $label = $pending.Version + ' (build ' + $pending.Revision + ')'
        if (!$repair) {
            $continueUpdate = $original.BaseUrl -cne $BaseUrl -and !$PayloadDirectory
            $question = 'Finish the interrupted Branespace update to ' + $label + '?'
            if ($continueUpdate) {
                $newBuild = $BaseUrl.Substring($BaseUrl.LastIndexOf('/') + 1)
                $question = 'Finish the interrupted update to ' + $label + ', then install ' + $ExpectedVersion + ' (build ' + $newBuild + ')?'
            }
            if (!$Resume -and !(Confirm-BranespaceDirectRepair $question)) {
                if ($continueUpdate) {throw 'The earlier update is paused. Run this installer with -Resume to finish it and install the selected build.'}
                throw 'The earlier update is paused. Run this installer with -Action Repair to finish that build.'
            }
        }
    } elseif ($repair -and !$RepairRequestId) {
        throw 'No interrupted direct update could be confirmed. Use -Action Status for the installer details.'
    } elseif (!$repair -and $pending -and $pending.Request) {
        throw $pending.Guidance
    }
}
