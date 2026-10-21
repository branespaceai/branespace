# Data-free native R&D rehearsal; neither a distribution nor release qualification.
# Supply the locally prepared, hash-checked ZIP as $NativePayloadBase64.
# Run in an Administrator PowerShell while CodexBuddy remains signed in.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not [Security.Principal.WindowsPrincipal]::new($identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'An Administrator PowerShell is required for this isolated native check.'
}
$owner = Get-LocalUser -Name CodexBuddy
if (-not $owner.Enabled -or (Get-LocalGroupMember -SID 'S-1-5-32-544' | Where-Object SID -eq $owner.SID)) {
    throw 'CodexBuddy must remain an enabled ordinary account.'
}
$payload = [Convert]::FromBase64String($NativePayloadBase64)
$sha = [Security.Cryptography.SHA256]::Create()
function Digest([byte[]]$bytes) { return ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
if ((Digest $payload) -cne $NativePayloadSha256) { throw 'Native fixture transfer differs.' }
Add-Type -AssemblyName System.IO.Compression
$memory = [IO.MemoryStream]::new($payload,$false)
$archive = [IO.Compression.ZipArchive]::new($memory,[IO.Compression.ZipArchiveMode]::Read)
$files = @{}
try {
    if ($archive.Entries.Count -ne 2) { throw 'Unexpected native fixture entries.' }
    foreach ($entry in $archive.Entries) {
        if ($entry.FullName -notin @('Branespace.exe','OwnerInspection.exe') -or
            $files.ContainsKey($entry.FullName) -or $entry.Length -gt 1048576) { throw 'Unexpected native fixture entry.' }
        $input = $entry.Open(); $output = [IO.MemoryStream]::new()
        try { $input.CopyTo($output); $bytes=$output.ToArray() } finally { $input.Dispose(); $output.Dispose() }
        if ((Digest $bytes) -cne $NativeFileHashes[$entry.FullName]) { throw 'Native image differs.' }
        $files[$entry.FullName]=$bytes
    }
} finally { $archive.Dispose(); $memory.Dispose(); $sha.Dispose() }
$work = Join-Path $env:ProgramFiles ('BranespaceNativeOwnerRnD-'+[guid]::NewGuid().ToString('N'))
$app = Join-Path $work 'application'
$bin = Join-Path $app 'bin'
$tools = Join-Path $work 'tools'
$null = New-Item -ItemType Directory -Path $bin,$tools
function Seal([string]$path,[bool]$directory) {
    $acl = if ($directory) {[Security.AccessControl.DirectorySecurity]::new()} else {[Security.AccessControl.FileSecurity]::new()}
    $acl.SetAccessRuleProtection($true,$false)
    $acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
    foreach ($sid in @('S-1-5-32-544','S-1-5-18','S-1-5-32-545')) {
        $rights = if ($sid -ceq 'S-1-5-32-545') {[Security.AccessControl.FileSystemRights]::ReadAndExecute} else {[Security.AccessControl.FileSystemRights]::FullControl}
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new([Security.Principal.SecurityIdentifier]::new($sid),$rights,[Security.AccessControl.AccessControlType]::Allow))
    }
    if ($directory) {[IO.Directory]::SetAccessControl($path,$acl)} else {[IO.File]::SetAccessControl($path,$acl)}
}
$image = Join-Path $bin 'Branespace.exe'
$probe = Join-Path $tools 'OwnerInspection.exe'
[IO.File]::WriteAllBytes($image,$files['Branespace.exe'])
[IO.File]::WriteAllBytes($probe,$files['OwnerInspection.exe'])
Seal $image $false; Seal $probe $false
Seal $bin $true; Seal $app $true; Seal $tools $true; Seal $work $true
$id = [guid]::NewGuid().ToString()
$start = [Diagnostics.ProcessStartInfo]::new()
$start.FileName = $probe
$start.Arguments = 'launch-native "'+$app+'" '+$owner.SID.Value+' '+$id
$start.UseShellExecute=$false; $start.CreateNoWindow=$true
$start.RedirectStandardOutput=$true; $start.RedirectStandardError=$true
$start.WorkingDirectory=$work
$process=[Diagnostics.Process]::Start($start)
$stdout=$process.StandardOutput.ReadToEndAsync(); $stderr=$process.StandardError.ReadToEndAsync()
$report=[ordered]@{qualified=$false;instance_changed=$false;database_opened=$false;password_supplied=$false;request_id=$id;native_peer_verified=$false;task_removed=$false;retained_diagnostics=$work}
try {
    if (-not $process.WaitForExit(30000) -or -not $stdout.Wait(2000) -or -not $stderr.Wait(2000)) {
        throw 'Native check did not settle; do not repeat this attempt.'
    }
    $report['native_exit']=$process.ExitCode
    $report['native_output']=$stdout.Result.Trim()
    $report['native_diagnostics']=$stderr.Result.Trim()
    $report.native_peer_verified=$process.ExitCode -eq 0 -and $stdout.Result.Trim() -ceq "ready`r`nnative-owner-launched-and-rejected-malformed-request`r`ntemporary-task-cleanup=1"
    $scheduler=New-Object -ComObject Schedule.Service; $scheduler.Connect()
    try { $null=$scheduler.GetFolder('\').GetTask('\ai.branespace.package-inspect.'+$id) } catch {
        $cause=$_.Exception; while ($null -ne $cause.InnerException) {$cause=$cause.InnerException}
        $report.task_removed=$cause.HResult -eq -2147024894
    }
    $report['passed']=$report.native_peer_verified -and $report.task_removed
} finally {
    $json=$report | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText((Join-Path $work 'result.json'),$json)
    Write-Host $json
    $process.Dispose()
}
