#Requires -Version 7.0
# Inspect the current user's vendor-loaded code-signing leaf without reading a file to sign.
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$pin = 'c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af'
if ($env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or
    $env:GITHUB_REPOSITORY -cne 'branespaceai/branespace' -or $env:GITHUB_REPOSITORY_ID -cne '1416971183' -or
    $env:GITHUB_REF -cne 'refs/tags/internal-windows-signer-info-20261130-8227eab72a90' -or $env:GITHUB_REF_TYPE -cne 'tag' -or
    $env:GITHUB_EVENT_NAME -cne 'workflow_dispatch' -or $env:GITHUB_RUN_ATTEMPT -ne '1' -or
    $env:GITHUB_ACTOR_ID -cne '288442531' -or $env:GITHUB_TRIGGERING_ACTOR -cne 'ivansivak86' -or
    $env:OS -cne 'Windows_NT' -or $env:WINDOWS_SIGNER_SHA256 -cne $pin) {
    throw 'This operation requires the reviewed private signing-access ref and exact certificate pin.'
}
$work = Join-Path $env:RUNNER_TEMP 'branespace-windows-identity-inspection'
$vendorConfig = Join-Path $env:APPDATA 'eSignerCKA'
if ((Test-Path -LiteralPath $work) -or (Test-Path -LiteralPath $vendorConfig)) {
    throw 'The hosted test workspace must be fresh.'
}
$names = @('ESIGNER_USERNAME','ESIGNER_PASSWORD','ESIGNER_TOTP_SECRET')
foreach ($name in $names) {
    if (-not [Environment]::GetEnvironmentVariable($name)) { throw 'Inspection inputs are unavailable.' }
}
[void](New-Item -ItemType Directory -Path $work)
$stage = 'verify-vendor-installer'
$installed = $false
$passed = $false
$unloaded = $false
function Fingerprint($certificate) {
    return [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($certificate.RawData)).ToLowerInvariant()
}
function Run-PrivateTool([string]$program, [string[]]$values) {
    $start = [Diagnostics.ProcessStartInfo]::new($program)
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    foreach ($name in $names) { [void]$start.Environment.Remove($name) }
    foreach ($value in $values) { $start.ArgumentList.Add($value) }
    $process = [Diagnostics.Process]::Start($start)
    try {
        $output = $process.StandardOutput.ReadToEndAsync()
        $errors = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(90000)) {
            $process.Kill($true)
            [void]$process.WaitForExit(5000)
            throw 'Certificate access inspection timed out.'
        }
        $response = $output.GetAwaiter().GetResult() + $errors.GetAwaiter().GetResult()
        if ($process.ExitCode -ne 0 -or $response -match '(?i)invalid_grant|invalid.credentials|unauthorized|authentication.failed|login.failed') {
            throw 'The vendor did not confirm certificate access.'
        }
    } finally { $process.Dispose() }
}
try {
    $setup = Join-Path $work 'eSignerCKA.exe'
    Invoke-WebRequest -Uri 'https://github.com/SSLcom/eSignerCKA/releases/download/v1.1.2/SSL.COM.eSigner.CKA_1.1.2_build_202600624.exe' -OutFile $setup -TimeoutSec 60
    if ((Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant() -cne '3f088403139505ddfb0ed3b56b72893f92c865f98b382753a1e1c695a5cece35' -or (Get-Item -LiteralPath $setup).Length -ne 16103264) {
        throw 'The pinned vendor installer differs.'
    }
    $signature = Get-AuthenticodeSignature -LiteralPath $setup
    if ($signature.Status -ne 'Valid' -or (Fingerprint $signature.SignerCertificate) -cne '21c6cc85328fd4447077ada27e81a9ff6e6c1aacb19f4bfda2bbda4a481d4eaf') {
        throw 'The vendor Authenticode identity differs.'
    }
    # An unrelated cached certificate cannot satisfy the later load observation.
    if (@(Get-ChildItem Cert:\CurrentUser\My | Where-Object { (Fingerprint $_) -ceq $pin }).Count -ne 0) {
        throw 'The runner already contains the selected certificate.'
    }
    $stage = 'install-vendor-adapter'
    $directory = Join-Path $work 'cka'
    Run-PrivateTool $setup @('/CURRENTUSER','/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',('/DIR='+$directory))
    $installed = $true
    $cka = Join-Path $directory 'eSignerCKATool.exe'
    if (-not (Test-Path -LiteralPath $cka -PathType Leaf)) { throw 'The adapter is unavailable.' }
    $stage = 'configure-access'
    Run-PrivateTool $cka @('config','-mode','product','-user',$env:ESIGNER_USERNAME,'-pass',$env:ESIGNER_PASSWORD,'-totp',$env:ESIGNER_TOTP_SECRET,'-key',(Join-Path $directory 'master.key'),'-r')
    $stage = 'unload-cached-certificate'
    Run-PrivateTool $cka @('unload')
    $stage = 'load-and-match-certificate'
    Run-PrivateTool $cka @('load')
    $certificates = @(Get-ChildItem Cert:\CurrentUser\My | Where-Object { (Fingerprint $_) -ceq $pin })
    if ($certificates.Count -ne 1 -or -not $certificates[0].HasPrivateKey) {
        throw 'The exact published signing leaf is unavailable in the adapter.'
    }
    $now = [DateTime]::UtcNow
    if ($now -lt $certificates[0].NotBefore.ToUniversalTime() -or $now -ge $certificates[0].NotAfter.ToUniversalTime()) {
        throw 'The exact signing leaf is outside its validity interval.'
    }
    $stage = 'complete'
    $passed = $true
} catch {
    $passed = $false
} finally {
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $null) }
    if ($installed) {
        try { Run-PrivateTool $cka @('unload'); $unloaded = $true } catch { $passed = $false }
    }
    foreach ($path in @($work,$vendorConfig)) {
        try { if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force } } catch { $passed = $false }
    }
}
[ordered]@{access_only=$true;passed=$passed;stage=$stage;leaf_sha256=$pin;certificate_unloaded=$unloaded;signature_requests=0;scan_requests=0} | ConvertTo-Json -Compress
if (-not $passed) { throw 'Certificate inspection did not complete. Only the closed status is retained.' }
