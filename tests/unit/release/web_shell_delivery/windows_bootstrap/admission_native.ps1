# Hosted disposable identity only. Sign and admit one inert recipe, execute none.
param([string]$Package,[string]$Work,[string]$Version,[int]$Revision,[string]$Compatibility,
    [Security.Cryptography.X509Certificates.X509Certificate2]$Certificate)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if($env:GITHUB_ACTIONS -cne 'true' -or $env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1'){throw 'Disposable Windows CI only.'}
. (Join-Path $PSScriptRoot '../../../../../tools/web_shell/windows/signing/nuget_package.ps1')
. (Join-Path $PSScriptRoot '../../../../../tools/web_shell/windows/chocolatey/admission.ps1')
$null=New-Item -ItemType Directory -Path $Work
$verifier=PrepareNugetVerifier $Work
$config=Join-Path $Work 'NuGet.Config'
[IO.File]::WriteAllText($config,'<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>')
$hash=[Security.Cryptography.SHA256]::Create()
try{$pin=[BitConverter]::ToString($hash.ComputeHash($Certificate.RawData)).Replace('-','').ToLowerInvariant()}
finally{$hash.Dispose()}
$signedDirectory=Join-Path $Work 'signed';$null=New-Item -ItemType Directory -Path $signedDirectory
$sign=InvokeNuget $verifier @('sign',$Package,'-CertificateFingerprint',$pin,'-CertificateStoreLocation','CurrentUser',
    '-CertificateStoreName','My','-Timestamper','http://timestamp.digicert.com','-TimestampHashAlgorithm','SHA256',
    '-OutputDirectory',$signedDirectory,'-ConfigFile',$config,'-NonInteractive','-ForceEnglishOutput')
if($sign.exit_code -ne 0){throw ('Disposable native package signing failed: '+($sign.codes -join ','))}
$signed=Join-Path $signedDirectory ([IO.Path]::GetFileName($Package))
$digest=(Get-FileHash -LiteralPath $signed -Algorithm SHA256).Hash.ToLowerInvariant()
$size=(Get-Item -LiteralPath $signed).Length
$selection=OpenChocolateyPackage $signed $digest $size $Version $Revision $Compatibility $verifier @($pin) $config
try {
    $held=$false
    try {$write=[IO.File]::Open($signed,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::Read);$write.Dispose()}
    catch [IO.IOException] {$held=$true}
    if(-not $held){throw 'Admitted package did not retain immutable input custody.'}
    if($selection.package_version -cne (GetChocolateyVersion $Version $Revision)){throw 'Admitted identity differs.'}
} finally {$selection.custody.Dispose()}
$cases=@('wrong-digest','wrong-signer','unsigned','different-revision','different-compatibility')
foreach($case in $cases){
    $inputFile=$signed;$inputDigest=$digest;$inputSize=$size;$inputSigner=$pin;$inputRevision=$Revision;$inputCompatibility=$Compatibility
    switch($case){
        'wrong-digest' {$inputDigest='0'*64}
        'wrong-signer' {$inputSigner='0'*64}
        'unsigned' {$inputFile=$Package;$inputDigest=(Get-FileHash -LiteralPath $Package -Algorithm SHA256).Hash.ToLowerInvariant();$inputSize=(Get-Item -LiteralPath $Package).Length}
        'different-revision' {$inputRevision++}
        'different-compatibility' {$inputCompatibility='0'*64}
    }
    $refused=$false
    try {
        $unexpected=OpenChocolateyPackage $inputFile $inputDigest $inputSize $Version $inputRevision $inputCompatibility $verifier @($inputSigner) $config
        $unexpected.custody.Dispose()
    } catch {$refused=$true}
    if(-not $refused){throw ('Native package admission accepted '+$case)}
}
$report=@{qualified=$false;passed=$true;native_signed_recipe_admitted=$true;timestamp_verified=$true;
    input_custody_retained=$true;refused=$cases;recipe_executed=$false;production_signatures_requested=0}
$json=$report|ConvertTo-Json -Depth 4
[IO.File]::WriteAllText((Join-Path $Work 'result.json'),$json)
$json
