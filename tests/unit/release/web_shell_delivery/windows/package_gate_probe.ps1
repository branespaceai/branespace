#Requires -Version 5.1
# Disposable OS experiment. No Branespace application, instance or release is installed.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_WINDOWS_GATE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the explicitly enabled disposable Windows CI runner.'
}
$work = Join-Path $env:RUNNER_TEMP ('brane-image-gate-' + [Guid]::NewGuid().ToString('N'))
$application = Join-Path $work 'application'
$retained = Join-Path $work 'retained'
$null = New-Item -ItemType Directory -Path $application
$executable = Join-Path $application 'InertGate.exe'
$source = Join-Path $work 'InertGate.cs'
$utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText($source, @'
using System;
using System.Threading;
public class InertGate {
    public static int Main(string[] args) {
        Console.WriteLine("ready");
        Console.Out.Flush();
        using (EventWaitHandle stop = EventWaitHandle.OpenExisting(args[0])) {
            return stop.WaitOne(30000) ? 0 : 91;
        }
    }
}
'@, $utf8)
$result = [ordered]@{ qualified=$false; passed=$false; stage='compile'; checks=@() }
$process = $null
$gate = $null
$eventName = 'Local\BranespaceInertGate-' + [Guid]::NewGuid().ToString('N')
$stopEvent = New-Object Threading.EventWaitHandle($false, [Threading.EventResetMode]::ManualReset, $eventName)
function Record([string]$name) {
    $script:result.stage = $name
    $script:result.checks += $name
    Write-Host $name
}
function StartFixture([string]$path) {
    $start = New-Object Diagnostics.ProcessStartInfo
    $null = $stopEvent.Reset()
    $start.FileName = $path
    $start.Arguments = $eventName
    # A working directory outside the image tree prevents a CWD lock from
    # masquerading as the executable file gate being investigated.
    $start.WorkingDirectory = $work
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    return [Diagnostics.Process]::Start($start)
}
function Ready($child) {
    $line = $child.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(10000) -or $line.Result -cne 'ready' -or $child.HasExited) {
        $exit = if ($child.HasExited) { $child.ExitCode } else { 'pending' }
        $stderr = if ($child.HasExited) { $child.StandardError.ReadToEnd() } else { '' }
        throw ("Inert fixture was not ready; exited={0}, code={1}, stderr={2}" -f $child.HasExited, $exit, $stderr)
    }
}
function StopFixture($child) {
    $null = $stopEvent.Set()
    if (-not $child.WaitForExit(10000) -or $child.ExitCode -ne 0) {
        throw ("Inert fixture did not exit cleanly; exited={0}, code={1}." -f $child.HasExited, $(if ($child.HasExited) { $child.ExitCode } else { 'pending' }))
    }
    $child.Dispose()
}
function NativeSharingFailure($errorRecord) {
    $exception = $errorRecord.Exception
    while ($null -ne $exception) {
        if ($exception -is [ComponentModel.Win32Exception]) {
            return $exception.NativeErrorCode -in @(5, 32)
        }
        if ($exception -is [IO.IOException]) {
            return ($exception.HResult -band 65535) -in @(5, 32)
        }
        $exception = $exception.InnerException
    }
    return $false
}
function RejectStart([string]$path) {
    try { $script:process = StartFixture $path } catch {
        if (-not (NativeSharingFailure $_)) { throw }
        return
    }
    throw 'A mapped executable was created while the installer held write custody.'
}
try {
    $compiler = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
    & $compiler /nologo /target:exe /platform:x64 "/out:$executable" $source
    if ($LASTEXITCODE -ne 0) { throw 'Inert fixture compiler failed.' }
    $share = [IO.FileShare]::Read -bor [IO.FileShare]::Delete
    $process = StartFixture $executable
    Ready $process
    $result.stage = 'inspect-active-image'
    try { $gate = [IO.File]::Open($executable, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, $share) }
    catch { if (-not (NativeSharingFailure $_)) { throw } }
    if ($null -ne $gate) { throw 'Write custody was acquired over a running image.' }
    Record 'running-image-rejects-installer-write-custody'
    StopFixture $process
    $process = $null
    $result.stage = 'acquire-idle-image'
    $gate = [IO.File]::Open($executable, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, $share)
    RejectStart $executable
    Record 'installer-write-custody-prevents-new-image-loading'
    # The hosted OS rejects renaming a directory with this open descendant.
    # Confirm that observed constraint instead of assuming a POSIX tree exchange.
    $result.stage = 'inspect-parent-rename'
    $parentRejected = $false
    try { [IO.Directory]::Move($application, $retained) } catch {
        if (-not (NativeSharingFailure $_)) { throw }
        $parentRejected = $true
    }
    if (-not $parentRejected -or -not [IO.Directory]::Exists($application) -or
        [IO.Directory]::Exists($retained)) { throw 'Parent rename did not retain the expected source tree.' }
    Record 'held-image-prevents-parent-directory-rename'

    # FileShare.Delete permits moving the held file itself. Its native gate
    # must continue to exclude execution by the new name without a handle gap.
    $retiredImages = Join-Path $work 'retired-images'
    $null = New-Item -ItemType Directory -Path $retiredImages
    $retiredImage = Join-Path $retiredImages 'InertGate.exe'
    $result.stage = 'move-held-image'
    [IO.File]::Move($executable, $retiredImage)
    if ([IO.File]::Exists($executable)) { throw 'The retired image still has its old name.' }
    RejectStart $retiredImage
    Record 'held-image-moves-without-permitting-execution'
    [IO.Directory]::Move($application, $retained)
    RejectStart $retiredImage
    Record 'remaining-tree-moves-while-retired-image-stays-gated'
    $gate.Dispose()
    $gate = $null
    $process = StartFixture $retiredImage
    Ready $process
    StopFixture $process
    $process = $null
    Record 'released-custody-permits-clean-image-start-and-stop'
    $result.passed = $true
} catch {
    $result.error = $_.Exception.ToString()
    throw
} finally {
    if ($null -ne $process) {
        if (-not $process.HasExited) { $process.Kill(); $null = $process.WaitForExit(5000) }
        $process.Dispose()
    }
    if ($null -ne $gate) { $gate.Dispose() }
    $stopEvent.Dispose()
    $report = $result | ConvertTo-Json -Depth 4
    $report | Set-Content -LiteralPath (Join-Path $env:RUNNER_TEMP 'windows-gate-result.json')
    Write-Host $report
}
