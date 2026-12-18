#Requires -Version 5.1
# Disposable hosted-runner test only. No owner signing identity or network signer.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the explicitly enabled disposable Windows CI runner.'
}
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
try {
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'The disposable hosted fixture requires its administrator account.'
    }
} finally { $identity.Dispose() }
$root = (Resolve-Path (Join-Path $PSScriptRoot '../../../../..')).Path
$verify = Join-Path $root 'tools/web_shell/delivery/verify_windows.ps1'
$work = Join-Path $env:RUNNER_TEMP ('brane-authenticode-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work
$inputs = Join-Path $work 'inputs'
$null = New-Item -ItemType Directory -Path $inputs
$manifest = Join-Path $inputs 'payload.json'
$catalog = Join-Path $inputs 'payload.cat'
$archive = Join-Path $inputs 'application.zip'
$installer = Join-Path $inputs 'BranespaceInstaller.exe'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$result = [ordered]@{ qualified=$false; passed=$false; stage='starting'; checks=@(); certificate_removed=$false }
$certificate = $null
# CurrentUser Root insertion stalled in the headless hosted fixture.
# Trust this one non-exportable fixture only in the disposable hosted VM.
$store = New-Object System.Security.Cryptography.X509Certificates.X509Store('Root', 'LocalMachine')
$store.Open('ReadWrite')
function Stage([string]$name) {
    $script:result.stage = $name
    Write-Host ("stage: " + $name)
}
function Record([string]$name) {
    $script:result.checks += $name
    Write-Host $name
}
function Reject([string]$name, [scriptblock]$operation, [string]$reason) {
    try { $null = & $operation } catch {
        if ($_.Exception.ToString() -notmatch $reason) { throw }
        Record $name
        return
    }
    throw "Unexpected acceptance: $name"
}
function Hash([string]$path) {
    return (Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function WriteManifest {
    $script:document = [ordered]@{
        schema='branespace.windows_download.v1'; version='0.1.0rc1'; architecture='x86_64'
        compatibility_sha256=('a' * 64); archive_sha256=(Hash $archive)
        archive_bytes=(Get-Item -LiteralPath $archive).Length
        installer_sha256=(Hash $installer); installer_bytes=(Get-Item -LiteralPath $installer).Length
    }
    [IO.File]::WriteAllText($manifest, (($document | ConvertTo-Json -Compress) + "`n"), $utf8)
}
function SignCatalog {
    if (Test-Path -LiteralPath $catalog) { Remove-Item -LiteralPath $catalog }
    $null = Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
    $null = Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $certificate -HashAlgorithm SHA256
}
try {
    Stage 'compile-inert-fixture'
    $source = Join-Path $work 'Inert.cs'
    [IO.File]::WriteAllText($source, 'public class Inert { public static int Main() { return 91; } }', $utf8)
    $compiler = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
    & $compiler /nologo /target:exe /platform:x64 "/out:$installer" $source
    if ($LASTEXITCODE -ne 0) { throw 'Inert fixture compiler failed.' }
    $unsignedInstaller = [IO.File]::ReadAllBytes($installer)
    Stage 'create-disposable-signing-key'
    $certificate = New-SelfSignedCertificate -Type CodeSigningCert -Subject ('CN=Branespace disposable ' + [Guid]::NewGuid()) `
        -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
    Stage 'sign-inert-installer'
    $null = Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $installer -Certificate $certificate -HashAlgorithm SHA256
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $pin = [BitConverter]::ToString($sha.ComputeHash($certificate.RawData)).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $content = Join-Path $work 'archive-content'
    $null = New-Item -ItemType Directory -Path $content
    [IO.File]::WriteAllText((Join-Path $content 'fixture.txt'), 'Data-only payload; no runtime admission.', $utf8)
    [IO.Compression.ZipFile]::CreateFromDirectory($content, $archive)
    WriteManifest
    $selected = @{
        Directory=$inputs; ExpectedVersion='0.1.0rc1'; ExpectedArchitecture='x86_64'
        ExpectedCompatibilitySha256=('a' * 64); ExpectedArchiveSha256=$document.archive_sha256
        ExpectedArchiveBytes=$document.archive_bytes; AllowedSignerSha256=@($pin)
    }
    $null = Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
    Stage 'verify-unsigned-catalog'
    Reject 'unsigned-catalog-rejected' { & $verify @selected } 'Native Authenticode verification failed'
    Stage 'sign-disposable-catalog'
    SignCatalog
    Stage 'verify-untrusted-signature'
    Reject 'pinned-but-untrusted-signer-rejected' { & $verify @selected } 'Native Authenticode verification failed'
    Stage 'trust-disposable-certificate-on-hosted-machine'
    $store.Add($certificate)
    Stage 'verify-trusted-fixture'
    $observed = & $verify @selected
    if ($observed.verified -ne $true -or $observed.qualified -ne $false -or
        $observed.archive_sha256 -cne $document.archive_sha256 -or
        $observed.manifest_sha256 -cne (Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash.ToLowerInvariant() -or
        $observed.catalog_sha256 -cne (Get-FileHash -LiteralPath $catalog -Algorithm SHA256).Hash.ToLowerInvariant() -or
        $observed.installer_signer_sha256 -cne $pin -or $observed.catalog_signer_sha256 -cne $pin) {
        throw 'Verified observation differs from the selected fixture.'
    }
    Record 'native-catalog-and-installer-signatures-verified-with-complete-hashes'
    $parked=$archive+'.retained'
    [IO.File]::Move($archive,$parked)
    try {
        $only=& $verify @selected -InstallerOnly -RetainInputs
        try {
            if (-not $only.verified -or $only.scope -cne 'installer') {throw 'Installer-only observation lost its scope.'}
            Reject 'removal-verification-retains-installer-custody' {[IO.File]::Delete($installer)} 'being used by another process'
        } finally {$only.custody.Dispose()}
        Reject 'full-payload-verification-still-requires-archive' {& $verify @selected} 'Acquisition input is unavailable'
        $changed=$selected.Clone();$changed.AllowedSignerSha256=@('b'*64)
        Reject 'removal-verification-still-requires-pinned-signer' {& $verify @changed -InstallerOnly} 'signing certificate is not allowed'
    } finally {[IO.File]::Move($parked,$archive)}
    Record 'installer-only-verification-never-claims-payload-verification'
    Stage 'reject-signed-invalid-manifests'
    $canonicalManifest = [IO.File]::ReadAllText($manifest, $utf8)
    $invalidManifests = [ordered]@{
        'signed-lookalike-schema-rejected' = $canonicalManifest.Replace('branespace.windows_download.v1', 'branespaceXwindows_downloadXv1')
        'signed-duplicate-property-rejected' = $canonicalManifest.Replace('"version":"0.1.0rc1",', '"version":"0.1.0rc1","version":"0.1.0rc1",')
        'signed-extra-property-rejected' = $canonicalManifest.Replace('}', ',"extra":true}')
    }
    foreach ($name in $invalidManifests.Keys) {
        [IO.File]::WriteAllText($manifest, $invalidManifests[$name], $utf8)
        SignCatalog
        Reject $name { & $verify @selected } 'payload manifest is invalid'
    }
    [IO.File]::WriteAllText($manifest, $canonicalManifest, $utf8)
    SignCatalog
    $changed = $selected.Clone(); $changed.AllowedSignerSha256 = @('b' * 64)
    Reject 'wrong-publisher-rejected' { & $verify @changed } 'signing certificate is not allowed'
    $changed = $selected.Clone(); $changed.ExpectedCompatibilitySha256 = 'b' * 64
    Reject 'different-release-selection-rejected' { & $verify @changed } 'payload differs'
    $saved = [IO.File]::ReadAllBytes($archive)
    [IO.File]::WriteAllBytes($archive, [byte[]](1,2,3))
    Reject 'changed-archive-rejected' { & $verify @selected } 'payload differs'
    [IO.File]::WriteAllBytes($archive, $saved)
    $savedManifest = [IO.File]::ReadAllBytes($manifest)
    [IO.File]::WriteAllText($manifest, "{}\n", $utf8)
    Reject 'changed-manifest-rejected' { & $verify @selected } 'signed catalog does not authenticate'
    [IO.File]::WriteAllBytes($manifest, $savedManifest)
    $signedInstaller = [IO.File]::ReadAllBytes($installer)
    $changedInstaller = $signedInstaller.Clone()
    $pe = [BitConverter]::ToInt32($changedInstaller, 0x3c)
    $changedInstaller[$pe + 24 + 64] = $changedInstaller[$pe + 24 + 64] -bxor 1
    [IO.File]::WriteAllBytes($installer, $changedInstaller)
    if ((Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $installer).Status -ne 'Valid') {
        throw 'The excluded-checksum fixture must retain its native signature.'
    }
    Reject 'authenticode-excluded-byte-change-rejected-by-complete-hash' { & $verify @selected } 'payload differs'
    [IO.File]::WriteAllBytes($installer, $unsignedInstaller)
    WriteManifest; SignCatalog
    Reject 'signed-manifest-cannot-authorize-unsigned-installer' { & $verify @selected } 'Native Authenticode verification failed'
    [IO.File]::WriteAllBytes($installer, $signedInstaller)
    WriteManifest; SignCatalog
    Set-Content -LiteralPath $archive -Stream extra -Value 'unadmitted stream' -Encoding UTF8 -NoNewline
    Reject 'named-stream-rejected' { & $verify @selected } 'Named streams are not admitted'
    Remove-Item -LiteralPath $archive -Stream extra
    $link = Join-Path $inputs 'manifest-link'
    $null = New-Item -ItemType HardLink -Path $link -Value $manifest
    Reject 'hard-linked-manifest-rejected' { & $verify @selected } 'Unsupported acquisition object'
    Remove-Item -LiteralPath $link
    $junction = Join-Path $work 'junction'
    $null = New-Item -ItemType Junction -Path $junction -Value $inputs
    $changed = $selected.Clone(); $changed.Directory = $junction
    Reject 'reparse-ancestor-rejected' { & $verify @changed } 'Unsupported acquisition object'
    $locked = New-Object Branespace.WindowsDownloadInputsV2($inputs)
    try {
        $null = $locked.Open('application.zip', $selected.ExpectedArchiveBytes)
        Reject 'verification-custody-prevents-write' { [IO.File]::WriteAllBytes($archive, [byte[]](1)) } 'being used by another process'
        Reject 'verification-custody-prevents-delete' { [IO.File]::Delete($archive) } 'being used by another process'
    } finally { $locked.Dispose() }
    $null = & $verify @selected
    Record 'successful-verification-after-rejected-inputs-and-released-custody'
    $retained=& $verify @selected -RetainInputs
    try {
        Reject 'retained-installer-cannot-be-replaced-before-dispatch' { [IO.File]::Delete($installer) } 'being used by another process'
        Reject 'retained-parent-cannot-be-renamed-before-dispatch' { [IO.Directory]::Move($inputs,$inputs+'-moved') } 'being used by another process|Access to the path'
    } finally {$retained.custody.Dispose()}
    Record 'explicit-retained-verification-custody-released'
    Stage 'native-installer-payload-custody'
    & (Join-Path $PSScriptRoot '../windows_package/payload_probe.ps1') -Directory $inputs -Selection $selected -Certificate $certificate
    Stage 'native-verified-payload-extraction'
    & (Join-Path $PSScriptRoot '../windows_package/extract_probe.ps1') -Directory $inputs -Selection $selected -Certificate $certificate
    $result.passed = $true
} catch {
    $result.failure_stage = $result.stage
    $result.error = $_.Exception.ToString()
    throw
} finally {
    if ($null -ne $certificate) {
        Stage 'remove-disposable-certificate'
        $store.Remove($certificate)
        Remove-Item -LiteralPath ('Cert:\CurrentUser\My\' + $certificate.Thumbprint) -DeleteKey -Force -Confirm:$false
        $result.certificate_removed = $true
    }
    $store.Close()
    $report = $result | ConvertTo-Json -Depth 5
    $report | Set-Content -LiteralPath (Join-Path $env:RUNNER_TEMP 'windows-download-result.json')
    Write-Host $report
}
