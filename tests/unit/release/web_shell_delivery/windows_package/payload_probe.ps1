#Requires -Version 5.1
# Extends the existing disposable Authenticode rehearsal with native custody.
param([string]$Directory, [hashtable]$Selection,
      [Security.Cryptography.X509Certificates.X509Certificate2]$Certificate)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the explicitly enabled disposable Windows CI runner.'
}
$work = Join-Path $env:RUNNER_TEMP ('brane-native-payload-' + [Guid]::NewGuid().ToString('N'))
$stage = Join-Path $env:ProgramFiles ('BranespacePayloadRnD-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work,$stage
$files = @('payload.json','payload.cat','application.zip','BranespaceInstaller.exe')
$checks = New-Object Collections.Generic.List[string]
$child = $null
function SealPayload([string]$path, [bool]$directory) {
    $acl = if ($directory) {New-Object Security.AccessControl.DirectorySecurity} else {New-Object Security.AccessControl.FileSecurity}
    $acl.SetAccessRuleProtection($true,$false)
    $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
    foreach ($sid in @('S-1-5-32-544','S-1-5-18','S-1-5-32-545')) {
        $rights = if ($sid -ceq 'S-1-5-32-545') {[Security.AccessControl.FileSystemRights]::ReadAndExecute} else {[Security.AccessControl.FileSystemRights]::FullControl}
        $rule = New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier($sid)),$rights,[Security.AccessControl.AccessControlType]::Allow)
        $null = $acl.AddAccessRule($rule)
    }
    if ($directory) {[IO.Directory]::SetAccessControl($path,$acl)} else {[IO.File]::SetAccessControl($path,$acl)}
}
function ResetPayload {
    foreach ($name in $files) {
        Copy-Item -LiteralPath (Join-Path $Directory $name) -Destination (Join-Path $stage $name) -Force
        SealPayload (Join-Path $stage $name) $false
    }
}
function SignPayloadManifest {
    $catalog = Join-Path $stage 'payload.cat'
    Remove-Item -LiteralPath $catalog -Force
    $null = Microsoft.PowerShell.Security\New-FileCatalog -Path (Join-Path $stage 'payload.json') -CatalogFilePath $catalog -CatalogVersion 2
    $null = Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $catalog -Certificate $Certificate -HashAlgorithm SHA256
    SealPayload $catalog $false
}
function NativePayload([string]$name, [bool]$accepted, [hashtable]$chosen=$Selection, [string]$root=$stage, [string]$mode='check') {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $script:probe
    $start.Arguments = '"{0}" {1} {2} {3} {4} {5} {6} {7}' -f $root,$chosen.ExpectedVersion,$chosen.ExpectedArchitecture,$chosen.ExpectedCompatibilitySha256,$chosen.ExpectedArchiveSha256,$chosen.ExpectedArchiveBytes,$chosen.AllowedSignerSha256[0],$mode
    $start.UseShellExecute=$false; $start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true; $start.RedirectStandardError=$true
    $nativeProcess = [Diagnostics.Process]::Start($start)
    try {
        $output=$nativeProcess.StandardOutput.ReadToEndAsync(); $errors=$nativeProcess.StandardError.ReadToEndAsync()
        if (-not $nativeProcess.WaitForExit(30000) -or -not $output.Wait(1000) -or -not $errors.Wait(1000)) {throw 'Native payload fixture deadline.'}
        $code=$nativeProcess.ExitCode
        $expected = if ($accepted) {0} else {75}
        if ($code -ne $expected) {throw ('Native payload '+$name+' exit='+$code+': '+$output.Result+$errors.Result)}
    } finally {
        if (-not $nativeProcess.HasExited) {$nativeProcess.Kill(); $null=$nativeProcess.WaitForExit(5000)}
        $nativeProcess.Dispose()
    }
    $checks.Add($name); Write-Host ('native-payload-'+$name)
}
try {
    SealPayload $stage $true
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $vs) {throw 'Native compiler is unavailable.'}
    $developer = Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
    $custody = (Resolve-Path './tools/web_shell/windows/custody').Path
    $installation = (Resolve-Path './tools/web_shell/windows/installation').Path
    $source = Join-Path $PSScriptRoot 'payload_probe.c'
    $script:probe = Join-Path $work 'PayloadProbe.exe'
    $build = Join-Path $work 'build.cmd'
    [IO.File]::WriteAllText($build,(@('@echo off',('call "{0}" -no_logo -arch=amd64 -host_arch=amd64' -f $developer),
        'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /DBRANESPACE_PAYLOAD_TRACE /I"{0}" /I"{1}" "{1}\payload.c" "{0}\application_files.c" "{2}" advapi32.lib bcrypt.lib crypt32.lib wintrust.lib /Fe:"{3}" /Fo:"{4}\\"' -f $custody,$installation,$source,$probe,$work),
        'exit /b %errorlevel%') -join "`r`n"),[Text.ASCIIEncoding]::new())
    & $env:ComSpec /d /c $build
    if ($LASTEXITCODE -ne 0) {throw 'Native payload compilation failed.'}
    ResetPayload
    NativePayload 'signed-catalog-and-complete-payload' $true
    NativePayload 'duplicate-pins-refused' $false $Selection $stage 'duplicate-pins'
    $changed = $Selection.Clone(); $changed.AllowedSignerSha256=@('b'*64)
    NativePayload 'wrong-publisher-refused' $false $changed
    $changed = $Selection.Clone(); $changed.ExpectedCompatibilitySha256='b'*64
    NativePayload 'different-release-refused' $false $changed
    Remove-Item -LiteralPath (Join-Path $stage 'payload.cat') -Force
    $null=Microsoft.PowerShell.Security\New-FileCatalog -Path (Join-Path $stage 'payload.json') -CatalogFilePath (Join-Path $stage 'payload.cat') -CatalogVersion 2
    SealPayload (Join-Path $stage 'payload.cat') $false
    NativePayload 'unsigned-catalog-refused' $false
    ResetPayload
    $manifest = Join-Path $stage 'payload.json'
    $utf8 = [Text.UTF8Encoding]::new($false)
    $canonical = [IO.File]::ReadAllText($manifest,$utf8)
    foreach ($invalid in @($canonical.Replace('branespace.windows_download.v1','branespaceXwindows_downloadXv1'),
        $canonical.Replace('"version":"0.1.0rc1",','"version":"0.1.0rc1","version":"0.1.0rc1",'),
        $canonical.Replace('}',',"extra":true}'))) {
        [IO.File]::WriteAllText($manifest,$invalid,$utf8); SignPayloadManifest
        NativePayload 'signed-invalid-manifest-refused' $false
    }
    ResetPayload
    Copy-Item -LiteralPath $probe -Destination (Join-Path $stage 'BranespaceInstaller.exe') -Force
    SealPayload (Join-Path $stage 'BranespaceInstaller.exe') $false
    $unsigned = [IO.File]::ReadAllText($manifest,$utf8) | ConvertFrom-Json
    $unsigned.installer_sha256=(Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath (Join-Path $stage 'BranespaceInstaller.exe') -Algorithm SHA256).Hash.ToLowerInvariant()
    $unsigned.installer_bytes=(Get-Item -LiteralPath (Join-Path $stage 'BranespaceInstaller.exe')).Length
    [IO.File]::WriteAllText($manifest,($unsigned | ConvertTo-Json -Compress)+"`n",$utf8)
    SignPayloadManifest
    NativePayload 'signed-manifest-cannot-authorize-unsigned-installer' $false
    ResetPayload
    $extra=Join-Path $stage 'extra.txt'; [IO.File]::WriteAllText($extra,'extra member',$utf8)
    Remove-Item -LiteralPath (Join-Path $stage 'payload.cat') -Force
    $null=Microsoft.PowerShell.Security\New-FileCatalog -Path @($manifest,$extra) -CatalogFilePath (Join-Path $stage 'payload.cat') -CatalogVersion 2
    $null=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath (Join-Path $stage 'payload.cat') -Certificate $Certificate -HashAlgorithm SHA256
    SealPayload (Join-Path $stage 'payload.cat') $false
    NativePayload 'extra-catalog-member-refused' $false
    Remove-Item -LiteralPath $extra
    ResetPayload
    [IO.File]::WriteAllText($manifest,"{}\n",$utf8)
    NativePayload 'changed-manifest-refused' $false
    ResetPayload
    [IO.File]::WriteAllBytes((Join-Path $stage 'application.zip'),[byte[]](1,2,3))
    NativePayload 'changed-archive-refused' $false
    ResetPayload
    $installer = Join-Path $stage 'BranespaceInstaller.exe'
    $bytes = [IO.File]::ReadAllBytes($installer); $pe=[BitConverter]::ToInt32($bytes,0x3c)
    $bytes[$pe+24+64] = $bytes[$pe+24+64] -bxor 1
    [IO.File]::WriteAllBytes($installer,$bytes)
    if ((Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $installer).Status -ne 'Valid') {throw 'Checksum fixture lost its signature.'}
    NativePayload 'signature-excluded-byte-change-refused' $false
    ResetPayload
    Set-Content -LiteralPath (Join-Path $stage 'application.zip') -Stream extra -Value 'fixture' -Encoding UTF8 -NoNewline
    NativePayload 'named-stream-refused' $false
    Remove-Item -LiteralPath (Join-Path $stage 'application.zip') -Stream extra
    $link=Join-Path $stage 'manifest-link'
    $null=New-Item -ItemType HardLink -Path $link -Value $manifest
    NativePayload 'hard-link-refused' $false
    Remove-Item -LiteralPath $link
    $junction=Join-Path $stage 'junction'
    $null=New-Item -ItemType Junction -Path $junction -Value $stage
    try {NativePayload 'reparse-ancestor-refused' $false $Selection $junction}
    finally {[IO.Directory]::Delete($junction)}
    $acl=[IO.File]::GetAccessControl($manifest)
    $rule=New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-545')),[Security.AccessControl.FileSystemRights]::Write,[Security.AccessControl.AccessControlType]::Allow)
    $null=$acl.AddAccessRule($rule); [IO.File]::SetAccessControl($manifest,$acl)
    NativePayload 'ordinary-write-access-refused' $false
    SealPayload $manifest $false
    $start=New-Object Diagnostics.ProcessStartInfo
    $start.FileName=$probe
    $start.Arguments='"{0}" {1} {2} {3} {4} {5} {6} hold' -f $stage,$Selection.ExpectedVersion,$Selection.ExpectedArchitecture,$Selection.ExpectedCompatibilitySha256,$Selection.ExpectedArchiveSha256,$Selection.ExpectedArchiveBytes,$Selection.AllowedSignerSha256[0]
    $start.UseShellExecute=$false; $start.CreateNoWindow=$true
    $start.RedirectStandardInput=$true; $start.RedirectStandardOutput=$true; $start.RedirectStandardError=$true
    # .NET Framework creates an AutoFlush StreamWriter from Console.InputEncoding
    # at Process.Start, so a BOM may be emitted before BaseStream is accessed.
    $priorInputEncoding=[Console]::InputEncoding
    try {
        [Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
        $child=[Diagnostics.Process]::Start($start)
    } finally {[Console]::InputEncoding=$priorInputEncoding}
    if ($child.StandardInput.Encoding.GetPreamble().Length -ne 0) {throw 'Fixture pipe encoding contains a preamble.'}
    $errors=$child.StandardError.ReadToEndAsync()
    $ready=$child.StandardOutput.ReadLineAsync()
    if (-not $ready.Wait(30000) -or $ready.Result -cne 'verified-held-payload') {throw 'Native held-payload verification failed.'}
    foreach ($name in $files) {
        $path=Join-Path $stage $name
        foreach ($operation in @('write','delete')) {
            $blocked=$false
            try {if ($operation -ceq 'write') {[IO.File]::WriteAllBytes($path,[byte[]](1))} else {[IO.File]::Delete($path)}} catch [IO.IOException] {$blocked=$true}
            if (-not $blocked) {throw 'Verified payload custody did not prevent modification.'}
        }
    }
    # Match the fixture's byte protocol without StreamWriter encoding/BOM state.
    $release=[Text.Encoding]::ASCII.GetBytes("release`n")
    $child.StandardInput.BaseStream.Write($release,0,$release.Length); $child.StandardInput.BaseStream.Flush()
    if (-not $child.WaitForExit(10000) -or -not $errors.Wait(1000)) {throw 'Native custody settlement deadline.'}
    $settled=$child.StandardOutput.ReadToEnd().Trim()
    if ($child.ExitCode -ne 0 -or $settled -cne 'verified-released-payload') {
        throw ('Native custody did not settle: exit='+$child.ExitCode+' output='+$settled+' diagnostics='+$errors.Result)
    }
    $child.Dispose(); $child=$null
    $checks.Add('held-inputs-prevent-write-and-delete'); Write-Host 'native-payload-held-inputs-prevent-write-and-delete'
    ResetPayload
    NativePayload 'released-custody-allows-fresh-verification' $true
    Write-Host (([ordered]@{qualified=$false;payload_executed=$false;instance_opened=$false;passed=$true;checks=@($checks)}) | ConvertTo-Json -Depth 4)
} finally {
    if ($null -ne $child) {
        if (-not $child.HasExited) {$child.Kill(); $null=$child.WaitForExit(5000)}
        $child.Dispose()
    }
    if ([IO.Directory]::Exists($stage)) {Remove-Item -LiteralPath $stage -Recurse -Force}
}
