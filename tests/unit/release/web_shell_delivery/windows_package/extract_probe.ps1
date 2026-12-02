#Requires -Version 5.1
param([string]$Directory,[hashtable]$Selection,
      [Security.Cryptography.X509Certificates.X509Certificate2]$Certificate, [switch]$PublishedHotfix, [switch]$SlowWorker,
      [string]$SignedRecoveryScript)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1' -or
    $env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {throw 'Disposable Windows CI only.'}
$work=Join-Path $env:RUNNER_TEMP ('brane-extract-'+[Guid]::NewGuid().ToString('N'))
$stage=Join-Path $env:ProgramFiles ('BranespaceExtractRnD-'+[Guid]::NewGuid().ToString('N'))
$commandRoot=$stage+'-command'
$null=New-Item -ItemType Directory -Path $work,$stage,$commandRoot
$utf8=[Text.UTF8Encoding]::new($false)
$checks=[Collections.Generic.List[string]]::new()
$Selection=$Selection.Clone()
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
                if ($item.ContainsKey('file')) {
                    $source=[IO.File]::OpenRead($item.file)
                    try {$source.CopyTo($output,65536)} finally {$source.Dispose()}
                } elseif ($item.ContainsKey('data')) {$output.Write($item.data,0,$item.data.Length)}
                else {
                    $remaining=[long]$item.bytes
                    while ($remaining -gt 0) {$size=[int][Math]::Min($remaining,$buffer.Length);$output.Write($buffer,0,$size);$remaining-=$size}
                }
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
function StartExtract([string]$destination,[string]$mode,[bool]$interactive=$false) {
    $start=[Diagnostics.ProcessStartInfo]::new();$start.FileName=$script:probe
    $start.Arguments='"{0}" {1} {2} {3} {4} {5} {6} "{7}"' -f $stage,$chosen.ExpectedVersion,$chosen.ExpectedArchitecture,$chosen.ExpectedCompatibilitySha256,$chosen.ExpectedArchiveSha256,$chosen.ExpectedArchiveBytes,$chosen.AllowedSignerSha256[0],$destination
    if ($mode) {$start.Arguments+=' '+$mode}
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $start.RedirectStandardInput=$interactive
    $prior=[Console]::InputEncoding
    try {
        [Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
        return [Diagnostics.Process]::Start($start)
    } finally {[Console]::InputEncoding=$prior}
}
function Extract([string]$name,[int]$expected,[string]$destination,[string]$mode='') {
    $process=StartExtract $destination $mode
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(40000) -or -not $output.Wait(1000) -or -not $errors.Wait(1000)) {throw 'Extraction fixture deadline.'}
        if ($process.ExitCode -ne $expected -or $output.Result -notmatch 'authenticated-payload') {
            throw ('Extraction '+$name+' exit='+$process.ExitCode+' output='+$output.Result+' diagnostics='+$errors.Result)
        }
    } finally {if (-not $process.HasExited) {$process.Kill();$null=$process.WaitForExit(5000)};$process.Dispose()}
    $checks.Add($name);Write-Host ('native-extraction-'+$name)
}
function Installer([string]$name,[string[]]$arguments,[int]$expected,[string]$message) {
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=Join-Path $stage 'BranespaceInstaller.exe'
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(60000) -or -not $output.Wait(1000) -or -not $errors.Wait(1000)) {throw 'Data-free installer command deadline.'}
        [IO.File]::WriteAllText((Join-Path $work ($name+'.log')),$output.Result+$errors.Result,$utf8)
        if ($process.ExitCode -ne $expected -or ($message -and -not ($output.Result+$errors.Result).Contains($message))) {
            throw ('Installer '+$name+' exit='+$process.ExitCode+' output='+$output.Result+' diagnostics='+$errors.Result)
        }
    } finally {
        # These cases have an empty inventory and create no instance/task/database.
        if (-not $process.HasExited) {$process.Kill();$null=$process.WaitForExit(5000)}
        $process.Dispose()
    }
    $checks.Add($name);Write-Host ('native-installer-'+$name)
}
try {
    Add-Type -AssemblyName System.IO.Compression
    Seal $stage $true;Seal $commandRoot $true
    if ($PublishedHotfix) {
        foreach ($name in @('payload.json','payload.cat','BranespaceInstaller.exe','application.zip')) {
            $inputFile = [IO.File]::OpenRead((Join-Path $Directory $name))
            try {
                $outputFile = [IO.File]::Open((Join-Path $stage $name), [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
                try { $inputFile.CopyTo($outputFile); $outputFile.Flush($true) } finally { $outputFile.Dispose() }
            } finally { $inputFile.Dispose() }
            Seal (Join-Path $stage $name) $false
        }
    } else {
        Copy-Item -LiteralPath (Join-Path $Directory 'BranespaceInstaller.exe') -Destination $stage
        Seal (Join-Path $stage 'BranespaceInstaller.exe') $false
    }
    $vswhere=Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if ($LASTEXITCODE -ne 0 -or -not $vs) {throw 'Compiler unavailable.'}
    $developer=Join-Path $vs 'Common7\Tools\VsDevCmd.bat'
    $custody=(Resolve-Path './tools/web_shell/windows/custody').Path
    $installation=(Resolve-Path './tools/web_shell/windows/installation').Path
    $launchers=(Resolve-Path './tools/web_shell/windows/launchers').Path
    $source=Join-Path $PSScriptRoot 'extract_probe.c';$script:probe=Join-Path $work 'ExtractProbe.exe'
    $resourceDirectory = $installation
    if ($SlowWorker -and $PublishedHotfix) {
        # Only the disposable probe is delayed. Build the actual installer below
        # from unmodified release sources. Never sign or distribute this probe.
        $resourceDirectory = Join-Path $work 'slow-resource'
        $null = [IO.Directory]::CreateDirectory($resourceDirectory)
        $timedScript = Join-Path $resourceDirectory 'extract.ps1'
        $original = [IO.File]::ReadAllText((Join-Path $installation 'extract.ps1'))
        $wait = '[Threading.Thread]::Sleep(125000)'
        if ($SignedRecoveryScript) {
            # Delay only the second, inert copy of this update. The original signed
            # installer and the eventual explicit repair retain their original bytes.
            $wait = 'if ($env:BRANESPACE_EXTRACT_ROOT -match "\.branespace-next\.") {[Threading.Thread]::Sleep(125000)}'
        }
        [IO.File]::WriteAllText($timedScript, $wait + "`n" + $original, $utf8)
        $resource = '170 RCDATA "' + $timedScript.Replace('\','/') + '"'
        [IO.File]::WriteAllText((Join-Path $resourceDirectory 'extract.rc'), $resource + "`r`n", [Text.ASCIIEncoding]::new())
    }
    $build=Join-Path $work 'build.cmd'
    [IO.File]::WriteAllText($build,(@('@echo off',('call "{0}" -no_logo -arch=amd64 -host_arch=amd64' -f $developer),'if errorlevel 1 exit /b %errorlevel%',
        ('rc /nologo /I"{0}" /fo"{1}\extract.res" "{0}\extract.rc"' -f $resourceDirectory,$work),'if errorlevel 1 exit /b %errorlevel%',
        ('cl /nologo /std:c11 /W4 /WX /DUNICODE /D_UNICODE /DBRANESPACE_WINDOWS_INSTALLER /DBRANESPACE_EXTRACT_TRACE /DBRANESPACE_PAYLOAD_TRACE /DBRANESPACE_CANDIDATE_TRACE /I"{0}" /I"{1}" /I"{2}" "{1}\extract.c" "{1}\candidate.c" "{1}\payload.c" "{0}\application_files.c" "{0}\application_lease.c" "{0}\application_recovery.c" "{0}\consumer_registry.c" "{0}\consumer_record.c" "{0}\owner_channel.c" "{1}\owner_launch.c" "{1}\owner_inspection.c" "{1}\owner_preparation.c" "{1}\owner_group.c" "{3}" "{4}\extract.res" advapi32.lib bcrypt.lib crypt32.lib wintrust.lib ole32.lib oleaut32.lib taskschd.lib uuid.lib /Fe:"{5}" /Fo:"{4}\\"' -f $custody,$installation,$launchers,$source,$work,$probe),'exit /b %errorlevel%') -join "`r`n"),[Text.ASCIIEncoding]::new())
    & $env:ComSpec /d /c $build
    if ($LASTEXITCODE -ne 0) {throw 'Extraction compilation failed.'}
    if ($PublishedHotfix) {
        if ($SignedRecoveryScript) {
            & (Join-Path $PSScriptRoot 'published_reservation_rehearsal.ps1') -Probe $probe -CurrentPayload $stage -Bootstrap $SignedRecoveryScript
            return
        }
        $actualBuild = & ./tools/web_shell/windows/preparation/installer.ps1 -OutputDirectory (Join-Path $work 'actual-installer')
        if (!(Test-Path -LiteralPath $actualBuild.executable -PathType Leaf)) {throw 'The actual installer failed to compile.'}
        $chosen = $Selection
        $destination = Join-Path $commandRoot 'Branespace'
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $process = StartExtract $destination 'initial'
        try {
            $output = $process.StandardOutput.ReadToEndAsync()
            $errors = $process.StandardError.ReadToEndAsync()
            if (!$process.WaitForExit(430000) -or !$output.Wait(2000) -or !$errors.Wait(2000)) {throw 'Published first-install observation expired.'}
            $seconds = [int]$timer.Elapsed.TotalSeconds
            Write-Host ('Full-payload first install took ' + $seconds + ' seconds. ' + $output.Result + $errors.Result)
            if ($SlowWorker -and $seconds -lt 125) {throw 'The controlled slow extraction did not cross the old deadline.'}
            if ($process.ExitCode -ne 0 -or $output.Result -notmatch 'authenticated-payload' -or
                $output.Result -notmatch 'extraction-result=0') {throw 'Full-payload first installation failed.'}
        } finally { $process.Dispose() }
        $id = 'de584783-0a80-4ac6-862f-dd6c9bd5825b'
        $receipt = $destination + '.branespace-installed.' + $id
        $expectedReceipt = "branespace.windows_initial_install.v1`n$id`n$($chosen.ExpectedArchiveSha256)`n"
        $wheel = Join-Path $destination 'release\core.whl'
        if ([IO.File]::ReadAllText($receipt) -cne $expectedReceipt -or
            (Test-Path -LiteralPath (Join-Path $commandRoot '.Branespace.branespace-update-pending')) -or
            (Get-FileHash -LiteralPath $wheel).Hash -ine 'bcd4d375a2eb971743487607b37b2ba9bce1947e8ec3eaf8781ad182f44d7f0f') {
            throw 'Full-payload first-install receipt, hold or Core digest differs.'
        }
        Write-Host 'Native first install completed with the public Core hash, original signed catalog and pinned publisher. Receipt verified, inventory empty and pending hold cleared.'
        return
    }
    $installerBuild=Join-Path $work 'installer-build'
    $null=& ./tools/web_shell/windows/preparation/installer.ps1 -OutputDirectory $installerBuild
    Copy-Item -LiteralPath (Join-Path $installerBuild 'BranespaceInstaller.exe') -Destination (Join-Path $stage 'BranespaceInstaller.exe') -Force
    $signature=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath (Join-Path $stage 'BranespaceInstaller.exe') -Certificate $Certificate -HashAlgorithm SHA256
    if ($signature.Status -ne 'Valid') {throw 'Product installer fixture signature failed.'}
    Seal (Join-Path $stage 'BranespaceInstaller.exe') $false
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
    # Inert PE files exercise native admission only, never runtime qualification.
    $compatibility=$utf8.GetBytes("Disposable candidate compatibility bytes`n")
    $hash=[Security.Cryptography.SHA256]::Create()
    try {$Selection.ExpectedCompatibilitySha256=[BitConverter]::ToString($hash.ComputeHash($compatibility)).Replace('-','').ToLowerInvariant()}
    finally {$hash.Dispose()}
    $signed=Join-Path $stage 'BranespaceInstaller.exe'
    $candidateInputs=@(@{name='bin/Branespace.exe';file=$signed},@{name='bin/BranespaceService.exe';file=$signed},
        @{name='runtime/python.exe';file=$signed},@{name='release/shell-compatibility.json';data=$compatibility})
    Inputs $candidateInputs
    $admitted=Join-Path $stage 'candidate-valid'
    Extract 'candidate-signatures-and-selected-compatibility' 0 $admitted 'candidate'
    Extract 'candidate-existing-output-not-readmitted' 75 $admitted 'candidate'
    # First installation uses the same verified payload, with no Python/task or
    # private-data substitutions. Only the executable/compatibility contents are
    # inert signed fixtures. Public receipts and inventory are observed directly.
    $initialId='de584783-0a80-4ac6-862f-dd6c9bd5825b'
    $initial=Join-Path $stage 'initial-valid'
    $initialIntent="branespace.windows_initial_install.v1`n$initialId`n$($chosen.ExpectedArchiveSha256)`n"
    Extract 'initial-publishes-authenticated-app-and-empty-inventory' 0 $initial 'initial'
    $receipt=$initial+'.branespace-installed.'+$initialId
    $registry=Join-Path $stage '.initial-valid.branespace-consumers'
    if ([IO.File]::Exists((Join-Path $stage '.initial-valid.branespace-update-pending')) -or
        [IO.File]::ReadAllText($receipt,$utf8) -cne $initialIntent -or
        [IO.Directory]::GetFileSystemEntries($registry).Length -ne 1 -or
        [IO.File]::ReadAllText((Join-Path $registry 'registry.lock')) -cne '1') {throw 'Initial publication state differs.'}
    foreach ($item in $candidateInputs) {
        if ($item.ContainsKey('file') -and (Get-FileHash -LiteralPath (Join-Path $initial $item.name)).Hash -cne
            (Get-FileHash -LiteralPath $item.file).Hash) {throw 'Published first-install bytes differ.'}
    }
    Extract 'initial-existing-application-refused' 71 $initial 'initial'
    if ([IO.File]::ReadAllText($receipt,$utf8) -cne $initialIntent -or
        [IO.File]::Exists((Join-Path $stage '.initial-valid.branespace-update-pending'))) {throw 'Existing installation changed.'}
    $badId=Join-Path $stage 'initial-invalid-id'
    Extract 'initial-invalid-id-has-no-effects' 71 $badId 'initial-bad-id'
    if (@(Get-ChildItem -LiteralPath $stage -Force | Where-Object {$_.Name -like '*initial-invalid-id*'}).Count) {throw 'Invalid request changed files.'}
    $interrupted=Join-Path $stage 'initial-interrupted'
    Extract 'initial-incomplete-operation-cannot-complete' 0 $interrupted 'initial-interrupt'
    $pending=Join-Path $stage '.initial-interrupted.branespace-update-pending'
    if ([IO.Directory]::Exists($interrupted) -or [IO.File]::ReadAllText($pending,$utf8) -cne $initialIntent) {throw 'Interrupted initial state differs.'}
    Extract 'initial-interruption-not-retried' 76 $interrupted 'initial'
    if ([IO.Directory]::Exists($interrupted) -or [IO.File]::ReadAllText($pending,$utf8) -cne $initialIntent) {throw 'Interrupted state changed.'}
    $prior=Join-Path $stage 'initial-prior-inventory'
    Extract 'initial-orphan-inventory-fixture' 0 $prior 'initial-inventory'
    $priorInventory=Join-Path $stage '.initial-prior-inventory.branespace-consumers'
    $sentinel=Join-Path $priorInventory 'retained.txt'
    [IO.File]::WriteAllText($sentinel,'prior inventory evidence',$utf8);Seal $sentinel $false
    Extract 'initial-existing-inventory-not-adopted' 76 $prior 'initial'
    if ([IO.Directory]::Exists($prior) -or [IO.File]::ReadAllText($sentinel,$utf8) -cne 'prior inventory evidence' -or
        [IO.Directory]::GetFileSystemEntries($priorInventory).Length -ne 2) {throw 'Prior inventory changed.'}
    $collision=Join-Path $stage 'initial-prior-receipt'
    $priorReceipt=$collision+'.branespace-installed.'+$initialId
    [IO.File]::WriteAllText($priorReceipt,'prior completion evidence',$utf8);Seal $priorReceipt $false
    Extract 'initial-receipt-never-overwritten' 76 $collision 'initial'
    if ([IO.File]::ReadAllText($priorReceipt,$utf8) -cne 'prior completion evidence' -or
        [IO.File]::ReadAllText((Join-Path $stage '.initial-prior-receipt.branespace-update-pending'),$utf8) -cne $initialIntent) {throw 'Prior receipt or uncertain hold changed.'}
    # Exercise the shipped command and build, not a probe which duplicates its
    # orchestration. Payload files are signed fixtures; no candidate is executed.
    $commandApp=Join-Path $commandRoot 'Branespace'
    $commandId=[guid]::NewGuid().ToString()
    $coordinates=@($chosen.ExpectedVersion,$chosen.ExpectedArchitecture,$chosen.ExpectedCompatibilitySha256,
        $chosen.ExpectedArchiveSha256,[string]$chosen.ExpectedArchiveBytes,$chosen.AllowedSignerSha256[0])
    Installer 'first-installation-command' (@('install',$commandApp,$commandId)+$coordinates) 0 'installation-complete'
    $commandReceipt=$commandApp+'.branespace-installed.'+$commandId
    $commandIntent="branespace.windows_initial_install.v1`n$commandId`n$($chosen.ExpectedArchiveSha256)`n"
    if ([IO.File]::ReadAllText($commandReceipt,$utf8) -cne $commandIntent -or
        [IO.Directory]::GetFileSystemEntries((Join-Path $commandRoot '.Branespace.branespace-consumers')).Length -ne 1) {throw 'Command first-installation state differs.'}
    Installer 'existing-first-installation-refused' (@('install',$commandApp,$commandId)+$coordinates) 65 'expected installed/absent state'
    $busyId=[guid]::NewGuid().ToString()
    $lockPath=Join-Path $commandRoot '.Branespace.branespace-consumers\registry.lock'
    $lockStream=[IO.File]::Open($lockPath,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        $lockStream.Lock(0,1)
        Installer 'busy-inventory-reports-lock' (@('update',$commandApp,$busyId)+$coordinates) 75 'phase=inventory. Another operation holds the workspace registration lock.'
    } finally {$lockStream.Dispose()}
    if ([IO.File]::ReadAllText($commandReceipt,$utf8) -cne $commandIntent -or
        [IO.Directory]::Exists($commandApp+'.branespace-worker.'+$busyId) -or
        [IO.File]::Exists((Join-Path $commandRoot '.Branespace.branespace-update-pending'))) {throw 'Busy inventory changed the installation.'}
    Installer 'repair-installed-without-reservation' (@('repair',$commandApp,$commandId)+$coordinates) 75 'phase=inventory. The installer could not confirm the expected pending-update state.'
    $commandNext=[guid]::NewGuid().ToString()
    Installer 'empty-inventory-update-command' (@('update',$commandApp,$commandNext)+$coordinates) 0 'update-complete'
    if (-not [IO.File]::Exists($commandApp+'.branespace-completed.'+$commandNext) -or
        -not [IO.Directory]::Exists($commandApp+'.branespace-previous.'+$commandNext) -or
        [IO.File]::Exists((Join-Path $commandRoot '.Branespace.branespace-update-pending'))) {throw 'Command update state differs.'}
    foreach ($item in $candidateInputs) {
        if ($item.ContainsKey('file') -and (Get-FileHash -LiteralPath (Join-Path $commandApp $item.name)).Hash -cne
            (Get-FileHash -LiteralPath $item.file).Hash) {throw 'Command-published bytes differ.'}
    }
    Extract 'retain-an-earlier-update' 0 $commandApp 'update-interrupt'
    $pendingUpdate=Join-Path $commandRoot '.Branespace.branespace-update-pending'
    $beforePending=(Get-FileHash -LiteralPath $pendingUpdate).Hash
    Installer 'update-reports-prior-pending-record' (@('update',$commandApp,[guid]::NewGuid().ToString())+$coordinates) 75 'phase=inventory. An earlier package operation has a pending record.'
    if ((Get-FileHash -LiteralPath $pendingUpdate).Hash -cne $beforePending) {throw 'Inventory refusal changed the earlier pending record.'}
    $invalid=Join-Path $commandRoot 'Invalid'
    Installer 'invalid-command-no-effects' (@('unknown',$invalid,$commandId)+$coordinates) 64 'Usage:'
    Installer 'repair-without-reservation-refused' (@('repair',$invalid,$commandId)+$coordinates) 75 'phase=inventory. The installer could not open or verify the workspace registration inventory.'
    Installer 'invalid-id-no-effects' (@('install',$invalid,'../invalid')+$coordinates) 64 'Usage:'
    $overflow=$coordinates.Clone();$overflow[4]='9223372036854775808'
    Installer 'overflowing-size-no-effects' (@('install',$invalid,$commandId)+$overflow) 64 'Usage:'
    Installer 'duplicate-signer-no-effects' (@('install',$invalid,$commandId)+$coordinates+@($coordinates[5])) 64 'Usage:'
    $untrusted=$coordinates.Clone();$untrusted[5]='0'*64
    Installer 'untrusted-payload-no-effects' (@('install',$invalid,$commandId)+$untrusted) 65 'could not be authenticated'
    if (@(Get-ChildItem -LiteralPath $commandRoot -Force | Where-Object {$_.Name -like '*Invalid*'}).Count) {throw 'Rejected command changed its target.'}
    $heldInitial=Join-Path $commandRoot 'Interrupted'
    Extract 'command-interruption-fixture' 0 $heldInitial 'initial-interrupt'
    $heldMarker=Join-Path $commandRoot '.Interrupted.branespace-update-pending'
    $heldBytes=[IO.File]::ReadAllText($heldMarker,$utf8)
    Installer 'interrupted-first-installation-not-retried' (@('install',$heldInitial,$initialId)+$coordinates) 75 'phase=initial-installation'
    if ([IO.Directory]::Exists($heldInitial) -or [IO.File]::ReadAllText($heldMarker,$utf8) -cne $heldBytes) {throw 'Command replayed or cleared interrupted installation.'}
    & (Join-Path $PSScriptRoot '../windows_bootstrap/bootstrap_probe.ps1') -Directory $stage -Selection $chosen -PublicationProbe $script:probe
    & (Join-Path $PSScriptRoot '../windows_bootstrap/update_probe.ps1') -Directory $stage -Selection $chosen -Certificate $Certificate
    Extract 'update-staging-cannot-use-initial-completion' 0 (Join-Path $stage 'initial-wrong-operation') 'initial-stage'
    if (-not [IO.File]::Exists((Join-Path $stage '.initial-wrong-operation.branespace-update-pending')) -or
        [IO.File]::Exists((Join-Path $stage ('initial-wrong-operation.branespace-installed.'+$initialId)))) {throw 'Wrong operation cleared its hold.'}
    $heldPath=Join-Path $stage 'candidate-held'
    $held=StartExtract $heldPath 'candidate-hold' $true
    $errors=$held.StandardError.ReadToEndAsync()
    try {
        foreach ($expected in @('authenticated-payload','candidate-ready')) {
            $line=$held.StandardOutput.ReadLineAsync()
            if (-not $line.Wait(40000) -or $line.Result -cne $expected) {throw 'Candidate hold did not become ready.'}
        }
        foreach ($name in @('bin/Branespace.exe','bin/BranespaceService.exe','runtime/python.exe','release/shell-compatibility.json')) {
            $path=Join-Path $heldPath $name
            $blocked=$false
            try {$stream=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::Read);$stream.Dispose()}
            catch [IO.IOException] {$blocked=$true}
            if (-not $blocked) {throw 'Candidate input was writable while admitted.'}
            $blocked=$false
            try {[IO.File]::Move($path,$path+'.moved')} catch [IO.IOException] {$blocked=$true}
            if (-not $blocked) {throw 'Candidate input was replaceable while admitted.'}
        }
        $release=[Text.Encoding]::ASCII.GetBytes("release`n")
        $held.StandardInput.BaseStream.Write($release,0,$release.Length);$held.StandardInput.BaseStream.Flush()
        if (-not $held.WaitForExit(10000) -or -not $errors.Wait(1000) -or $held.ExitCode -ne 0) {throw 'Candidate release did not settle.'}
        $stream=[IO.File]::Open((Join-Path $heldPath 'runtime/python.exe'),[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
        $stream.Dispose()
        $checks.Add('candidate-inputs-held-until-explicit-release')
        Write-Host 'native-extraction-candidate-inputs-held-until-explicit-release'
    } finally {
        if (-not $held.HasExited) {$held.Kill();$null=$held.WaitForExit(5000)}
        if ($errors.IsCompleted -and $errors.Result) {Write-Host $errors.Result}
        $held.Dispose()
    }
    $wrong=$candidateInputs.Clone();$wrong[3]=@{name='release/shell-compatibility.json';data=$utf8.GetBytes('different')}
    Inputs $wrong
    Extract 'candidate-different-compatibility-refused' 75 (Join-Path $stage 'candidate-compatibility') 'candidate'
    foreach ($index in @(0,1)) {
        $wrong=$candidateInputs.Clone();$wrong[$index]=@{name=$candidateInputs[$index].name;file=$probe}
        Inputs $wrong
        Extract ('candidate-unsigned-entry-'+$index+'-refused') 75 (Join-Path $stage ('candidate-unsigned-'+$index)) 'candidate'
    }
    $wrong=$candidateInputs.Clone();$wrong[2]=@{name='runtime/python.exe';bytes=64}
    Inputs $wrong
    Extract 'candidate-nonexecutable-runtime-refused' 75 (Join-Path $stage 'candidate-runtime') 'candidate'
    Inputs @($candidateInputs[0],$candidateInputs[2],$candidateInputs[3])
    Extract 'candidate-missing-service-entry-refused' 75 (Join-Path $stage 'candidate-missing') 'candidate'
    Extract 'initial-incomplete-payload-retains-startup-hold' 76 (Join-Path $stage 'initial-incomplete') 'initial'
    if (-not [IO.File]::Exists((Join-Path $stage '.initial-incomplete.branespace-update-pending')) -or
        [IO.File]::Exists((Join-Path $stage ('initial-incomplete.branespace-installed.'+$initialId)))) {throw 'Incomplete initial app was completed.'}
    $foreign=$null;$trust=[Security.Cryptography.X509Certificates.X509Store]::new('Root','LocalMachine')
    $trust.Open('ReadWrite')
    try {
        $foreign=New-SelfSignedCertificate -Type CodeSigningCert -Subject ('CN=Foreign disposable '+[Guid]::NewGuid()) -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
        $trust.Add($foreign)
        $foreignEntry=Join-Path $work 'foreign.exe';Copy-Item -LiteralPath $probe -Destination $foreignEntry
        $null=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $foreignEntry -Certificate $foreign -HashAlgorithm SHA256
        if ((Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $foreignEntry).Status -ne 'Valid') {throw 'Foreign fixture trust failed.'}
        $wrong=$candidateInputs.Clone();$wrong[0]=@{name='bin/Branespace.exe';file=$foreignEntry}
        Inputs $wrong
        Extract 'candidate-trusted-but-unpinned-entry-refused' 75 (Join-Path $stage 'candidate-foreign') 'candidate'
    } finally {
        if ($null -ne $foreign) {$trust.Remove($foreign);Remove-Item -LiteralPath ('Cert:\CurrentUser\My\'+$foreign.Thumbprint) -Force;$foreign.Dispose()}
        $trust.Close()
    }
    $fixture=Join-Path $work 'x86.cs';$x86=Join-Path $work 'x86.exe'
    [IO.File]::WriteAllText($fixture,'public class Inert { public static int Main() { return 91; } }',$utf8)
    $compiler=Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
    & $compiler /nologo /target:exe /platform:x86 "/out:$x86" $fixture
    if ($LASTEXITCODE -ne 0) {throw 'x86 fixture compilation failed.'}
    $null=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $x86 -Certificate $Certificate -HashAlgorithm SHA256
    $wrong=$candidateInputs.Clone();$wrong[0]=@{name='bin/Branespace.exe';file=$x86}
    Inputs $wrong
    Extract 'candidate-signed-wrong-architecture-refused' 75 (Join-Path $stage 'candidate-x86') 'candidate'
    Write-Host (([ordered]@{qualified=$false;candidate_entry_executed=$false;native_installer_executed=$true;instance_opened=$false;passed=$true;checks=@($checks)})|ConvertTo-Json -Depth 4)
} finally {
    if (!$PublishedHotfix) {
        if ([IO.Directory]::Exists($stage)) {Remove-Item -LiteralPath $stage -Recurse -Force}
        if ([IO.Directory]::Exists($commandRoot)) {Remove-Item -LiteralPath $commandRoot -Recurse -Force}
    }
}
