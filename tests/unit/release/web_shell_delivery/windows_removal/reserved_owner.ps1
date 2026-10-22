#Requires -Version 5.1
<# Coordinate a disposable ordinary-account removal under the real native hold.
The application and all instance data remain present; no Core is started. #>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][Diagnostics.Process]$Client,
    [Parameter(Mandatory=$true)][string]$Application,
    [Parameter(Mandatory=$true)][string]$Marker,
    [Parameter(Mandatory=$true)][scriptblock]$Freeze,
    [Parameter(Mandatory=$true)][scriptblock]$Reserve,
    [Parameter(Mandatory=$true)][scriptblock]$Release
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$utf8=[Text.UTF8Encoding]::new($false,$true)
function Send([string]$text) {
    $bytes=$utf8.GetBytes($text+"`n")
    $Client.StandardInput.BaseStream.Write($bytes,0,$bytes.Length)
    $Client.StandardInput.BaseStream.Flush()
}
function Line([string]$pattern) {
    $line=$Client.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(30000) -or $line.Result -cnotmatch $pattern) {
        throw ('Reserved owner did not reach '+$pattern)
    }
    return $line.Result
}
$ready=Line '^WINDOWS_REMOVAL_RESERVATION_READY [A-Za-z0-9+/=]+$'
$prefix=$utf8.GetString([Convert]::FromBase64String($ready.Split(' ')[1]))
$fields=$prefix.Split("`n")
if ($fields.Count -ne 5 -or $fields[0] -cne 'branespace.windows_package_retirement.v1' -or
    $fields[1] -cnotmatch '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' -or
    $fields[2] -cnotmatch '^[0-9a-f]{64}$' -or $fields[3] -cne $Application -or $fields[4] -cne '') {
    throw 'Ordinary fixture supplied an invalid removal prefix.'
}
if ((& $Freeze) -cne ('1 1 '+$fields[2])) {throw 'Removal prefix differs from the native inventory.'}
$hash=[Security.Cryptography.SHA256]::Create()
try {$digest=([BitConverter]::ToString($hash.ComputeHash($utf8.GetBytes($prefix)))).Replace('-','').ToLowerInvariant()}
finally {$hash.Dispose()}
$intent="branespace.windows_package_reservation.v1`n$($fields[1])`n$digest`n"
& $Reserve $intent
try {
    Send 'reserved'
    $null=Line '^WINDOWS_RESERVED_OWNER_RETIRED_REAL_TASK_DATA_AND_HOLD_PRESERVED$'
    $stream=[IO.File]::Open($Marker,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
    $reader=[IO.StreamReader]::new($stream)
    try {$observed=$reader.ReadToEnd()} finally {$reader.Dispose()}
    if ($observed -cne $intent) {throw 'Ordinary retirement changed the protected reservation.'}
} finally {& $Release}
if ([IO.File]::ReadAllText($Marker) -cne $intent) {throw 'Native close cleared the reservation.'}
Remove-Item -LiteralPath $Marker # Explicit fixture cleanup only, after verified retirement.
Send 'released'
$null=Line '^WINDOWS_STOPPED_OWNER_RETIRED_REAL_TASK_DATABASE_AND_FILES_PRESERVED$'
Write-Host 'WINDOWS_RESERVED_OWNER_RETIRED_REAL_TASK_DATA_AND_HOLD_PRESERVED'
