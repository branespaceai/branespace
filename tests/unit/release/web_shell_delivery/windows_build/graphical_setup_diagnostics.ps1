# Compile the prepared GUI as a test library, without running installation or elevation.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Source)
$ErrorActionPreference = 'Stop'
$runtime = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
$library = Join-Path $Source 'diagnostics-test.dll'
if (Test-Path -LiteralPath $library) { throw 'Expected a fresh test directory' }
Push-Location -LiteralPath $Source
try {
    & (Join-Path $runtime 'csc.exe') /nologo /target:library /warnaserror+ /out:diagnostics-test.dll /reference:System.Windows.Forms.dll /reference:System.Drawing.dll Program.cs protected.cs staging.cs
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
} finally {
    Pop-Location
}
