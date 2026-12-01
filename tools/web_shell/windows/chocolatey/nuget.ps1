# Fixed native NuGet invocation shared by package admission and signing checks.
function InvokeNuget([string]$file,[string[]]$arguments) {
    $start=[Diagnostics.ProcessStartInfo]::new($file)
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    # Fixed filenames, commands and fingerprints only. This also works on PS5.1.
    foreach($argument in $arguments){if($argument -match '["\r\n]' -or $argument.EndsWith('\')){throw 'Unsupported native argument.'}}
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    # A managed verifier must not inherit CLR profiling/startup hooks, proxy
    # credentials or NuGet configuration through the calling application.
    $system=[Environment]::SystemDirectory
    $start.WorkingDirectory=$system
    $start.EnvironmentVariables.Clear()
    $start.EnvironmentVariables['SystemRoot']=[IO.Directory]::GetParent($system).FullName
    $start.EnvironmentVariables['WINDIR']=$start.EnvironmentVariables['SystemRoot']
    $start.EnvironmentVariables['PATH']=$system
    $start.EnvironmentVariables['TEMP']=[IO.Path]::GetTempPath()
    $start.EnvironmentVariables['TMP']=$start.EnvironmentVariables['TEMP']
    foreach($folder in @('UserProfile','ApplicationData','LocalApplicationData')) {
        $name=@{UserProfile='USERPROFILE';ApplicationData='APPDATA';LocalApplicationData='LOCALAPPDATA'}[$folder]
        $start.EnvironmentVariables[$name]=[Environment]::GetFolderPath($folder)
    }
    $start.EnvironmentVariables['NUGET_CERT_REVOCATION_MODE']='online'
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if(-not $process.WaitForExit(60000)) {
            $process.Kill();$process.WaitForExit(5000)|Out-Null
            throw 'Native NuGet verification exceeded its wait budget.'
        }
        if(-not $output.Wait(2000) -or -not $errors.Wait(2000)){throw 'Native NuGet output did not settle.'}
        $diagnostic=$output.Result+$errors.Result
        return @{exit_code=$process.ExitCode
            codes=@([regex]::Matches($diagnostic,'\bNU[0-9]{4}\b')|ForEach-Object {$_.Value}|Select-Object -Unique)
            author_count=[regex]::Matches($diagnostic,'(?m)^Signature type: Author\r?$').Count
            timestamp_count=[regex]::Matches($diagnostic,'(?m)^Timestamp: \S').Count
            verified=($diagnostic -cmatch '(?m)^Successfully verified package ')}
    } finally {$process.Dispose()}
}
function InspectNugetSignature([string]$verifier,[string]$file,[string[]]$signer,[string]$config) {
    if($signer.Count -lt 1 -or $signer.Count -gt 8 -or @($signer|Select-Object -Unique).Count -ne $signer.Count){throw 'An explicit bounded signer policy is required.'}
    foreach($pin in $signer){if($pin -cnotmatch '\A[0-9a-f]{64}\z'){throw 'An exact certificate SHA-256 is required.'}}
    $observed=InvokeNuget $verifier @('verify','-All',$file,'-CertificateFingerprint',($signer -join ';'),
        '-ConfigFile',$config,'-NonInteractive','-ForceEnglishOutput')
    $observed.accepted=($observed.exit_code -eq 0 -and $observed.codes.Count -eq 0 -and
        $observed.author_count -eq 1 -and $observed.timestamp_count -ge 1 -and $observed.verified)
    return $observed
}
