# Native package observation plus inert publishing inputs. Never installs this recipe.
param([Parameter(Mandatory=$true)][string]$Payload,[Parameter(Mandatory=$true)][string]$Work,
    [Parameter(Mandatory=$true)][string]$Verifier,[Parameter(Mandatory=$true)][string]$Config,
    [Parameter(Mandatory=$true)][string]$Pin,[Parameter(Mandatory=$true)][string]$Chocolatey)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or $env:GITHUB_ACTIONS -cne 'true'){throw 'Disposable CI only.'}
$null=New-Item -ItemType Directory -Path $Work
$utf8=[Text.UTF8Encoding]::new($false)
$document=Get-Content -LiteralPath (Join-Path $Payload 'payload.json') -Raw | ConvertFrom-Json
$version=$document.version;$revision=1
$base='https://branespace-site-staging.ivansivak.workers.dev/downloads/windows/staging/'+$version+'/x86_64/1/chocolatey'
$recipe=Join-Path $Work 'recipe';$signed=Join-Path $Work 'signed';$null=New-Item -ItemType Directory -Path $signed
$label=& python.exe -B -m tools.web_shell.windows.chocolatey.render --channel staging --base-url $base `
    --version $version --revision $revision --architecture x86_64 --compatibility-sha256 $document.compatibility_sha256 `
    --archive-sha256 $document.archive_sha256 --archive-bytes $document.archive_bytes --signer-sha256 $Pin `
    --payload-manifest (Join-Path $Payload 'payload.json') --output $recipe
if($LASTEXITCODE -ne 0){throw 'Publishing recipe preparation failed.'}
. ./tools/web_shell/windows/chocolatey/nuget.ps1
# Chocolatey's nuspec fields are intentionally packed by Chocolatey. The pinned
# Microsoft NuGet tool owns signature verification, not this recipe schema.
$packed=& $Chocolatey pack (Join-Path $recipe 'branespace.nuspec') --outputdirectory $Work --no-progress 2>&1
$packExit=$LASTEXITCODE
[IO.File]::WriteAllText((Join-Path $Work 'pack.log'),($packed -join "`n"),$utf8)
if($packExit -ne 0){throw 'Publishing recipe packing failed; retained pack.log records the native refusal.'}
$packageName='branespace.'+$label+'.nupkg'
$signature=InvokeNuget $Verifier @('sign',(Join-Path $Work $packageName),'-CertificateFingerprint',$Pin,
    '-CertificateStoreLocation','CurrentUser','-CertificateStoreName','My','-Timestamper','http://timestamp.digicert.com',
    '-TimestampHashAlgorithm','SHA256','-OutputDirectory',$signed,'-ConfigFile',$Config,'-NonInteractive','-ForceEnglishOutput')
if($signature.exit_code -ne 0){throw 'Disposable publishing signature failed.'}
$package=Join-Path $signed $packageName
$arguments=@{Package=$package;ExpectedSha256=(Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant()
    ExpectedBytes=(Get-Item -LiteralPath $package).Length;ExpectedVersion=$version;ExpectedRevision=$revision
    ExpectedCompatibilitySha256=$document.compatibility_sha256;AllowedSignerSha256=@($Pin);Verifier=$Verifier;Config=$Config}
$observer='./tools/web_shell/windows/chocolatey/observe.ps1'
$observation=& $observer @arguments
if(-not $observation.verified -or $observation.qualified -or $observation.package_version -cne $label -or
    $observation.manifest_sha256 -cne (Get-FileHash -LiteralPath (Join-Path $Payload 'payload.json') -Algorithm SHA256).Hash.ToLowerInvariant() -or
    $observation.bootstrap_sha256 -cne (Get-FileHash -LiteralPath (Join-Path $recipe 'tools/branespace.ps1') -Algorithm SHA256).Hash.ToLowerInvariant()) {
    throw 'Native package observation differs from the independently read publishing inputs.'
}
$checks=@('exact-native-package-and-embedded-inputs')
foreach($case in @('package-digest','package-size','verifier','configuration')) {
    $changed=$arguments.Clone()
    switch($case) {
        'package-digest' {$changed.ExpectedSha256='0'*64}
        'package-size' {$changed.ExpectedBytes++}
        'verifier' {$changed.Verifier=$Config}
        'configuration' {$changed.Config=(Join-Path $Payload 'payload.json')}
    }
    $refused=$false
    try {$null=& $observer @changed} catch {$refused=$true}
    if(-not $refused){throw ('Invalid publishing input accepted: '+$case)}
    $checks+=$case
}
$payloadCopy=Join-Path $Work 'payload';$null=New-Item -ItemType Directory -Path $payloadCopy
foreach($name in @('payload.json','payload.cat','application.zip','BranespaceInstaller.exe')) {
    Copy-Item -LiteralPath (Join-Path $Payload $name) -Destination $payloadCopy
}
$verified=& ./tools/web_shell/delivery/verify_windows.ps1 -Directory $payloadCopy -ExpectedVersion $version `
    -ExpectedArchitecture x86_64 -ExpectedCompatibilitySha256 $document.compatibility_sha256 `
    -ExpectedArchiveSha256 $document.archive_sha256 -ExpectedArchiveBytes $document.archive_bytes -AllowedSignerSha256 @($Pin)
[IO.File]::WriteAllText((Join-Path $Work 'payload-observation.json'),($verified|ConvertTo-Json -Compress),$utf8)
[IO.File]::WriteAllText((Join-Path $Work 'package-observation.json'),($observation|ConvertTo-Json -Compress),$utf8)
Copy-Item -LiteralPath (Join-Path $recipe 'tools/branespace.ps1') -Destination (Join-Path $Work 'bootstrap.ps1')
$result=@{qualified=$false;passed=$true;recipe_executed=$false;checks=$checks}
[IO.File]::WriteAllText((Join-Path $Work 'result.json'),($result|ConvertTo-Json),$utf8)
$result|ConvertTo-Json
