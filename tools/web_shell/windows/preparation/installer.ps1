#Requires -Version 5.1
<# Build one unsigned x64 native entrypoint with the installed Visual C toolchain.
No network, signing, installation or release qualification is performed. #>
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory,
    [ValidateSet('installer','desktop','service')][string]$EntryPoint='installer')
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($env:OS -cne 'Windows_NT') {throw 'The native Windows compiler is required.'}
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$directory=[IO.Path]::GetFullPath($OutputDirectory).TrimEnd('\')
if ($directory -cne $OutputDirectory -or [IO.Directory]::Exists($directory) -or [IO.File]::Exists($directory) -or
    -not [IO.Directory]::Exists([IO.Path]::GetDirectoryName($directory))) {throw 'Select a fresh absolute output directory with an existing parent.'}
# These paths enter a compiler batch file. Reject cmd expansion/control characters;
# source/target selection is build input, never a shell expression.
foreach ($path in @($root,$directory)) {
    if ($path -match '[%&!^"<>|\r\n]') {throw 'The build path contains unsupported command characters.'}
}
$vswhere=Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if ($LASTEXITCODE -ne 0 -or -not $vs -or @($vs).Count -ne 1 -or $vs -match '[%&!^"<>|\r\n]') {throw 'The installed x64 C compiler could not be located.'}
$developer=Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
$sources=@('launchers/BranespaceInstaller.c',
    'installation/owner_launch.c','installation/owner_inspection.c','installation/owner_preparation.c','installation/owner_group.c',
    'installation/candidate.c','installation/payload.c','installation/extract.c',
    'removal/files.c','removal/recovery.c','removal/start_menu.c','removal/tree.c',
    'custody/owner_channel.c','custody/application_files.c','custody/application_lease.c','custody/application_recovery.c',
    'custody/consumer_registry.c','custody/consumer_record.c')
$inputs=$sources+@('launchers/BranespaceInstaller.rc','launchers/BranespaceInstaller.manifest','launchers/arguments.h',
    'installation/extract.rc','installation/extract.ps1','installation/extract.h','installation/candidate.h',
    'installation/payload.h','installation/owner_launch.h','installation/owner_inspection.h','installation/owner_preparation.h',
    'custody/owner_channel.h','custody/owner_command.h','custody/application_files.h','custody/application_lease.h',
    'custody/application_guard.h','custody/consumer_registry.h','preparation/installer.ps1',
    'removal/files.h','removal/recovery.h','removal/start_menu.h','removal/tree.h')
$stem='BranespaceInstaller';$subsystem='CONSOLE'
if($EntryPoint -ne 'installer') {
    $stem=if($EntryPoint -eq 'desktop'){'Branespace'}else{'BranespaceService'}
    $subsystem='WINDOWS'
    $sources=@(('launchers/'+$stem+'.c'),'custody/application_lease.c','custody/application_files.c')
    $inputs=@(('launchers/'+$stem+'.rc'),('launchers/'+$stem+'.manifest'),'launchers/arguments.h',
        'custody/application_lease.h','custody/application_files.h','custody/application_guard.h','preparation/installer.ps1')
    if($EntryPoint -eq 'desktop') {
        $sources+=@('custody/consumer_command.c','custody/consumer_registry.c','custody/consumer_record.c',
            'custody/owner_channel.c','custody/owner_command.c')
        $inputs+=@('launchers/Branespace.ico','launchers/desktop_arguments.h','custody/consumer_command.h','custody/consumer_registry.h',
            'custody/owner_channel.h','custody/owner_command.h')
    }
    $inputs+=$sources
}
$hashes=[ordered]@{}
foreach ($name in $inputs) {$hashes[$name]=(Get-FileHash -LiteralPath (Join-Path $root $name) -Algorithm SHA256).Hash.ToLowerInvariant()}
$null=New-Item -ItemType Directory -Path $directory
$launchers=Join-Path $root 'launchers';$installation=Join-Path $root 'installation';$custody=Join-Path $root 'custody'
$executable=Join-Path $directory ($stem+'.exe')
$sourceArgs=($sources | ForEach-Object {'"'+(Join-Path $root $_)+'"'}) -join ' '
$build=Join-Path $directory 'build.cmd'
$commands=@('@echo off',
    ('call "{0}" -no_logo -arch=amd64 -host_arch=amd64' -f $developer),'if errorlevel 1 exit /b %errorlevel%',
    ('rc /nologo /I"{0}" /fo"{1}\entry.res" "{0}\{2}.rc"' -f $launchers,$directory,$stem),'if errorlevel 1 exit /b %errorlevel%')
$resources='"'+$directory+'\entry.res"'
$defines='/wd4996';$libraries='advapi32.lib shell32.lib user32.lib bcrypt.lib'
if($EntryPoint -eq 'installer') {
    $commands+=@(('rc /nologo /I"{0}" /fo"{1}\extract.res" "{0}\extract.rc"' -f $installation,$directory),'if errorlevel 1 exit /b %errorlevel%')
    $resources+=' "'+$directory+'\extract.res"'
    $defines='/DBRANESPACE_WINDOWS_INSTALLER'
    $libraries='advapi32.lib bcrypt.lib crypt32.lib wintrust.lib ole32.lib oleaut32.lib shell32.lib taskschd.lib uuid.lib'
}
$commands+=@(
    ('cl /nologo /std:c11 /W4 /WX /O2 /MT /GS /guard:cf /Brepro /DUNICODE /D_UNICODE {6} /I"{0}" /I"{1}" /I"{2}" {3} {7} /Fe:"{5}" /Fo:"{4}\\" /link /INCREMENTAL:NO /MANIFEST:NO /DYNAMICBASE /HIGHENTROPYVA /NXCOMPAT /GUARD:CF /SUBSYSTEM:{8} {9}' -f $custody,$installation,$launchers,$sourceArgs,$directory,$executable,$defines,$resources,$subsystem,$libraries),
    'exit /b %errorlevel%')
$commands=$commands -join "`r`n"
[IO.File]::WriteAllText($build,$commands,[Text.UTF8Encoding]::new($false))
& $env:ComSpec /d /c $build | Out-Host
if ($LASTEXITCODE -ne 0) {throw 'Native installer compilation failed; build output is retained.'}
foreach ($name in $inputs) {
    if ($hashes[$name] -cne (Get-FileHash -LiteralPath (Join-Path $root $name) -Algorithm SHA256).Hash.ToLowerInvariant()) {
        throw 'Installer source changed during compilation; output is not admitted.'
    }
}
$image=[IO.File]::ReadAllBytes($executable)
if ($image.Length -lt 256 -or $image.Length -gt 67108864 -or [BitConverter]::ToUInt16($image,0) -ne 0x5a4d) {throw 'Invalid installer image.'}
$pe=[BitConverter]::ToInt32($image,60)
if ($pe -lt 64 -or $pe -gt ($image.Length-264) -or [BitConverter]::ToUInt32($image,$pe) -ne 0x4550 -or
    [BitConverter]::ToUInt16($image,$pe+4) -ne 0x8664 -or [BitConverter]::ToUInt16($image,$pe+24) -ne 0x20b -or
    [BitConverter]::ToUInt16($image,$pe+92) -ne $(if($EntryPoint -eq 'installer'){3}else{2}) -or ([BitConverter]::ToUInt16($image,$pe+94) -band 0x4160) -ne 0x4160) {
    throw 'The native entry lacks its expected x64 image protections.'
}
$report=[ordered]@{qualified=$false;architecture='x86_64';entrypoint=$EntryPoint;signing_performed=$false;installation_performed=$false
    executable=$executable;sha256=(Get-FileHash -LiteralPath $executable -Algorithm SHA256).Hash.ToLowerInvariant();sources=$hashes}
[IO.File]::WriteAllText((Join-Path $directory 'build.json'),($report|ConvertTo-Json -Depth 4)+"`n",[Text.UTF8Encoding]::new($false))
[pscustomobject]$report
