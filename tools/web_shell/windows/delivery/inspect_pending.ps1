#Requires -Version 5.1
<# Read only the package's public operation metadata. This support report
does not start Branespace, perform repair, or open any workspace. #>
[CmdletBinding()]
param([string]$ApplicationDirectory = (Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Branespace'))
$ErrorActionPreference = 'Stop'
$app = [IO.Path]::GetFullPath($ApplicationDirectory).TrimEnd('\')
$parent = [IO.Path]::GetDirectoryName($app)
$marker = Join-Path $parent ('.' + [IO.Path]::GetFileName($app) + '.branespace-update-pending')

function Read-PackageText([string]$Path, [int]$Limit) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $item.Length -gt $Limit) { throw 'Unexpected installer metadata file.' }
    return [IO.File]::ReadAllText($item.FullName)
}

function Get-JournalStage([string]$Text, [string[]]$Record, [bool]$Archived) {
    $rows = $Text -csplit "\n"
    $steps = @('reserve-retained-tree','workspace','retain-old-entry-0','retain-old-entry-1',
        'retain-new-entry-0','retain-new-entry-1','retain-old-tree','place-new-tree','place-old-entry-0',
        'place-old-entry-1','place-new-entry-0','place-new-entry-1','files-published','complete-files')
    $count = $rows.Count - 11  # Four header fields, six file identities, and the final newline.
    if ($count -lt 0 -or $count -gt $steps.Count -or ($Archived -and $count -ne $steps.Count) -or
        $rows[-1] -cne '' -or $rows[0] -cne 'branespace.windows_application_publication.v1' -or
        $rows[1] -cne $Record[0] -or $rows[2] -cne $Record[1] -or $rows[3] -cne $Record[2]) {return 'unrecognized'}
    $order = @(0,1,2,4,3,5)
    for ($i = 0; $i -lt $order.Count; $i++) {
        if ($rows[4+$i] -cnotmatch ('^' + $order[$i] + '( (0|[1-9][0-9]{0,9})){7}$')) {return 'unrecognized'}
    }
    for ($i = 0; $i -lt $count; $i++) {
        if ($rows[10+$i] -cne $steps[$i]) {return 'unrecognized'}
    }
    if ($count -eq 0) {return 'checkpoint'}
    return $steps[$count-1]
}
$result = [ordered]@{
    RunningInstallers = @(Get-Process -Name BranespaceInstaller -ErrorAction SilentlyContinue).Count
    Record = 'absent'; Request = $null; Owner = $null; Version = $null; Revision = $null
    Journal = 'absent'; Receipt = $false; RemovalHelper = $false
}
if ($result.RunningInstallers) {
    $result.Record = 'installer-running'
} elseif (Test-Path -LiteralPath $marker) {
    $record = (Read-PackageText $marker 192) -csplit "\n"
    if ($record.Count -ne 4 -or $record[0] -cnotin @('branespace.windows_initial_install.v1','branespace.windows_package_reservation.v1') -or
        $record[1] -cnotmatch '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' -or
        $record[2] -cnotmatch '^[0-9a-f]{64}$' -or $record[3] -cne '') {throw 'Unrecognized installer reservation.'}
    $id = $record[1]
    $result.Record = $record[0]
    $result.Request = $id
    $receipt = "$app.branespace-completed.$id"
    $result.Receipt = Test-Path -LiteralPath $receipt -PathType Leaf
    $result.RemovalHelper = Test-Path -LiteralPath "$app.branespace-removal.$id" -PathType Container
    $live = Test-Path -LiteralPath "$marker.files" -PathType Leaf
    $archived = Test-Path -LiteralPath "$receipt.files" -PathType Leaf
    if ($live -or $archived) {
        $result.Journal = 'unrecognized'
        if ($live -ne $archived) {
            $path = if ($live) { "$marker.files" } else { "$receipt.files" }
            $result.Journal = Get-JournalStage (Read-PackageText $path 4096) $record $archived
        }
    }
    $distribution = Join-Path "$app.branespace-worker.$id" 'distribution.json'
    if (Test-Path -LiteralPath $distribution -PathType Leaf) {
        $w = (Read-PackageText $distribution 8192) | ConvertFrom-Json
        if ($w.schema -ceq 'branespace.application_distribution.v1' -and
            $w.platform -ceq 'windows' -and $w.architecture -ceq 'x86_64' -and
            $w.installation_owner -cin @('direct','chocolatey') -and
            $w.version -is [string] -and $w.version -cmatch '^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$' -and
            ($w.revision -is [int] -or $w.revision -is [long]) -and $w.revision -ge 1 -and $w.revision -le 9999) {
            $result.Owner = $w.installation_owner
            $result.Version = $w.version
            $result.Revision = [int]$w.revision
        }
    }
}
[pscustomobject]$result
