#Requires -Version 5.1
param([string]$Directory,[hashtable]$Selection)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {throw 'Disposable Windows CI only.'}
$work=Join-Path $env:RUNNER_TEMP ('brane-bootstrap-'+[guid]::NewGuid().ToString('N'))
$parent=Join-Path $env:ProgramFiles ('BranespaceBootstrapRnD-'+[guid]::NewGuid().ToString('N'))
$null=New-Item -ItemType Directory -Path $work,$parent
$acl=[Security.AccessControl.DirectorySecurity]::new()
$acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
[IO.Directory]::SetAccessControl($parent,$acl)
$baseline=@([IO.Directory]::GetDirectories($env:ProgramFiles,'BranespaceInstaller-*'))
$certificate=$null;$server=$null;$store=$null
$bootstrap=Join-Path $work 'install.ps1'
$result=[ordered]@{qualified=$false;passed=$false;checks=@();candidate_executed=$false;instance_opened=$false}
function InvokeBootstrap([string]$name,[string]$application,[bool]$offline,[bool]$success,[string]$required='', [string]$action='Install') {
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=Join-Path ([Environment]::SystemDirectory) 'WindowsPowerShell\v1.0\powershell.exe'
    $start.Arguments='-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -ApplicationDirectory "{1}"' -f $bootstrap,$application
    $start.Arguments+=' -Action '+$action
    if ($offline) {$start.Arguments+=' -PayloadDirectory "'+$Directory+'"'}
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(90000) -or -not $output.Wait(1000) -or -not $errors.Wait(1000)) {throw 'Data-free bootstrap fixture deadline; operation is not retried.'}
        $text=$output.Result+$errors.Result
        [IO.File]::WriteAllText((Join-Path $work ($name+'.log')),$text,[Text.UTF8Encoding]::new($false))
        if (($process.ExitCode -eq 0) -ne $success -or ($required -and -not $text.Contains($required))) {
            throw ('Bootstrap '+$name+' exit='+$process.ExitCode+' diagnostics='+$text)
        }
        if (-not $success -and ([IO.Directory]::Exists($application) -or $output.Result.Contains('Running authenticated'))) {
            throw 'Rejected download reached installation.'
        }
    } finally {$process.Dispose()}
    $result.checks+=$name;Write-Host ('powershell-bootstrap-'+$name)
}
try {
    Add-Type -Path (Join-Path $PSScriptRoot 'https_fixture.cs')
    $certificate=New-SelfSignedCertificate -DnsName localhost -Type SSLServerAuthentication -CertStoreLocation 'Cert:\CurrentUser\My' `
        -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
    $store=[Security.Cryptography.X509Certificates.X509Store]::new('Root','LocalMachine')
    $store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite);$store.Add($certificate)
    $server=[BranespaceTest.ReleaseServer]::new($certificate,$Directory)
    $url='https://localhost:'+$server.Port+'/release'
    & python.exe -B -m tools.web_shell.windows.delivery.render --channel staging --base-url $url `
        --version $Selection.ExpectedVersion --architecture $Selection.ExpectedArchitecture `
        --compatibility-sha256 $Selection.ExpectedCompatibilitySha256 --archive-sha256 $Selection.ExpectedArchiveSha256 `
        --archive-bytes $Selection.ExpectedArchiveBytes --signer-sha256 $Selection.AllowedSignerSha256[0] --output $bootstrap
    if ($LASTEXITCODE -ne 0) {throw 'PowerShell bootstrap generation failed.'}
    $tokens=$null;$errors=$null
    $null=[Management.Automation.Language.Parser]::ParseFile($bootstrap,[ref]$tokens,[ref]$errors)
    if ($errors.Count) {throw ('Generated PowerShell parse failure: '+($errors.Message -join '; '))}
    $application=Join-Path $parent 'Branespace'
    InvokeBootstrap 'https-first-installation' $application $false $true 'installed.'
    if ($server.Requests -ne 4 -or @(Get-ChildItem -LiteralPath $parent -Filter 'Branespace.branespace-installed.*').Count -ne 1) {throw 'HTTPS install did not publish its exact initial receipt.'}
    InvokeBootstrap 'local-payload-normal-update' $application $true $true 'updated.'
    if ($server.Requests -ne 4 -or @(Get-ChildItem -LiteralPath $parent -Filter 'Branespace.branespace-completed.*' | Where-Object {$_.Name -notlike '*.files'}).Count -ne 1 -or
        [IO.File]::Exists((Join-Path $parent '.Branespace.branespace-update-pending'))) {throw 'Local-payload update did not complete.'}
    if (@([IO.Directory]::GetDirectories($env:ProgramFiles,'BranespaceInstaller-*') | Where-Object {$_ -notin $baseline}).Count) {throw 'Successful bootstrap left its acquisition workspace.'}
    $beforeRemoval=$server.Requests
    InvokeBootstrap 'https-uninstall-without-archive' $application $false $true 'removed; instance data retained.' 'Uninstall'
    if ($server.Requests-$beforeRemoval -ne 3 -or [IO.Directory]::Exists($application) -or
        [IO.Directory]::Exists((Join-Path $parent '.Branespace.branespace-consumers'))) {throw 'Uninstall fetched the archive or left application state.'}
    $server.Mode='redirect'
    InvokeBootstrap 'https-redirect-refused-before-execution' (Join-Path $parent 'Redirect') $false $false 'redirects are not accepted'
    $server.Mode='truncate'
    InvokeBootstrap 'truncated-archive-refused-before-execution' (Join-Path $parent 'Truncated') $false $false
    if ($server.CredentialsReceived) {throw 'Downloader sent credentials or cookies.'}
    $retained=@([IO.Directory]::GetDirectories($env:ProgramFiles,'BranespaceInstaller-*') | Where-Object {$_ -notin $baseline})
    if ($retained.Count -ne 2) {throw 'Failed acquisitions did not retain their separate workspaces.'}
    $result.checks+='failed-acquisition-evidence-retained-without-retry'
    $result.checks+='https-downloader-sends-no-credentials-or-cookies'
    $result.passed=$true
} catch {$result.error=$_.Exception.ToString();throw}
finally {
    if ($null -ne $server) {$server.Dispose()}
    if ($null -ne $certificate) {
        if ($null -ne $store) {$store.Remove($certificate)}
        Remove-Item -LiteralPath ('Cert:\CurrentUser\My\'+$certificate.Thumbprint) -DeleteKey -Force -Confirm:$false
    }
    if ($null -ne $store) {$store.Close()}
    if ($result.passed) {
        foreach ($path in [IO.Directory]::GetDirectories($env:ProgramFiles,'BranespaceInstaller-*')) {
            if ($path -notin $baseline) {Remove-Item -LiteralPath $path -Recurse -Force}
        }
        Remove-Item -LiteralPath $parent -Recurse -Force
    }
    $result | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $work 'result.json')
    Write-Host ($result | ConvertTo-Json -Depth 4)
}
