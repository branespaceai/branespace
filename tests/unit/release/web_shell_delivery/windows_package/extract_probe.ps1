#Requires -Version 5.1
param([string]$Directory,[hashtable]$Selection,
      [Security.Cryptography.X509Certificates.X509Certificate2]$Certificate)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {throw 'Disposable Windows CI only.'}
$work=Join-Path $env:RUNNER_TEMP ('brane-extract-'+[Guid]::NewGuid().ToString('N'))
$stage=Join-Path $env:ProgramFiles ('BranespaceExtractRnD-'+[Guid]::NewGuid().ToString('N'))
$null=New-Item -ItemType Directory -Path $work,$stage
$utf8=[Text.UTF8Encoding]::new($false)
$checks=[Collections.Generic.List[string]]::new()
function Seal([string]$path,[bool]$directory) {
    $acl=if ($directory) {[Security.AccessControl.DirectorySecurity]::new()} else {[Security.AccessControl.FileSecurity]::new()}
    $acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
    if ($directory) {[IO.Directory]::SetAccessControl($path,$acl)} else {[IO.File]::SetAccessControl($path,$acl)}
}
function Inputs($items,[switch]$InvalidArchive) {
    $zip=Join-Path $stage 'application.zip'
    if ([IO.File]::Exists($zip)) {[IO.File]::Delete($zip)}
    $file=[IO.File]::Open($zip,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    $archive=[IO.Compression.ZipArchive]::new($file,[IO.Compression.ZipArchiveMode]::Create,$true)
    try {
        $buffer=[byte[]]::new(65536)
        foreach ($item in $items) {
            $entry=$archive.CreateEntry($item.name,[IO.Compression.CompressionLevel]::Optimal)
            if ($item.ContainsKey('attributes')) {$entry.ExternalAttributes=$item.attributes}
            $output=$entry.Open()
            try {
                $remaining=[long]$item.bytes
                while ($remaining -gt 0) {$size=[int][Math]::Min($remaining,$buffer.Length);$output.Write($buffer,0,$size);$remaining-=$size}
            } finally {$output.Dispose()}
        }
    } finally {$archive.Dispose();$file.Dispose()}
    if ($InvalidArchive) {[IO.File]::WriteAllBytes($zip,[byte[]]::new(64))}
    Seal $zip $false
    $installer=Join-Path $stage 'BranespaceInstaller.exe'
    $doc=[ordered]@{schema='branespace.windows_download.v1';version=$Selection.ExpectedVersion;architecture=$Selection.ExpectedArchitecture
        compatibility_sha256=$Selection.ExpectedCompatibilitySha256;archive_sha256=(Get-FileHash $zip -Algorithm SHA256).Hash.ToLowerInvariant()
        archive_bytes=(Get-Item $zip).Length;installer_sha256=(Get-FileHash $installer -Algorithm SHA256).Hash.ToLowerInvariant();installer_bytes=(Get-Item $installer).Length}
    $manifest=Join-Path $stage 'payload.json';$catalog=Join-Path $stage 'payload.cat'
    [IO.File]::WriteAllText($manifest,($doc|ConvertTo-Json -Compress)+"`n",$utf8);Seal $manifest $false
    if ([IO.File]::Exists($catalog)) {[IO.File]::Delete($catalog)}
    $null=Microsoft.PowerShell.Security\New-FileCatalog -Path $manifest -CatalogFilePath $catalog -CatalogVersion 2
    $null=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $Certificate -HashAlgorithm SHA256
    Seal $catalog $false
    $script:chosen=$Selection.Clone();$script:chosen.ExpectedArchiveSha256=$doc.archive_sha256;$script:chosen.ExpectedArchiveBytes=$doc.archive_bytes
}
function Extract([string]$name,[int]$expected,[string]$destination,[string]$timeout='') {
    $start=[Diagnostics.ProcessStartInfo]::new();$start.FileName=$script:probe
    $start.Arguments='"{0}" {1} {2} {3} {4} {5} {6} "{7}"' -f $stage,$chosen.ExpectedVersion,$chosen.ExpectedArchitecture,$chosen.ExpectedCompatibilitySha256,$chosen.ExpectedArchiveSha256,$chosen.ExpectedArchiveBytes,$chosen.AllowedSignerSha256[0],$destination
    if ($timeout) {$start.Arguments+=' '+$timeout}
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(40000) -or -not $output.Wait(1000) -or -not $errors.Wait(1000)) {throw 'Extraction fixture deadline.'}
        if ($process.ExitCode -ne $expected -or $output.Result -notmatch 'authenticated-payload') {
            throw ('Extraction '+$name+' exit='+$process.ExitCode+' output='+$output.Result+' diagnostics='+$errors.Result)
        }
    } finally {if (-not $process.HasExited) {$process.Kill();$null=$process.WaitForExit(5000)};$process.Dispose()}
    $checks.Add($name);Write-Host ('native-extraction-'+$name)
}
try {
    Add-Type -AssemblyName System.IO.Compression
    Seal $stage $true
    Copy-Item -LiteralPath (Join-Path $Directory 'BranespaceInstaller.exe') -Destination $stage
    Seal (Join-Path $stage 'BranespaceInstaller.exe') $false
    $vswhere=Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $vs) {throw 'Compiler unavailable.'}
    $developer=Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
    $custody=(Resolve-Path './tools/web_shell/windows/custody').Path
    $installation=(Resolve-Path './tools/web_shell/windows/installation').Path
    $launchers=(Resolve-Path './tools/web_shell/windows/launchers').Path
    $source=Join-Path $PSScriptRoot 'extract_probe.c';$script:probe=Join-Path $work 'ExtractProbe.exe'
    $build=Join-Path $work 'build.cmd'
    [IO.File]::WriteAllText($build,(@('@echo off',('call "{0}" -no_logo -arch=amd64 -host_arch=amd64' -f $developer),'if errorlevel 1 exit /b %errorlevel%',
        ('rc /nologo /I"{0}" /fo"{1}\extract.res" "{0}\extract.rc"' -f $installation,$work),'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /DBRANESPACE_EXTRACT_TRACE /DBRANESPACE_PAYLOAD_TRACE /I"{0}" /I"{1}" /I"{2}" "{1}\extract.c" "{1}\payload.c" "{0}\application_files.c" "{3}" "{4}\extract.res" advapi32.lib bcrypt.lib crypt32.lib wintrust.lib /Fe:"{5}" /Fo:"{4}\\"' -f $custody,$installation,$launchers,$source,$work,$probe),'exit /b %errorlevel%') -join "`r`n"),[Text.ASCIIEncoding]::new())
    & $env:ComSpec /d /c $build
    if ($LASTEXITCODE -ne 0) {throw 'Extraction compilation failed.'}
    Inputs @(@{name='small.txt';bytes=32},@{name='nested/data.bin';bytes=8388608},@{name='empty/';bytes=0},@{name=('powers'+[char]0x00b2+'.txt');bytes=16})
    $destination=Join-Path $stage 'valid'
    Extract 'valid-streaming-application-data' 0 $destination
    if ((Get-Item -LiteralPath (Join-Path $destination 'nested/data.bin')).Length -ne 8388608 -or
        (Get-Item -LiteralPath (Join-Path $destination 'small.txt')).Length -ne 32 -or
        -not [IO.Directory]::Exists((Join-Path $destination 'empty'))) {throw 'Extracted content mismatch.'}
    if ((Get-FileHash -LiteralPath (Join-Path $destination 'nested/data.bin') -Algorithm SHA256).Hash.ToLowerInvariant() -cne '2daeb1f36095b44b318410b3f4e8b5d989dcc7bb023d1426c492dab0a3053e74') {throw 'Extracted hash mismatch.'}
    $objects=@((Get-Item -LiteralPath $destination)) + @(Get-ChildItem -LiteralPath $destination -Recurse)
    foreach ($item in $objects) {
        $acl=if ($item.PSIsContainer) {[IO.Directory]::GetAccessControl($item.FullName)} else {[IO.File]::GetAccessControl($item.FullName)}
        $rules=$acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
        if (-not $acl.AreAccessRulesProtected -or $rules.Count -ne 3 -or
            $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -cne 'S-1-5-32-544') {throw ('Extracted custody mismatch: '+$item.Name+' '+$acl.GetSecurityDescriptorSddlForm([Security.AccessControl.AccessControlSections]::All))}
        foreach ($rule in $rules) {
            $expected=switch -CaseSensitive ($rule.IdentityReference.Value) {'S-1-5-32-545' {0x1200a9} 'S-1-5-32-544' {0x1f01ff} 'S-1-5-18' {0x1f01ff} default {throw 'Unexpected extracted principal.'}}
            if ([int]$rule.FileSystemRights -ne $expected -or $rule.IsInherited -or $rule.AccessControlType -ne 'Allow') {throw 'Extracted access mismatch.'}
        }
    }
    $checks.Add('complete-tree-has-protected-shared-access')
    Extract 'existing-destination-refused' 71 $destination
    if ((Get-Item -LiteralPath (Join-Path $destination 'nested/data.bin')).Length -ne 8388608) {throw 'Existing output changed.'}
    $cases=[ordered]@{
        traversal=@(@{name='../escaped.txt';bytes=32})
        absolute=@(@{name='/escaped.txt';bytes=1})
        backslash=@(@{name='a\escaped.txt';bytes=1})
        stream=@(@{name='a.txt:stream';bytes=1})
        device=@(@{name='CON.txt';bytes=1})
        superscript_device=@(@{name=('COM'+[char]0x00b9+'.txt');bytes=1})
        short_alias=@(@{name='LONGFI~1.txt';bytes=1})
        trailing_dot=@(@{name='trailing.';bytes=1})
        trailing_space=@(@{name='trailing ';bytes=1})
        case_collision=@(@{name='A.txt';bytes=1},@{name='a.txt';bytes=1})
        duplicate=@(@{name='a.txt';bytes=1},@{name='a.txt';bytes=1})
        file_parent=@(@{name='a';bytes=1},@{name='a/b.txt';bytes=1})
        directory_case=@(@{name='A/one';bytes=1},@{name='a/two';bytes=1})
        symlink=@(@{name='link';bytes=1;attributes=([int]0xa000 -shl 16)})
        directory_data=@(@{name='dir/';bytes=1})
        reparse=@(@{name='link';bytes=1;attributes=0x400})
    }
    foreach ($name in $cases.Keys) {
        Inputs $cases[$name]
        $destination=Join-Path $stage $name
        Extract ('signed-'+$name+'-refused') 75 $destination
        if ([IO.Directory]::GetFileSystemEntries($destination).Length -ne 0) {throw 'Invalid inventory created output.'}
    }
    if ([IO.File]::Exists((Join-Path $stage 'escaped.txt'))) {throw 'Traversal created a file.'}
    Inputs @(@{name='valid.txt';bytes=1}) -InvalidArchive
    Extract 'signed-malformed-zip-refused' 75 (Join-Path $stage 'malformed')
    Inputs @(@{name='valid.txt';bytes=1})
    Extract 'worker-timeout-retains-private-output' 75 (Join-Path $stage 'timeout') '1'
    $weak=Join-Path $stage 'ordinary-writable'
    $null=[IO.Directory]::CreateDirectory($weak)
    $acl=[Security.AccessControl.DirectorySecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;BU)')
    [IO.Directory]::SetAccessControl($weak,$acl)
    Extract 'ordinary-writable-ancestor-refused' 71 (Join-Path $weak 'candidate')
    if ([IO.Directory]::Exists((Join-Path $weak 'candidate'))) {throw 'Unsafe parent changed.'}
    $link=Join-Path $stage 'junction'
    $null=New-Item -ItemType Junction -Path $link -Target $destination
    try {Extract 'reparse-ancestor-refused' 71 (Join-Path $link 'candidate')}
    finally {[IO.Directory]::Delete($link)}
    if ([IO.Directory]::Exists((Join-Path $destination 'candidate'))) {throw 'Reparse target changed.'}
    Write-Host (([ordered]@{qualified=$false;payload_executed=$false;instance_opened=$false;passed=$true;checks=@($checks)})|ConvertTo-Json -Depth 4)
} finally {
    if ([IO.Directory]::Exists($stage)) {Remove-Item -LiteralPath $stage -Recurse -Force}
}
