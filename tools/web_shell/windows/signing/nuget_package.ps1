# Native NuGet package-signing feasibility check. No package installation.
function PrepareNugetVerifier([string]$directory) {
    $file=Join-Path $directory 'nuget.exe'
    if(Test-Path -LiteralPath $file){throw 'The NuGet input must be fresh.'}
    Invoke-WebRequest -Uri 'https://dist.nuget.org/win-x86-commandline/v7.9.0/nuget.exe' -OutFile $file -TimeoutSec 60 -MaximumRedirection 0
    if((Get-Item -LiteralPath $file).Length -ne 8695632 -or
        (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -cne '992d70cac5b06c38efec91806caba64cdcc07e6d963a0959dbbbaf264d33b800') {
        throw 'The pinned NuGet verifier differs.'
    }
    $signature=Get-AuthenticodeSignature -LiteralPath $file
    if($signature.Status -ne 'Valid' -or $null -eq $signature.TimeStamperCertificate -or
        $signature.SignerCertificate.Subject -notmatch 'CN=Microsoft Corporation(?:,|$)') {
        throw 'Native NuGet publisher verification failed.'
    }
    return $file
}
function InvokeNuget([string]$file,[string[]]$arguments) {
    $start=[Diagnostics.ProcessStartInfo]::new($file)
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    # Fixed filenames, commands and fingerprints only. This also works on PS5.1.
    foreach($argument in $arguments){if($argument -match '["\r\n]' -or $argument.EndsWith('\')){throw 'Unsupported native argument.'}}
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    foreach($name in @('ESIGNER_USERNAME','ESIGNER_PASSWORD','ESIGNER_TOTP_SECRET','ESIGNER_CREDENTIAL_ID')){$start.EnvironmentVariables.Remove($name)}
    $start.EnvironmentVariables['NUGET_CERT_REVOCATION_MODE']='online'
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if(-not $process.WaitForExit(60000)) {
            $process.Kill();$process.WaitForExit(5000)|Out-Null
            throw 'Native NuGet verification exceeded its wait budget.'
        }
        $diagnostic=$output.GetAwaiter().GetResult()+$errors.GetAwaiter().GetResult()
        return @{exit_code=$process.ExitCode
            codes=@([regex]::Matches($diagnostic,'\bNU[0-9]{4}\b')|ForEach-Object {$_.Value}|Select-Object -Unique)
            author_count=[regex]::Matches($diagnostic,'(?m)^Signature type: Author\r?$').Count
            timestamp_count=[regex]::Matches($diagnostic,'(?m)^Timestamp: \S').Count
            verified=($diagnostic -cmatch '(?m)^Successfully verified package ')}
    } finally {$process.Dispose()}
}
function InspectNugetSignature([string]$verifier,[string]$file,[string]$signer,[string]$config) {
    if($signer -cnotmatch '\A[0-9a-f]{64}\z'){throw 'An exact certificate SHA-256 is required.'}
    $observed=InvokeNuget $verifier @('verify','-All',$file,'-CertificateFingerprint',$signer,
        '-ConfigFile',$config,'-NonInteractive','-ForceEnglishOutput')
    $observed.accepted=($observed.exit_code -eq 0 -and $observed.codes.Count -eq 0 -and
        $observed.author_count -eq 1 -and $observed.timestamp_count -ge 1 -and $observed.verified)
    return $observed
}
function NewNugetProbe([string]$verifier) {
    $directory=Join-Path $work 'nuget-input'
    $null=New-Item -ItemType Directory -Path $directory
    $utf8=[Text.UTF8Encoding]::new($false)
    $config=Join-Path $directory 'NuGet.Config'
    [IO.File]::WriteAllText($config,'<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>',$utf8)
    [IO.File]::WriteAllText((Join-Path $directory 'README.txt'),'Disposable signing check. This package is never installed.',$utf8)
    $nuspec=Join-Path $directory 'branespace-signing-probe.nuspec'
    $xml='<?xml version="1.0" encoding="utf-8"?><package><metadata><id>branespace-signing-probe</id><version>0.0.0</version><authors>Branespace</authors><description>Inert native signing feasibility check; never published or installed.</description></metadata><files><file src="README.txt" target="tools" /></files></package>'
    [IO.File]::WriteAllText($nuspec,$xml,$utf8)
    $packed=InvokeNuget $verifier @('pack',$nuspec,'-OutputDirectory',$directory,'-ConfigFile',$config,'-NonInteractive','-NoPackageAnalysis','-ForceEnglishOutput')
    $file=Join-Path $directory 'branespace-signing-probe.0.0.0.nupkg'
    if($packed.exit_code -ne 0 -or -not (Test-Path -LiteralPath $file -PathType Leaf)){throw 'Inert package construction failed.'}
    return @{file=$file;config=$config}
}
function SignNugetProbe($scanner,[string]$verifier,$probeInput) {
    $properties=Join-Path $scanner.directory 'conf/code_sign_tool.properties'
    $lines=[IO.File]::ReadAllLines($properties)
    $legacy=@($lines|Where-Object {$_ -match '^TSA_LEGACY_URL='})
    if($legacy.Count -gt 1 -or ($legacy.Count -eq 1 -and $legacy[0] -cne 'TSA_LEGACY_URL=http://ts.ssl.com/legacy')){throw 'The NuGet timestamp endpoint differs.'}
    if($legacy.Count -eq 0){[IO.File]::AppendAllText($properties,"`nTSA_LEGACY_URL=http://ts.ssl.com/legacy`n")}
    $script:stage='scan-and-sign-inert-nuget-package'
    $signed=SignScannedFile $scanner $probeInput.file (Join-Path $work 'nuget-output')
    $script:stage='verify-nuget-package'
    $observed=InspectNugetSignature $verifier $signed $pin $probeInput.config
    $script:report.nuget_verification=$observed
    if(-not $observed.accepted){throw 'Native NuGet signature, exact author or timestamp verification failed.'}
    $script:report.package_sha256=(Get-FileHash -LiteralPath $signed -Algorithm SHA256).Hash.ToLowerInvariant()
    $script:report.checks+='native-nuget-exact-author-and-timestamp-verified'
    $script:report.signing_outcome='verified'
}
