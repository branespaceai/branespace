# Compile the prepared GUI as a test library, without running installation or elevation.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Source, [switch]$ServerDesktop)
$ErrorActionPreference = 'Stop'
$runtime = [Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
$library = Join-Path $Source 'diagnostics-test.dll'
if (Test-Path -LiteralPath $library) { throw 'Expected a fresh test directory' }
Push-Location -LiteralPath $Source
try {
    & (Join-Path $runtime 'csc.exe') /nologo /target:library /warnaserror+ /out:diagnostics-test.dll /resource:owners.txt,owners /reference:System.Windows.Forms.dll /reference:System.Drawing.dll Program.cs Recovery.cs protected.cs staging.cs
    if ($LASTEXITCODE -ne 0) { throw 'Test compilation failed' }
    $type = [Reflection.Assembly]::LoadFile($library).GetType('Branespace.Setup')
    $completion = $type.GetMethod('CompletionMessage', [Reflection.BindingFlags]'Static,NonPublic')
    $attention = $completion.Invoke($null, @(8, $false))
    if ($attention -notlike '*MSVCP140.dll*' -or $attention -like '*is ready*' -or
        $attention -notlike '*Open Setup again to update to build 9*' -or
        $completion.Invoke($null, @(9, $false)) -like '*Open Setup again*' -or
        $completion.Invoke($null, @(8, $true)) -notlike '*is ready*') {
        throw 'File repair alone does not establish runtime readiness'
    }
    $flags = [Reflection.BindingFlags]'Static,NonPublic'
    $minimum = $type.GetField('MinimumWindows', $flags).GetValue($null)
    $maximum = $type.GetField('MaximumWindows', $flags).GetValue($null)
    $builds = $type.GetField('ServerDesktopBuilds', $flags).GetValue($null)
    $dual = [bool]$ServerDesktop
    $policy = $type.Assembly.GetType('Branespace.WindowsHostV1')
    $supports = $policy.GetMethod('SupportsWindows', $flags)
    foreach ($case in @(
        @('10.0.19045.6466',1,'String','Client',$false), @('10.0.22630.0',1,'String','Client',$false),
        @('10.0.22631.0',1,'String','Client',$true), @('10.0.26100.0',1,'String','Client',$true),
        @('11.0.0.0',1,'String','Client',$false), @('10.0.20348.0',1,'String','Server',$false),
        @('10.0.20348.0',3,'String','Server',$dual), @('10.0.26100.0',3,'String','Server',$dual),
        @('10.0.26100.0',2,'String','Server',$false), @('10.0.26100.0',0,'String','Server',$false),
        @('10.0.22631.0',3,'String','Server',$false), @('10.0.26101.0',3,'String','Server',$false),
        @('10.1.26100.0',3,'String','Server',$false), @('11.0.20348.0',3,'String','Server',$false),
        @('10.0.20348.0',3,'String','Server Core',$false), @('10.0.26100.0',3,'String','Nano Server',$false),
        @('10.0.20348.0',3,'String','server',$false), @('10.0.26100.0',3,'Unknown','',$false),
        @('10.0.26100.0',3,'ExpandString','Server',$false)
    )) {
        $decision = $supports.Invoke($null, @([version]$case[0], [byte]$case[1],
            [Microsoft.Win32.RegistryValueKind]$case[2], $case[3], $minimum, $maximum, $builds))
        if ($decision -ne $case[4]) {
            throw "Unexpected Windows compatibility decision for $case"
        }
    }
    $nativeX64 = $type.Assembly.GetType('Branespace.BootstrapStagingV4').GetMethod('SupportedHost').Invoke($null, @('x86_64'))
    $architecture = (Get-CimInstance Win32_Processor -Property Architecture).Architecture
    if ([Environment]::Is64BitProcess -and $architecture -contains 9 -and !$nativeX64) {
        throw 'Setup rejected a native x64 host'
    }
    $os = Get-CimInstance Win32_OperatingSystem -Property BuildNumber,ProductType,Version
    $desktop = $false
    if ($os.ProductType -eq 3) {
        $key = Get-Item -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
        try {
            $desktop = $key.GetValueKind('InstallationType') -eq 'String' -and
                $key.GetValue('InstallationType') -ceq 'Server'
        } finally { $key.Dispose() }
    }
    $expected = $os.Version.StartsWith('10.0.') -and (
        ($os.ProductType -eq 1 -and [int]$os.BuildNumber -ge 22631) -or
        ($dual -and $desktop -and [int]$os.BuildNumber -in 20348,26100))
    try {
        $null = $type.GetMethod('CheckWindows', $flags).Invoke($null, @())
        if (-not $expected) { throw 'Setup accepted an unsupported Windows host' }
    } catch {
        $message = $_.Exception.GetBaseException().Message
        if ($expected -or $message -notlike 'This release requires Windows 11*' -or
            $message.Contains('Windows Server') -ne $dual) { throw }
    }
    Write-Output "Setup host check serverPolicy=$dual nativeX64=$nativeX64 build=$($os.BuildNumber) product=$($os.ProductType) desktop=$desktop supported=$expected"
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
    $direct = $type.GetMethod('DirectFailure', [Reflection.BindingFlags]'Static,NonPublic')
    $notice = "Setup could not confirm completion. Keep all files. Do not retry or uninstall.`r`nInstaller exit"
    $line = "Branespace installation did not complete: request=$request phase=publication."
    foreach ($phase in @('initial-installation', 'inventory', 'launcher-check', 'cpp-runtime', 'candidate', 'staging-and-owner-inspection',
        'owner-inspection', 'preparation', 'stop-and-backup', 'publication', 'storage-admission',
        'private-selection', 'file-completion', 'public-registration', 'restart-and-completion')) {
        $stderr = "$private`r`n" + $line.Replace('publication', $phase) + " $private`r`n"
        $failure = $direct.Invoke($null, @([int]75, $request, $stderr, $true))
        if ($failure.GetType() -ne $errorResult.GetType() -or
            $failure.Message -cne "$notice 75, phase $phase, request $request") {
            throw 'Direct Setup must offer only the correlated installer diagnostic for copying'
        }
    }
    $busy = 'Close the Branespace Launcher and open Setup again. No update was reserved.'
    $blocked = $line.Replace('publication.', "launcher-busy. $busy") + "`r`n"
    $conflict = $errorResult.GetType().GetField('DirectLauncherBusy', [Reflection.BindingFlags]'Instance,NonPublic')
    foreach ($phase in @('launcher-busy', 'launcher-check')) {
        $report = $native.Replace('publication', $phase) + " $busy"
        $managedError = $describe.Invoke($null, @(1, $report, ''))
        if ($conflict.GetValue($managedError) -or $managedError.Message -cne "$prefix, installer exit 75, phase $phase, request $request" -or
            $describe.Invoke($null, @(1, '', $report.Replace('exit 75', 'exit 65'))).Message -cne $prefix) {
            throw 'Managed failures should include correlated launcher phases without Direct retry guidance'
        }
    }
    $refusal = $direct.Invoke($null, @(75, $request, $blocked, $true))
    if (!$conflict.GetValue($refusal) -or $refusal.Message -cne "$busy`r`nInstaller exit 75, phase launcher-busy, request $request") {
        throw 'A known pre-reservation launcher conflict needs its own recovery guidance'
    }
    $repair = $direct.Invoke($null, @(75, $request, $blocked, $false))
    if ($conflict.GetValue($repair) -or $repair.Message -cne "$notice 75, request $request") {
        throw 'A repair or initial install cannot offer to restart Setup'
    }
    foreach ($other in @($private, $native, $line.Replace('publication.', 'unrecognized.'),
        $blocked.Replace($request, 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'), "$blocked$private",
        $blocked.Replace($busy, 'uncertain'), "$blocked`r`n", $blocked.TrimEnd(),
        $line.Replace($request, 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'), "$line`n$line")) {
        $uncertain = $direct.Invoke($null, @([int]75, $request, $other, $true))
        if ($conflict.GetValue($uncertain) -or $uncertain.Message -cne "$notice 75, request $request") {
            throw 'Unconfirmed Direct diagnostics must omit the phase'
        }
    }
    foreach ($code in @(0, 64, 65)) {
        if ($direct.Invoke($null, @($code, $request, $blocked, $true)).Message -cne "$notice $code, request $request" -or
            $direct.Invoke($null, @($code, $request, $line, $true)).Message -cne "$notice $code, request $request") {
            throw 'Only the native phase failure exit can report a phase'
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
    # A direct worker requires an older direct installation, even during the two renames.
    $choose = $type.GetMethod('DirectTarget', [Reflection.BindingFlags]'Static,NonPublic')
    $owners = Get-Content -LiteralPath (Join-Path $Source 'owners.txt')
    $old = [string[]]($owners -like '* direct 0.1.0.8').Split(' ')
    $managed = [string[]]($owners -like '* chocolatey 0.1.0.8').Split(' ')
    $worker = ($owners -like '* direct 0.1.0.9').Split(' ')[0]
    $target = $choose.Invoke($null, @($worker, $old, $accepted))
    foreach ($argsToCheck in @(
        @($worker, $managed, $accepted), @($worker, $null, $accepted),
        @($managed[0], $old, $accepted), @(('0' * 64), $old, $accepted)
    )) {
        try { $null = $choose.Invoke($null, $argsToCheck); throw 'Unverified repair was allowed' }
        catch { if ($_.Exception.GetBaseException() -isnot [IO.IOException]) {throw} }
    }
    $prior = Join-Path $Source "Branespace.branespace-previous.$request"
    $null = New-Item -ItemType Directory -Path $prior
    Copy-Item -LiteralPath (Join-Path $Source 'prior.label') -Destination (Join-Path $prior 'distribution.json')
    if (!$target -or $choose.Invoke($null, @($worker, $null, $accepted)) -ne $target) {
        throw 'Lost direct repair target between native renames'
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
