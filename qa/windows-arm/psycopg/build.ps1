# Public research input. Builds one native Psycopg wheel from immutable upstream bytes.
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Work)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'Windows is required.' }
$workPath = [IO.Path]::GetFullPath($Work)
if ((Test-Path -LiteralPath $workPath) -or $workPath -ne $Work -or $workPath -match '[%&!^"<>|\r\n]' -or $PSScriptRoot -match '[%&!^"<>|\r\n]') {throw 'Select a fresh absolute build root.'}
$null = New-Item -ItemType Directory -Path $workPath
$cache = Join-Path $workPath 'inputs'
$driver = Join-Path $PSScriptRoot 'arm_psycopg.py'
# The runner interpreter is used only for hash-checked HTTPS acquisition. Source builds use PSF CPython below.
& python -I -B $driver fetch $cache
if($LASTEXITCODE -ne 0) {throw 'Public build inputs could not be authenticated.'}
$archive = Join-Path $cache 'python-3.14.8-arm64.zip'
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ine 'b147a5719d871f5b16b18a7da8533db1926f06018c2b00f1ecd20444f7a40057') {throw 'Selected PSF CPython archive changed.'}
$runtime=Join-Path $workPath 'python'
Expand-Archive -LiteralPath $archive -DestinationPath $runtime
$python=Join-Path $runtime 'python.exe'
if ((Get-FileHash -LiteralPath $python -Algorithm SHA256).Hash -ine 'e39f93877b18f23d8593c65ececef341a5b52b738f0495ef034452bee17e9d6b') {throw 'Selected PSF interpreter changed.'}
$vswhere=Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs=@(& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath)
if ($LASTEXITCODE -ne 0 -or $vs.Count -ne 1 -or $vs[0] -match '[%&!^"<>|\r\n]') {throw 'Native MSVC ARM64 tools were not found.'}
$dev=Join-Path $vs[0] 'Common7\Tools\VsDevCmd.bat'
$hostBuild=Join-Path $workPath 'build'
$env:VCPKG_MAX_CONCURRENCY='4'
$cmd=Join-Path $workPath 'native.cmd'
$lines=@('@echo off',('call "{0}" -no_logo -arch=arm64 -host_arch=arm64' -f $dev), 'if errorlevel 1 exit /b %errorlevel%',('"{0}" -I -B "{1}" build "{2}" "{3}"' -f $python,$driver,$cache,$hostBuild),'exit /b %errorlevel%')
[IO.File]::WriteAllText($cmd,($lines -join "`r`n")+"`r`n",[Text.Encoding]::ASCII)
& $env:ComSpec /d /c $cmd
if ($LASTEXITCODE -ne 0) {throw 'The native build or controlled driver readback failed.'}
