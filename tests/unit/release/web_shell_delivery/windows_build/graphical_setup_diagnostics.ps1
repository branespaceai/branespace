# Compile the prepared GUI as a test library, without running installation or elevation.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Source)
$ErrorActionPreference = 'Stop'
$runtime = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
$library = Join-Path $Source 'diagnostics-test.dll'
if (Test-Path -LiteralPath $library) { throw 'Expected a fresh test directory' }
Push-Location -LiteralPath $Source
try {
    & (Join-Path $runtime 'csc.exe') /nologo /target:library /warnaserror+ /out:diagnostics-test.dll /reference:System.Windows.Forms.dll /reference:System.Drawing.dll Program.cs Recovery.cs protected.cs staging.cs
    if ($LASTEXITCODE -ne 0) { throw 'Test compilation failed' }
    $type = [Reflection.Assembly]::LoadFile($library).GetType('Branespace.Setup')
    $describe = $type.GetMethod('UpgradeFailure', [Reflection.BindingFlags]'Static,NonPublic')
    $request = '11111111-2222-4333-8444-555555555555'
    $native = "Native installer exit 75: Branespace installation did not complete: request=$request phase=publication."
    $private = 'fixture private message'
    $prefix = "Setup could not verify the upgrade. Keep Branespace installed.`r`nChocolatey exit 1"
    foreach ($useError in @($true, $false)) {
        $stdout = $private
        $stderr = $private
        if ($useError) { $stderr += "`r`n" + $native } else { $stdout += "`r`n" + $native }
        $errorResult = $describe.Invoke($null, @([int]1, [string]$stdout, [string]$stderr))
        if ($errorResult.Message -cne "$prefix, installer exit 75, phase publication, request $request") {
            throw 'The closed native diagnostic was lost or included uncontrolled output'
        }
    }
    foreach ($other in @($private, $native.Replace('publication.', 'unrecognized.'), $native.Replace($request, 'invalid'))) {
        if ($describe.Invoke($null, @([int]1, [string]$other, '')).Message -cne $prefix) {
            throw 'Only the manager exit code should be reported'
        }
    }
    $recovery = $type.GetNestedType('Recovery', [Reflection.BindingFlags]'NonPublic')
    $constructor = $recovery.GetConstructor([Reflection.BindingFlags]'Instance,NonPublic', $null, [type[]]@([string]), $null)
    $intent = "branespace.windows_package_reservation.v1`n$request`n" + ('a' * 64) + "`n"
    $accepted = $constructor.Invoke(@($intent))
    if ($recovery.GetField('Id', [Reflection.BindingFlags]'Instance,NonPublic').GetValue($accepted) -cne $request) {throw 'Original request lost'}
    foreach ($invalid in @($intent.Replace($request, '..'), $intent.Replace('.v1', '.v2'),
        $intent.Replace('package_reservation', 'initial_install'), ($intent + 'trailing'),
        $intent.Replace("`n", "`r`n"), $intent.Replace(('a' * 64), ('a' * 63)))) {
        try { $null=$constructor.Invoke(@($invalid)); throw 'An unrelated or invalid request was accepted' }
        catch { if ($_.Exception.GetBaseException() -isnot [IO.IOException]) {throw} }
    }
    $pendingDir = Join-Path $Source 'lib\branespace'
    $null = New-Item -ItemType Directory -Path $pendingDir
    $idle = $type.GetMethod('RequireIdleManager', [Reflection.BindingFlags]'Static,NonPublic')
    $null = $idle.Invoke($null, @($Source))
    [IO.File]::WriteAllText((Join-Path $pendingDir '.chocolateyPending'), 'local fixture')
    try { $null=$idle.Invoke($null, @($Source)); throw 'A pending manager transaction was accepted' }
    catch { if ($_.Exception.GetBaseException() -isnot [IO.IOException]) {throw} }
} finally {
    Pop-Location
}
