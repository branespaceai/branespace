#Requires -Version 5.1
<# A real native reservation permits only same-account retirement of existing
records. This fixture never starts an instance or deletes application files. #>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Application,
    [Parameter(Mandatory=$true)][string]$Marker,
    [Parameter(Mandatory=$true)][object[]]$Accounts,
    [Parameter(Mandatory=$true)][scriptblock]$Native,
    [Parameter(Mandatory=$true)][scriptblock]$Freeze,
    [Parameter(Mandatory=$true)][scriptblock]$Reserve,
    [Parameter(Mandatory=$true)][scriptblock]$Release
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$utf8=[Text.UTF8Encoding]::new($false,$true)
$label='ai.branespace.desktop.000000000000000000000003'
$records=@()
foreach ($account in $Accounts) {
    $records+=('branespace.windows_package_consumer.v1' + "`n" + $account.Sid.Value + "`n" +
        $label + "`n12345678-1234-1234-1234-123456789abc`n" + ('a'*64) + "`n" + ('b'*64) + "`n")
}
for ($i=0;$i -lt $records.Count;$i++) {
    $old=$records[$i]+"preparing`n";$next=$records[$i]+"active`n"
    $null=& $Native ('change 0 '+$old.Length) '^1$' $i $old
    $null=& $Native ('change {0} {1}' -f $old.Length,$next.Length) '^1$' $i ($old+$next)
}
$inventory=& $Freeze
if ($inventory -cnotmatch '^1 2 ([0-9a-f]{64})$') {throw 'Unexpected removal fixture inventory.'}
$id=[guid]::NewGuid().ToString()
$prefix="branespace.windows_package_retirement.v1`n$id`n$($Matches[1])`n$Application`n"
function Intent([string]$value) {
    $hash=[Security.Cryptography.SHA256]::Create()
    try {$digest=([BitConverter]::ToString($hash.ComputeHash($utf8.GetBytes($value)))).Replace('-','').ToLowerInvariant()}
    finally {$hash.Dispose()}
    return "branespace.windows_package_reservation.v1`n$id`n$digest`n"
}
function ReadIntent {
    $stream=[IO.File]::Open($Marker,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
    $reader=[IO.StreamReader]::new($stream)
    try {return $reader.ReadToEnd()} finally {$reader.Dispose()}
}
function Retire([string]$value,[string]$before,[string]$after,[int]$account,[string]$expected) {
    $operation='retire-reserved {0} {1} {2}' -f $utf8.GetByteCount($value),$before.Length,$after.Length
    $null=& $Native $operation $expected $account ($value+$before+$after)
}
$before=$records[0]+"active`n";$after=$records[0]+"retiring`n"
Retire $prefix $before $after 0 '^-3$' # No reservation exists.
# Even an otherwise protected reservation for an update cannot be reinterpreted.
$wrongKind=$prefix.Replace('windows_package_retirement','windows_package_preparation')
$wrongIntent=Intent $wrongKind
& $Reserve $wrongIntent
try {Retire $wrongKind $before $after 0 '^-1$'} finally {& $Release}
if ((ReadIntent) -cne $wrongIntent) {throw 'Wrong-kind rejection changed the hold.'}
Remove-Item -LiteralPath $Marker # Explicit disposable-fixture cleanup only.
$intent=Intent $prefix
& $Reserve $intent
try {
    $null=& $Native 'owner' '^-4$' 0 ''
    $null=& $Native ('change {0} {1}' -f $before.Length,$after.Length) '^-4$' 0 ($before+$after)
    Retire $prefix $before $after 1 '^-1$' # The other ordinary account.
    Retire $prefix $before $after -1 '^-1$' # Administrator is not the record owner.
    Retire ($prefix.Replace($id,[guid]::NewGuid().ToString())) $before $after 0 '^-1$'
    Retire ($prefix.Replace($Application,$Application+'-other')) $before $after 0 '^-1$'
    Retire ($prefix+"extra`n") $before $after 0 '^-1$'
    Retire $prefix $before ($after.Replace(('a'*64),('c'*64))) 0 '^-1$'
    Retire $prefix $before $before 0 '^-1$'
    Retire $prefix $before '' 0 '^-1$'
    Retire $prefix '' ($records[0]+"preparing`n") 0 '^-1$'
    for ($i=0;$i -lt $records.Count;$i++) {
        $before=$records[$i]+"active`n";$after=$records[$i]+"retiring`n"
        Retire $prefix $before $after $i '^1$'
        Retire $prefix $before $after $i '^-3$' # Lost replies do not authorize replay.
        Retire $prefix $after $before $i '^-1$'
        Retire $prefix $after '' $i '^1$'
        Retire $prefix $after '' $i '^-3$'
    }
    $fresh=$records[0]+"preparing`n"
    $null=& $Native ('change 0 '+$fresh.Length) '^-4$' 0 $fresh
    if ((ReadIntent) -cne $intent) {throw 'Retirement changed the pending record.'}
} finally {& $Release}
if ((ReadIntent) -cne $intent) {throw 'Closing native custody cleared the hold.'}
Remove-Item -LiteralPath $Marker # Test cleanup; the product requires explicit completion.
if ((& $Freeze) -cnotmatch '^1 0 [0-9a-f]{64}$') {throw 'Reserved retirement left a consumer record.'}
