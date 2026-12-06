#Requires -Version 5.1
<# Read only the package's public operation metadata. This support report
does not start Branespace, perform repair, or open any workspace. #>
[CmdletBinding()]
param([string]$ApplicationDirectory = (Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Branespace'))
$ErrorActionPreference = 'Stop'
$app = [IO.Path]::GetFullPath($ApplicationDirectory).TrimEnd('\')
if ($app -notmatch '^[A-Za-z]:\\' -or ([IO.DriveInfo]::new($app.Substring(0,3))).DriveType -ne 'Fixed') {
    throw 'Select an application on a local fixed drive.'
}
$parent = [IO.Path]::GetDirectoryName($app)
$appName = [IO.Path]::GetFileName($app)
$marker = Join-Path $parent ('.' + $appName + '.branespace-update-pending')

function Read-PackageBytes([string]$Path, [int]$Limit) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Unexpected installer metadata file.'
    }
    $stream = [IO.File]::Open($Path,'Open','Read','Read')
    try {
        if ($stream.Length -gt $Limit) {throw 'Installer metadata exceeds its expected size.'}
        $reader = [IO.BinaryReader]::new($stream)
        $bytes = $reader.ReadBytes([int]$stream.Length)
        if ($bytes.Length -ne $stream.Length) {throw 'Incomplete installer metadata.'}
        return ,$bytes
    } finally { $stream.Dispose() }
}

function Read-PackageText([string]$Path, [int]$Limit) {
    return [Text.UTF8Encoding]::new($false,$true).GetString((Read-PackageBytes $Path $Limit))
}

function Get-PackageDigest([byte[]]$Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {return [BitConverter]::ToString($sha.ComputeHash($Bytes)).Replace('-','').ToLowerInvariant()}
    finally {$sha.Dispose()}
}

function Test-WorkerCompatibility([string]$Worker, [string]$Expected) {
    $release = Get-Item -LiteralPath (Join-Path $Worker 'release') -Force -ErrorAction SilentlyContinue
    if (!$release -or !$release.PSIsContainer -or ($release.Attributes -band [IO.FileAttributes]::ReparsePoint)) {return $false}
    $file = Join-Path $release.FullName 'shell-compatibility.json'
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) {return $false}
    return ('sha256:' + (Get-PackageDigest (Read-PackageBytes $file 1048576))) -ceq $Expected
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
    $volume = $null
    $objects = @()
    for ($i = 0; $i -lt $order.Count; $i++) {
        if ($rows[4+$i] -cnotmatch ('^' + $order[$i] + '( (0|[1-9][0-9]{0,9})){7}$')) {return 'unrecognized'}
        $fields = $rows[4+$i].Split(' ')
        foreach ($field in $fields) {if ([uint64]$field -gt [uint32]::MaxValue) {return 'unrecognized'}}
        if ($i -eq 0) {$volume = $fields[1]}
        $identity = $fields[2] + ' ' + $fields[3]
        if ($fields[1] -cne $volume -or $objects -ccontains $identity) {return 'unrecognized'}
        $objects += $identity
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
    RecoveryInstaller = $null; RecoveryCompatibilitySha256 = $null; RecoveryDistributionSha256 = $null
    RepairArguments = $null; Guidance = 'No pending package record was found.'
}
$directory = [IO.DirectoryInfo]::new($parent)
while ($null -ne $directory) {
    if ($directory.Exists -and ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Select the original local application directory without redirected parents.'
    }
    $directory = $directory.Parent
}
$hasMarker = Test-Path -LiteralPath $marker
if ($result.RunningInstallers) {
    $result.Record = 'installer-running'
    $result.Guidance = 'A Branespace installer is active. Wait for it to finish before checking again.'
    if ($hasMarker) {$result.Record = 'installer-running-with-reservation'}
} elseif ($hasMarker) {
    $markerText = Read-PackageText $marker 192
    $record = $markerText -csplit "\n"
    if ($record.Count -ne 4 -or $record[0] -cnotin @('branespace.windows_initial_install.v1','branespace.windows_package_reservation.v1') -or
        $record[1] -cnotmatch '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' -or
        $record[2] -cnotmatch '^[0-9a-f]{64}$' -or $record[3] -cne '') {throw 'Unrecognized installer reservation.'}
    $id = $record[1]
    $result.Record = $record[0]
    $result.Request = $id
    $result.Guidance = 'Keep the installer files. The retained records do not identify a recoverable direct update.'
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
    $worker = Get-Item -LiteralPath "$app.branespace-worker.$id" -Force -ErrorAction SilentlyContinue
    if ($worker -and (!$worker.PSIsContainer -or ($worker.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
        throw 'Unexpected original installer directory.'
    }
    $distribution = Join-Path "$app.branespace-worker.$id" 'distribution.json'
    if ($worker -and (Test-Path -LiteralPath $distribution -PathType Leaf)) {
        $bytes = Read-PackageBytes $distribution 8192
        $w = [Text.UTF8Encoding]::new($false,$true).GetString($bytes) | ConvertFrom-Json
        $fields = @($w.PSObject.Properties.Name)
        if ($fields -ccontains 'schema' -and $fields -ccontains 'platform' -and $fields -ccontains 'architecture' -and
            $fields -ccontains 'installation_owner' -and $fields -ccontains 'version' -and $fields -ccontains 'revision' -and
            $w.schema -ceq 'branespace.application_distribution.v1' -and
            $w.platform -ceq 'windows' -and $w.architecture -cin @('x86_64','arm64') -and
            ($w.installation_owner -ceq 'direct' -or ($w.architecture -ceq 'x86_64' -and $w.installation_owner -ceq 'chocolatey')) -and
            $w.version -is [string] -and $w.version -cmatch '^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}$' -and
            ($w.revision -is [int] -or $w.revision -is [long]) -and $w.revision -ge 1 -and $w.revision -le 9999) {
            $result.Owner = $w.installation_owner
            $result.Version = $w.version
            $result.Revision = [int]$w.revision
            $stageMarker = Join-Path $parent ('.' + $appName + '.branespace-next.' + $id + '.branespace-update-pending')
            if ($result.Record -ceq 'branespace.windows_package_reservation.v1' -and
                $result.Journal -cnotin @('absent','unrecognized') -and !$result.Receipt -and !$result.RemovalHelper -and
                $fields -ccontains 'origin' -and $fields -ccontains 'channel' -and $fields -ccontains 'track' -and
                $fields -ccontains 'compatibility_sha256' -and
                $w.installation_owner -ceq 'direct' -and $w.origin -ceq 'https://branespace.ai' -and
                $w.channel -ceq 'production' -and $w.track -ceq 'stable' -and
                $w.compatibility_sha256 -cmatch '^sha256:[0-9a-f]{64}$' -and
                (Test-Path -LiteralPath $stageMarker -PathType Leaf) -and (Read-PackageText $stageMarker 192) -ceq $markerText -and
                (Test-WorkerCompatibility $worker.FullName $w.compatibility_sha256)) {
                $result.RecoveryInstaller = 'https://branespace.ai/downloads/windows/production/' + $w.version + '/' + $w.architecture + '/' + $w.revision + '/install.ps1'
                $result.RecoveryCompatibilitySha256 = $w.compatibility_sha256.Substring(7)
                $result.RecoveryDistributionSha256 = Get-PackageDigest $bytes
                $result.RepairArguments = '-Action Repair -RepairRequestId ' + $id
                $result.Guidance = 'Use the signed installer at RecoveryInstaller with RepairArguments and the original application directory. It will verify the retained update before completing it.'
            }
        }
    }
    if ($result.Record -ceq 'branespace.windows_initial_install.v1') {
        $result.Guidance = 'The first installation was interrupted. Keep its files for inspection.'
    } elseif ($result.RemovalHelper) {
        $result.Guidance = 'Removal evidence is present. Keep the retained removal helper and application files.'
    } elseif ($result.Receipt) {
        $result.Guidance = 'Application file completion was recorded. Inspect workspace completion under its original Windows account.'
    } elseif ($result.Owner -ceq 'chocolatey') {
        $result.Guidance = 'Chocolatey owns this package. Keep its signed package and original transaction for manager recovery.'
    }
}
[pscustomobject]$result
