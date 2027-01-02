# Windows native build. No signing tools, installation or binary execution.
param([Parameter(Mandatory)][ValidateSet('x86_64','arm64')][string]$Cpu)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$hostCpu = [Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
$target = if ($Cpu -eq 'arm64') { 'arm64' } else { 'amd64' }
if (($Cpu -eq 'arm64' -and $hostCpu -ne 'Arm64') -or
    ($Cpu -eq 'x86_64' -and $hostCpu -ne 'X64')) { throw 'Runner architecture mismatch' }
$work = Join-Path $env:RUNNER_TEMP 'BS5'
$src = Join-Path $work 'source'
$out = Join-Path $work 'result'
$null = New-Item -ItemType Directory -Path $work
$null = New-Item -ItemType Directory -Path $out
$commit = git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw 'Cannot determine input revision' }
python -IB (Join-Path $PSScriptRoot 'stage.py') (Get-Location).Path $src $Cpu
if ($LASTEXITCODE -ne 0) { throw 'Failed to prepare verified sources' }
foreach ($flag in 'CL','_CL_','LINK','_LINK_') {
    if ([Environment]::GetEnvironmentVariable($flag)) { throw "Unexpected compiler flag variable $flag" }
}
$component = if ($Cpu -eq 'arm64') { 'ARM64' } else { 'x86.x64' }
$vswhere = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires "Microsoft.VisualStudio.Component.VC.Tools.$component" -property installationPath
if ($LASTEXITCODE -ne 0 -or !$vs) { throw 'Matching Visual C++ installation missing' }
$dev = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
$probe = Join-Path $work 'tools.cmd'
@("@echo off", ('call "{0}" -no_logo -arch={1} -host_arch={1}' -f $dev,$target),
  'if errorlevel 1 exit /b 1','where cl.exe','where link.exe','where rc.exe') |
  Set-Content -LiteralPath $probe -Encoding ascii
$toolPaths = & $env:ComSpec /d /c $probe
if ($LASTEXITCODE -ne 0) { throw 'Compiler discovery failed' }
$tools = [ordered]@{}
foreach ($name in 'cl.exe','link.exe','rc.exe') {
    $path = $toolPaths | Where-Object { $_.EndsWith(('\'+$name),[StringComparison]::OrdinalIgnoreCase) } | Select-Object -First 1
    if (!$path) { throw "Missing $name" }
    $tools[$name] = [ordered]@{version=(Get-Item -LiteralPath $path).VersionInfo.FileVersion;sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()}
}
$record = [ordered]@{source=$commit;branch_commit=$env:GITHUB_SHA;run=$env:GITHUB_RUN_ID;attempt=$env:GITHUB_RUN_ATTEMPT;cpu=$Cpu;native=$hostCpu;image=$env:ImageOS;version=$env:ImageVersion;tools=$tools}
$record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $out 'runner.json') -Encoding utf8NoBOM
$script = Join-Path $src 'preparation\installer.ps1'
$entries = [ordered]@{desktop='Branespace.exe';service='BranespaceService.exe';installer='BranespaceInstaller.exe'}
Set-Location -LiteralPath $work
foreach ($entry in $entries.Keys) {
    $file = $entries[$entry]
    $first = $null
    foreach ($pass in 1,2) {
        $dest = Join-Path $work ($entry+$pass)
        $null = & $script -EntryPoint $entry -OutputDirectory $dest
        $exe = Join-Path $dest $file
        $reportPath = Join-Path $dest 'build.json'
        $claim = Get-Content -Raw -LiteralPath $reportPath | ConvertFrom-Json
        $digest = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($claim.sha256 -cne $digest -or $claim.architecture -cne $Cpu -or $claim.entrypoint -cne $entry -or
            $claim.qualified -or $claim.signing_performed -or $claim.installation_performed) { throw 'Build record mismatch' }
        if ($pass -eq 1) {
            $first = $digest
            Copy-Item -LiteralPath $exe -Destination (Join-Path $out $file)
        }
        Copy-Item -LiteralPath $reportPath -Destination (Join-Path $out "$entry-$pass.json")
        Write-Host "Compiled $Cpu $entry pass=$pass sha256=$digest"
    }
    if ($digest -cne $first) { Write-Warning "Rebuild differs for $entry. Hold for investigation." }
}
$zip = Join-Path $work 'return.zip'
[IO.Compression.ZipFile]::CreateFromDirectory($out, $zip)
$data = [IO.File]::ReadAllBytes($zip)
$key = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
$nonce = [Security.Cryptography.RandomNumberGenerator]::GetBytes(12)
$tag = [byte[]]::new(16)
$encrypted = [byte[]]::new($data.Length)
$aes = [Security.Cryptography.AesGcm]::new($key,16)
$rsa = [Security.Cryptography.RSA]::Create()
try {
    $aes.Encrypt($nonce,$data,$encrypted,$tag,$null)
    $rsa.FromXmlString([IO.File]::ReadAllText((Join-Path $PSScriptRoot 'return-public.xml')))
    $wrapped = $rsa.Encrypt($key,[Security.Cryptography.RSAEncryptionPadding]::OaepSHA256)
    $payload = Join-Path $env:RUNNER_TEMP 'native.enc'
    [IO.File]::WriteAllBytes($payload, [byte[]]($wrapped + $nonce + $tag + $encrypted))
    Write-Host ('Envelope SHA256='+(Get-FileHash -LiteralPath $payload -Algorithm SHA256).Hash.ToLowerInvariant())
} finally {
    $aes.Dispose()
    $rsa.Dispose()
}
