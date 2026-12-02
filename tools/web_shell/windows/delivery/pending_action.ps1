# The report only advises. Continuing a prior update always uses the explicit
# Repair action and the existing, independently authenticated native installer.
if ($Action -in @('Status','Install')) {
    $pending = & {
# EMBEDDED_STATUS_REPORT
    } -ApplicationDirectory $ApplicationDirectory
    if ($Action -eq 'Status') {return $pending}
    if ($pending.Record -ceq 'installer-running-with-reservation') {throw $pending.Guidance}
    if ($pending.Request) {
        $message = 'Pending Branespace package operation ' + $pending.Request + '. ' + $pending.Guidance
        if ($pending.RecoveryInstaller) {
            $message += ' Original signed installer: ' + $pending.RecoveryInstaller + ' Arguments: ' + $pending.RepairArguments
        }
        throw $message
    }
}
