#Requires -Version 7.0
<# Manual hosted eSigner work: access inspection, two inert inputs, or the
three fixed native application entries, one exact payload catalog, or one inert
NuGet package or generated Chocolatey recipe. Never publication or qualification. Raw vendor output, credentials and generated keys are not evidence. #>
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory,[switch]$InspectAccessOnly,
    [string]$ApplicationInputs='',[string]$PayloadManifest='',[string]$PayloadManifestSha256='',
    [switch]$NugetPackageProbe,[string]$NugetRecipe='',[string]$NugetRecipeSha256='',[int]$RecipeRevision=0)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or
    $env:GITHUB_REPOSITORY -cne 'branespaceai/branespace' -or
    $env:GITHUB_REF -cne 'refs/tags/internal-windows-sign-native-b83a666ff3cf-20261130' -or $env:GITHUB_REF_TYPE -cne 'tag' -or
    $env:GITHUB_REPOSITORY_ID -cne '1416971183' -or $env:GITHUB_ACTOR_ID -cne '288442531' -or
    $env:GITHUB_TRIGGERING_ACTOR -cne 'ivansivak86' -or $env:GITHUB_RUN_ATTEMPT -cne '1' -or
    $env:GITHUB_RUN_ID -cnotmatch '^[1-9][0-9]{0,18}$' -or $env:BRANESPACE_APPROVED_RUN -cne $env:GITHUB_RUN_ID -or
    $env:GITHUB_EVENT_NAME -cne 'workflow_dispatch' -or $env:OS -cne 'Windows_NT') {
    throw 'Use the restricted manual signing rehearsal on a disposable hosted Windows runner.'
}
# This immutable private revision admits only the three independently compiled native files.
if ($InspectAccessOnly -or $NugetPackageProbe -or $PayloadManifest -or $PayloadManifestSha256 -or
    $NugetRecipe -or $NugetRecipeSha256 -or $RecipeRevision -ne 0 -or
    $ApplicationInputs -cne (Join-Path $env:RUNNER_TEMP 'branespace-native-inputs') -or
    $OutputDirectory -cne (Join-Path $env:RUNNER_TEMP 'branespace-application-signing')) {
    throw 'Only the reviewed three-image signing operation is eligible.'
}
$selection=Get-Content -LiteralPath (Join-Path $env:GITHUB_WORKSPACE 'selection.json') -Raw | ConvertFrom-Json -AsHashtable
if ($selection.signature_limit -ne 3 -or $selection.entries.Count -ne 3 -or $selection.tag -cne 'internal-windows-sign-native-b83a666ff3cf-20261130') {
    throw 'The immutable source is missing its exact signing selection.'
}
. (Join-Path $PSScriptRoot 'application_inputs.ps1')
. (Join-Path $PSScriptRoot 'payload_catalog.ps1')
. (Join-Path $PSScriptRoot 'nuget_package.ps1')
if($NugetPackageProbe -and ($ApplicationInputs -or $PayloadManifest -or $InspectAccessOnly -or $NugetRecipe)) {
    throw 'Select only the explicit inert NuGet signing operation.'
}
if(($PayloadManifest -and ($ApplicationInputs -or $InspectAccessOnly)) -or
    ([bool]$PayloadManifest -ne [bool]$PayloadManifestSha256)) {
    throw 'Select exactly one explicit signing operation.'
}
if(([bool]$NugetRecipe -ne [bool]$NugetRecipeSha256) -or
    ($NugetRecipe -and (-not $PayloadManifest -or $ApplicationInputs -or $InspectAccessOnly)) -or
    (-not $NugetRecipe -and $RecipeRevision -ne 0)) {
    throw 'Select one exact generated Chocolatey recipe and its payload.'
}
$manifest=if($PayloadManifest){CapturePayloadManifest $PayloadManifest $PayloadManifestSha256}else{$null}
if(($ApplicationInputs -or $PayloadManifest -or $NugetPackageProbe) -and ($InspectAccessOnly -or $env:GITHUB_SHA -cnotmatch '^[0-9a-f]{40}$')) {
    throw 'Application signing requires an exact source revision and an explicit signing operation.'
}
$recipe=if($NugetRecipe){CaptureNugetRecipe $NugetRecipe $NugetRecipeSha256 $manifest $RecipeRevision}else{$null}
$captured=if($ApplicationInputs){CaptureApplicationInputs $ApplicationInputs}else{$null}
foreach ($fixedName in @('Branespace.exe','BranespaceService.exe','BranespaceInstaller.exe')) {
    $expected=$selection.entries[$fixedName]
    if (-not $expected -or $captured[$fixedName].sha256 -cne $expected.sha256 -or
        $captured[$fixedName].bytes.Length -ne $expected.bytes) {
        throw 'An unsigned native image differs from the reviewed bytes.'
    }
}
$pin=$env:WINDOWS_SIGNER_SHA256
if ($pin -cne 'c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af') {throw 'The owner-pinned signing certificate differs.'}
$work=[IO.Path]::GetFullPath($OutputDirectory)
if ($work -cne $OutputDirectory -or (Test-Path -LiteralPath $work)) {throw 'Select a fresh absolute signing workspace.'}
foreach ($name in @('ESIGNER_USERNAME','ESIGNER_PASSWORD','ESIGNER_TOTP_SECRET','ESIGNER_CREDENTIAL_ID')) {
    if (-not [Environment]::GetEnvironmentVariable($name)) {throw 'The signing environment is incomplete.'}
}
$null=New-Item -ItemType Directory -Path $work
$report=[ordered]@{qualified=$false;access_inspection_only=[bool]$InspectAccessOnly;passed=$false;stage='starting';signer_sha256=$pin;checks=@();vendor_exit_codes=@();certificate_unloaded=$false;release_published=$false}
$cka=Join-Path $work 'cka\eSignerCKATool.exe'
$stage='starting';$installed=$false;$failure=$false
$report.application_entries=[bool]$ApplicationInputs
$report.application_catalog=([bool]$PayloadManifest -and -not $NugetRecipe)
$report.nuget_package=([bool]$NugetPackageProbe -or [bool]$NugetRecipe)
$report.chocolatey_recipe=[bool]$NugetRecipe
$report.source_revision=$env:GITHUB_SHA
$report.signature_requests=0
$report.scan_requests=0
$report.signing_outcome='not_attempted'
function CertificateHash($certificate) {
    return [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($certificate.RawData)).ToLowerInvariant()
}
function OAuthErrorCodes([string]$diagnostic) {
    # Return only fixed protocol tokens, never a matched vendor substring.
    foreach($code in @('invalid_grant','invalid_client','unauthorized_client','invalid_scope',
        'access_denied','invalid_request','unsupported_grant_type','server_error','temporarily_unavailable')) {
        if($diagnostic -match ('(?i)(?<![a-z0-9_])'+[regex]::Escape($code)+'(?![a-z0-9_])')){$code}
    }
}
function SignToolErrors([string]$diagnostic) {
    return @{
        hresult_codes=@([regex]::Matches($diagnostic,'(?im)^Error information: "Error: (?:SignerSign|SignerSignEx|SignerSignEx2)\(\) failed\."\s*\(-?[0-9]{1,11}/0x([0-9a-f]{8})\)')|ForEach-Object {$_.Groups[1].Value.ToLowerInvariant()}|Select-Object -Unique)
        timestamp_failure=($diagnostic -match '(?i)timestamp (server|service).*(could not|failed|unavailable|invalid)')
    }
}
function ScanPermitted([string]$diagnostic) {
    return ($diagnostic -cmatch '(?m)^code object is not a malware\. You can proceed signing this code object\r?$')
}
function RunQuiet([string]$file,[string[]]$arguments,[int]$seconds=90,[string]$directory='') {
    $start=[Diagnostics.ProcessStartInfo]::new($file)
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    if($directory){$start.WorkingDirectory=$directory;$start.Environment['CODE_SIGN_TOOL_PATH']=$directory}
    foreach($name in @('ESIGNER_USERNAME','ESIGNER_PASSWORD','ESIGNER_TOTP_SECRET','ESIGNER_CREDENTIAL_ID')){$null=$start.Environment.Remove($name)}
    foreach($argument in $arguments){$start.ArgumentList.Add($argument)}
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if(-not $process.WaitForExit($seconds*1000)) {
            $process.Kill($true);$process.WaitForExit(5000)|Out-Null
            throw 'The signing tool exceeded its wait budget; its outcome is unconfirmed and is not retried.'
        }
        $diagnostic=$output.GetAwaiter().GetResult()+$errors.GetAwaiter().GetResult()
        # Closed booleans/status codes only; never emit vendor text or account data.
        $authenticationFailed=($diagnostic -match '(?i)(invalid_grant|invalid.credentials|unauthorized|authentication.failed|login.failed)')
        $script:report.vendor_exit_codes+=@{stage=$script:stage;exit_code=$process.ExitCode
            reported_error=($diagnostic -match '(?i)\b(error|failed|exception|invalid|denied)\b')
            reported_authentication_failure=$authenticationFailed
            oauth_error_codes=@(OAuthErrorCodes $diagnostic)
            native_signing_errors=(SignToolErrors $diagnostic)
            scan_permitted=(ScanPermitted $diagnostic)
            certificate_filters=@([regex]::Matches($diagnostic,'(?im)^After (EKU|expiry|Hash|Private Key) filter, ([0-9]{1,5}) certs? were left\.')|ForEach-Object {@{filter=$_.Groups[1].Value.ToLowerInvariant();remaining=[int]$_.Groups[2].Value}})
            reported_no_certificates=($diagnostic -match '(?i)no (available )?(credentials|certificates)')
            http_errors=@([regex]::Matches($diagnostic,'(?i)(?:http|status(?: code)?)\D{0,10}([45]\d\d)')|ForEach-Object {$_.Groups[1].Value}|Select-Object -Unique)}
        $diagnostic=$null
        if($authenticationFailed){throw 'The signing adapter reported an authentication failure.'}
        if($process.ExitCode -ne 0){throw 'The signing tool did not confirm this step.'}
    } finally {$process.Dispose()}
}
function PrepareScanner {
    $scanner=Join-Path $work 'scanner'
    $archive=Join-Path $work 'scanner.zip'
    Invoke-WebRequest -Uri 'https://github.com/SSLcom/CodeSignTool/releases/download/v1.3.2/CodeSignTool-v1.3.2.zip' -OutFile $archive -TimeoutSec 60
    if((Get-Item -LiteralPath $archive).Length -ne 31515855 -or
        (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -cne 'f14b1e1ef14bfa1fd00279c363aab0debbf5dcfba0e4bcdce5d22bb771de0e3a') {throw 'The pinned scanner archive differs.'}
    $zip=[IO.Compression.ZipFile]::OpenRead($archive)
    try {
        foreach($name in @('jar/code_sign_tool-1.3.2.jar','conf/code_sign_tool.properties')) {
            $entry=$zip.GetEntry($name)
            if($null -eq $entry){throw 'The scanner input is missing.'}
            $target=Join-Path $scanner $name
            $null=[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,$target,$false)
        }
    } finally {$zip.Dispose()}
    $properties=[IO.File]::ReadAllLines((Join-Path $scanner 'conf/code_sign_tool.properties'))
    if($properties -cnotcontains 'OAUTH2_ENDPOINT=https://login.ssl.com/oauth2/token' -or
        $properties -cnotcontains 'CSC_API_ENDPOINT=https://cs.ssl.com'){throw 'Scanner production endpoints differ.'}
    [IO.File]::WriteAllText((Join-Path $scanner 'log4j2.xml'),'<Configuration status="OFF"><Appenders/><Loggers><Root level="OFF"/></Loggers></Configuration>')
    $java=Join-Path $env:JAVA_HOME_17_X64 'bin/java.exe'
    if(-not (Test-Path -LiteralPath $java -PathType Leaf)){throw 'The hosted Java 17 runtime is unavailable.'}
    return @{directory=$scanner;java=$java}
}
function ScanCode($scanner,[string]$file) {
    $before=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    $script:report.scan_requests++
    RunQuiet $scanner.java @(
        ('-Dlog4j2.configurationFile='+[Uri]::new((Join-Path $scanner.directory 'log4j2.xml')).AbsoluteUri),
        '-jar',(Join-Path $scanner.directory 'jar/code_sign_tool-1.3.2.jar'),'scan_code',
        ('-username='+$env:ESIGNER_USERNAME),('-password='+$env:ESIGNER_PASSWORD),
        ('-credential_id='+$env:ESIGNER_CREDENTIAL_ID),('-input_file_path='+$file)
    ) 90 $scanner.directory
    $result=$script:report.vendor_exit_codes[-1]
    if(-not $result.scan_permitted -or $result.reported_error -or
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -cne $before) {
        throw 'The vendor scan did not confirm unchanged input as eligible for signing.'
    }
}
function SignScannedFile($scanner,[string]$file,[string]$output) {
    # The native verifier remains with the format's caller. Preserve the input
    # and return the separate signed candidate without publishing or retrying.
    $before=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    if(Test-Path -LiteralPath $output){throw 'The signing output must be fresh.'}
    $null=New-Item -ItemType Directory -Path $output
    $script:report.scan_requests++
    $script:report.signature_requests++
    $script:report.signing_outcome='unconfirmed'
    RunQuiet $scanner.java @(
        ('-Dlog4j2.configurationFile='+[Uri]::new((Join-Path $scanner.directory 'log4j2.xml')).AbsoluteUri),
        '-jar',(Join-Path $scanner.directory 'jar/code_sign_tool-1.3.2.jar'),'sign',
        ('-username='+$env:ESIGNER_USERNAME),('-password='+$env:ESIGNER_PASSWORD),
        ('-credential_id='+$env:ESIGNER_CREDENTIAL_ID),('-totp_secret='+$env:ESIGNER_TOTP_SECRET),
        ('-input_file_path='+$file),('-output_dir_path='+$output),'-malware_block'
    ) 90 $scanner.directory
    if($script:report.vendor_exit_codes[-1].reported_error -or
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -cne $before) {
        throw 'Signing did not preserve the original input or reported an error.'
    }
    return (Join-Path $output ([IO.Path]::GetFileName($file)))
}
function SignCatalog($scanner,[string]$file) {
    $signed=SignScannedFile $scanner $file (Join-Path $work 'catalog-output')
    VerifySigned $signed
    [IO.File]::Copy($signed,$file,$true)
}
function VerifySigned([string]$file) {
    $signature=Get-AuthenticodeSignature -LiteralPath $file
    if($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or
        (CertificateHash $signature.SignerCertificate) -cne $pin -or -not $signature.TimeStamperCertificate) {
        throw 'Native signature, exact signer or timestamp verification failed.'
    }
}
try {
    if($NugetRecipe) {
        $stage='prepare-native-nuget-verifier'
        $verifier=PrepareNugetVerifier $work
        $stage='prepare-vendor-scanner'
        $scanner=PrepareScanner
        SignChocolateyRecipe $recipe $scanner $verifier
        $report.passed=$true;$stage='complete'
    } elseif($NugetPackageProbe) {
        $stage='prepare-native-nuget-verifier'
        $verifier=PrepareNugetVerifier $work
        $stage='construct-inert-nuget-package'
        $nugetInput=NewNugetProbe $verifier
        $stage='prepare-vendor-scanner'
        $scanner=PrepareScanner
        $null=SignNugetPackage $scanner $verifier $nugetInput
        $report.passed=$true;$stage='complete'
    } elseif($PayloadManifest) {
        $stage='prepare-vendor-scanner'
        $scanner=PrepareScanner
        SignPayloadCatalog $manifest $scanner
        $report.passed=$true;$stage='complete'
    } else {
    $stage='verify-vendor-installer'
    $setup=Join-Path $work 'eSignerCKA.exe'
    Invoke-WebRequest -Uri 'https://github.com/SSLcom/eSignerCKA/releases/download/v1.1.2/SSL.COM.eSigner.CKA_1.1.2_build_202600624.exe' -OutFile $setup -TimeoutSec 60
    if ((Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant() -cne '3f088403139505ddfb0ed3b56b72893f92c865f98b382753a1e1c695a5cece35' -or (Get-Item -LiteralPath $setup).Length -ne 16103264) {throw 'The pinned vendor installer differs.'}
    $vendor=Get-AuthenticodeSignature -LiteralPath $setup
    if($vendor.Status -ne 'Valid' -or (CertificateHash $vendor.SignerCertificate) -cne '21c6cc85328fd4447077ada27e81a9ff6e6c1aacb19f4bfda2bbda4a481d4eaf') {throw 'Vendor Authenticode verification failed.'}
    $report.checks+='pinned-vendor-installer-authenticated'
    $stage='install-vendor-adapter'
    RunQuiet $setup @('/CURRENTUSER','/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',('/DIR='+ (Join-Path $work 'cka')))
    $installed=$true
    if(-not (Test-Path -LiteralPath $cka -PathType Leaf)){throw 'The vendor adapter is unavailable.'}
    $stage='configure-signing-access'
    RunQuiet $cka @('config','-mode','product','-user',$env:ESIGNER_USERNAME,'-pass',$env:ESIGNER_PASSWORD,'-totp',$env:ESIGNER_TOTP_SECRET,'-key',(Join-Path $work 'cka\master.key'),'-r')
    $stage='unload-cached-certificate'
    RunQuiet $cka @('unload')
    $stage='load-signing-certificate'
    RunQuiet $cka @('load')
    $allCertificates=@(Get-ChildItem Cert:\CurrentUser\My)
    $certificates=@($allCertificates | Where-Object {(CertificateHash $_) -ceq $pin})
    $report.certificate_observation=@{personal_store_count=$allCertificates.Count
        personal_store_fingerprints=@($allCertificates|ForEach-Object {CertificateHash $_})
        expected_certificate_count=$certificates.Count
        expected_certificate_has_private_key=@($certificates|ForEach-Object {[bool]$_.HasPrivateKey})}
    if($certificates.Count -ne 1 -or -not $certificates[0].HasPrivateKey){throw 'The exact issued certificate and signing provider were not loaded.'}
    $certificate=$certificates[0]
    $report.checks+='exact-issued-certificate-loaded'
    if($InspectAccessOnly){$report.passed=$true;$stage='access-inspection-complete'} elseif($ApplicationInputs) {
        $stage='prepare-vendor-scanner'
        $scanner=PrepareScanner
        $tools=@(Get-ChildItem -Path "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x86\signtool.exe" -File|Sort-Object FullName -Descending)
        if($tools.Count -eq 0){throw 'The native signing tool is unavailable.'}
        $report.signtool_architecture='x86'
        SignApplicationEntries $captured $scanner $tools[0].FullName $certificate
        $report.passed=$true;$stage='complete'
    } else {
    $stage='build-inert-inputs'
    $inputs=Join-Path $work 'inputs';$content=Join-Path $work 'content'
    $null=New-Item -ItemType Directory -Path $inputs,$content
    $source=Join-Path $work 'Inert.cs'
    [IO.File]::WriteAllText($source,'[assembly:System.Reflection.AssemblyTitle("Branespace signing connectivity test")] public class Inert { public static int Main() { return 91; } }')
    $installer=Join-Path $inputs 'BranespaceInstaller.exe'
    RunQuiet (Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe') @('/nologo','/target:exe','/platform:x64',('/out:'+$installer),$source)
    [IO.File]::WriteAllText((Join-Path $content 'fixture.txt'),'Data-only signing connectivity test. No installation, instance or release.')
    $archive=Join-Path $inputs 'application.zip'
    [IO.Compression.ZipFile]::CreateFromDirectory($content,$archive)
    $tools=@(Get-ChildItem -Path "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x86\signtool.exe" -File|Sort-Object FullName -Descending)
    if($tools.Count -eq 0){throw 'The native signing tool is unavailable.'}
    # SSL.com documents x86 SignTool for CKA's native provider compatibility.
    $signtool=$tools[0].FullName
    $report.signtool_architecture='x86'
    $stage='prepare-vendor-scanner'
    $scanner=PrepareScanner
    $stage='scan-inert-executable'
    ScanCode $scanner $installer
    $report.checks+='inert-executable-scan-confirmed'
    $stage='sign-inert-executable'
    $report.signature_requests++
    $report.signing_outcome='unconfirmed'
    RunQuiet $signtool @('sign','/debug','/fd','SHA256','/tr','http://ts.ssl.com','/td','SHA256','/sha1',$certificate.Thumbprint,$installer)
    VerifySigned $installer
    $report.checks+='inert-executable-signature-and-timestamp-verified'
    $manifest=Join-Path $inputs 'payload.json';$catalog=Join-Path $inputs 'payload.cat'
    $document=[ordered]@{schema='branespace.windows_download.v1';version='0.1.0rc1';architecture='x86_64';compatibility_sha256=('a'*64);archive_sha256=(Get-FileHash $archive).Hash.ToLowerInvariant();archive_bytes=(Get-Item $archive).Length;installer_sha256=(Get-FileHash $installer).Hash.ToLowerInvariant();installer_bytes=(Get-Item $installer).Length}
    [IO.File]::WriteAllText($manifest,($document|ConvertTo-Json -Compress)+"`n",[Text.UTF8Encoding]::new($false))
    $null=New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
    $stage='scan-and-sign-inert-catalog'
    $report.catalog_signer='CodeSignTool-1.3.2'
    SignCatalog $scanner $catalog
    $report.checks+='catalog-signature-and-timestamp-verified'
    $stage='verify-complete-authenticated-payload'
    $verify=Join-Path $PSScriptRoot '..\..\delivery\verify_windows.ps1'
    $selected=@{Directory=$inputs;ExpectedVersion='0.1.0rc1';ExpectedArchitecture='x86_64';ExpectedCompatibilitySha256=$document.compatibility_sha256;ExpectedArchiveSha256=$document.archive_sha256;ExpectedArchiveBytes=$document.archive_bytes;AllowedSignerSha256=@($pin)}
    $observed=& $verify @selected
    if(-not $observed.verified -or $observed.qualified -or $observed.installer_signer_sha256 -cne $pin -or $observed.catalog_signer_sha256 -cne $pin){throw 'Payload verification differs from the issued identity.'}
    $report.checks+='native-manifest-and-complete-payload-verified'
    $report.signing_outcome='verified'
    $stage='reject-changed-payload'
    [IO.File]::AppendAllText($archive,'changed')
    $rejected=$false
    try {$null=& $verify @selected} catch {$rejected=$true}
    if(-not $rejected){throw 'Changed payload was accepted.'}
    $report.checks+='changed-payload-rejected'
    $report.passed=$true
    $stage='complete'
    }
    }
} catch {
    # Vendor errors can contain account details. Keep only the fixed phase and exit code.
    $failure=$true
} finally {
    $report.stage=$stage
    # Inspect fixed inert output paths even when SignTool exits unsuccessfully.
    # A remote request can have happened without a complete local signature.
    $report.signature_observations=@()
    foreach($name in @('inputs/BranespaceInstaller.exe','inputs/payload.cat','catalog-output/payload.cat',
        'payload/payload.cat','signed-native/Branespace.exe','signed-native/BranespaceService.exe','signed-native/BranespaceInstaller.exe')) {
        $path=Join-Path $work $name
        if(Test-Path -LiteralPath $path -PathType Leaf) {
            try {
                $observed=Get-AuthenticodeSignature -LiteralPath $path
                $report.signature_observations+=@{input=$name;status=[string]$observed.Status
                    sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
                    signer_matches=($null -ne $observed.SignerCertificate -and (CertificateHash $observed.SignerCertificate) -ceq $pin)
                    timestamp_present=($null -ne $observed.TimeStamperCertificate)}
            } catch {$report.signature_observations+=@{input=$name;inspection_failed=$true}}
        }
    }
    $report.provider_diagnostics=@()
    try {
        $logRoot=Join-Path $env:APPDATA 'eSignerCKA\KSP'
        if(Test-Path -LiteralPath $logRoot -PathType Container) {
            foreach($log in @(Get-ChildItem -LiteralPath $logRoot -File -Filter '*.log' | Select-Object -First 4)) {
                if($log.Length -gt 1048576){$report.provider_diagnostics+=@{log_exceeds_bound=$true};continue}
                $raw=[IO.File]::ReadAllText($log.FullName)
                $report.provider_diagnostics+=@{oauth_error_codes=@(OAuthErrorCodes $raw)
                    otp_refused=($raw -match '(?i)(invalid[_ ]otp|otp is invalid|invalid (one.time.password|totp)|incorrect otp)')
                    scan_required=($raw -match '(?i)hash needs to be scanned|hash.*not.*scanned')
                    permission_refused=($raw -match '(?i)(access_denied|permission.denied|forbidden)')
                    http_errors=@([regex]::Matches($raw,'(?i)(?:http|status(?: code)?)\D{0,10}([45]\d\d)')|ForEach-Object {$_.Groups[1].Value}|Select-Object -Unique)}
                $raw=$null
            }
        }
    } catch {$report.provider_diagnostics+=@{inspection_failed=$true}}
    foreach($name in @('ESIGNER_USERNAME','ESIGNER_PASSWORD','ESIGNER_TOTP_SECRET','ESIGNER_CREDENTIAL_ID')){[Environment]::SetEnvironmentVariable($name,$null)}
    if($installed) {
        $stage='unload-signing-certificate'
        try {RunQuiet $cka @('unload') 30;$report.certificate_unloaded=$true} catch {$failure=$true}
    }
    foreach($path in @((Join-Path $work 'cka'),(Join-Path $env:APPDATA 'eSignerCKA'),(Join-Path $work 'scanner'),(Join-Path $work 'scanner.zip'))) {
        if(Test-Path -LiteralPath $path){try {Remove-Item -LiteralPath $path -Recurse -Force} catch {$failure=$true}}
    }
    if($failure){$report.passed=$false}
    [IO.File]::WriteAllText((Join-Path $work 'result.json'),($report|ConvertTo-Json -Depth 5)+"`n")
    $report|ConvertTo-Json -Depth 5
}
if($failure){throw 'The bounded signing rehearsal did not pass. Inspect its sanitized phase report; do not automatically repeat signing.'}
