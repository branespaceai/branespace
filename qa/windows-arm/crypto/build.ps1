$ErrorActionPreference = 'Stop'
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.ARM64 -property installationPath
if ($LASTEXITCODE -ne 0 -or -not $vs) { throw 'MSVC ARM64 tools missing' }
$env:BRANE_ARM_VS = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
$env:BRANE_ARM_PY = (Get-Command python.exe).Source
$env:BRANE_ARM_BUILD = Join-Path $PSScriptRoot 'build.py'
& $env:ComSpec /d /s /c 'call "%BRANE_ARM_VS%" -no_logo -arch=arm64 -host_arch=arm64 && "%BRANE_ARM_PY%" -I -B "%BRANE_ARM_BUILD%"'
exit $LASTEXITCODE
