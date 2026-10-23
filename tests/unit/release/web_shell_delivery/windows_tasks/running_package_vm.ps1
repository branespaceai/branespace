# Disposable full running-update rehearsal. No existing instance or application changes.
# Prepare/Update/Interrupt/Repair run as Administrator; owner commands use CodexBuddy.
# The one-day fixture signing certificate is removed by explicit Finish after verification.
#Requires -Version 5.1
param(
    [ValidateSet('Prepare','Update','Interrupt','Repair','Finish')][string]$Mode='Prepare',
    [string]$Work,
    [string]$SourceRuntime='C:\Users\CodexBuddy\branespace-rnd\quiet-runner-20261020\application\runtime'
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
if (-not [Security.Principal.WindowsPrincipal]::new($identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run this fixture stage as Administrator.' }
$owner=$null
if($Mode -cne 'Finish') {
    $owner=Get-LocalUser -Name CodexBuddy
    if (-not $owner.Enabled -or (Get-LocalGroupMember -SID 'S-1-5-32-544' | Where-Object SID -eq $owner.SID)) { throw 'CodexBuddy must remain an ordinary account.' }
}
$utf8=[Text.UTF8Encoding]::new($false)
function JsonFile($path,$value) { [IO.File]::WriteAllText($path,($value|ConvertTo-Json -Depth 8 -Compress)+"`n",$utf8) }
function Seal($path,[bool]$directory) {
    $acl=if($directory){[Security.AccessControl.DirectorySecurity]::new()}else{[Security.AccessControl.FileSecurity]::new()}
    $acl.SetAccessRuleProtection($true,$false)
    $acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
    foreach($sid in @('S-1-5-32-544','S-1-5-18','S-1-5-32-545')) {
        $rights=if($sid -ceq 'S-1-5-32-545'){[Security.AccessControl.FileSystemRights]::ReadAndExecute}else{[Security.AccessControl.FileSystemRights]::FullControl}
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new([Security.Principal.SecurityIdentifier]::new($sid),$rights,[Security.AccessControl.AccessControlType]::Allow))
    }
    if($directory){[IO.Directory]::SetAccessControl($path,$acl)}else{[IO.File]::SetAccessControl($path,$acl)}
}
function SealTree($root) {
    foreach($item in Get-ChildItem -LiteralPath $root -Force -Recurse) {
        if($item.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Indirect fixture input.'}
        Seal $item.FullName $item.PSIsContainer
    }
    Seal $root $true
}
function FixtureCatalog($application) {
    # Keep the package's source-root shape while plugin contents remain inert.
    # A file retains that otherwise empty directory in the signed ZIP payload.
    $plugins=Join-Path $application 'plugins'
    $null=New-Item -ItemType Directory -Path $plugins
    [IO.File]::WriteAllText((Join-Path $plugins '.fixture-catalog'),"No plugin implementations in this disposable fixture.`n",$utf8)
}
function CopyRuntime($source,$target,$relative='') {
    $null=New-Item -ItemType Directory -Path $target
    foreach($item in Get-ChildItem -LiteralPath $source -Force) {
        if($item.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Indirect borrowed runtime input.'}
        $name=if($relative){$relative+'/'+$item.Name}else{$item.Name}
        if($item.Name -ceq '__pycache__' -or $name -ceq 'Lib/site-packages/branespace' -or
            $item.Name -like '*.pth' -or $item.Name -like '*.pyc' -or $item.Name -ceq 'sitecustomize.py'){continue}
        $destination=Join-Path $target $item.Name
        if($item.PSIsContainer){CopyRuntime $item.FullName $destination $name}else{[IO.File]::Copy($item.FullName,$destination,$false)}
    }
}
function SignFixture($path,$certificate) {
    $signed=Microsoft.PowerShell.Security\Set-AuthenticodeSignature -FilePath $path -Certificate $certificate -HashAlgorithm SHA256
    if($signed.Status -ne 'Valid'){throw 'Disposable signing failed.'}
}
function ArchiveApplication($content,$zip) {
    Add-Type -AssemblyName System.IO.Compression
    $output=[IO.File]::Open($zip,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    $archive=$null
    try {
        $archive=[IO.Compression.ZipArchive]::new($output,[IO.Compression.ZipArchiveMode]::Create,$true)
        foreach($file in Get-ChildItem -LiteralPath $content -Force -Recurse) {
            if($file.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Indirect fixture archive input.'}
            $name=$file.FullName.Substring($content.Length+1).Replace('\','/')
            if($file.PSIsContainer){$null=$archive.CreateEntry($name+'/');continue}
            $entry=$archive.CreateEntry($name,[IO.Compression.CompressionLevel]::Optimal)
            $input=[IO.File]::OpenRead($file.FullName)
            try{$destination=$entry.Open();try{$input.CopyTo($destination,65536)}finally{$destination.Dispose()}}finally{$input.Dispose()}
        }
    } finally {if($null -ne $archive){$archive.Dispose()};$output.Dispose()}
}
function Package($content,$payload,$probe,$certificate) {
    $null=New-Item -ItemType Directory -Path $payload
    $zip=Join-Path $payload 'application.zip'
    ArchiveApplication $content $zip
    $installer=Join-Path $payload 'BranespaceInstaller.exe'
    Copy-Item -LiteralPath $probe -Destination $installer
    $doc=[ordered]@{schema='branespace.windows_download.v1';version='0.1.0';architecture='x86_64'
        compatibility_sha256=(Get-FileHash (Join-Path $content 'release/shell-compatibility.json')).Hash.ToLowerInvariant()
        archive_sha256=(Get-FileHash $zip).Hash.ToLowerInvariant();archive_bytes=(Get-Item $zip).Length
        installer_sha256=(Get-FileHash $installer).Hash.ToLowerInvariant();installer_bytes=(Get-Item $installer).Length}
    JsonFile (Join-Path $payload 'payload.json') $doc
    $null=New-FileCatalog -Path (Join-Path $payload 'payload.json') -CatalogFilePath (Join-Path $payload 'payload.cat') -CatalogVersion 2.0
    SignFixture (Join-Path $payload 'payload.cat') $certificate
    SealTree $payload
    return $doc
}
function PlanUpdate($mode,$work,$selection,$ownerSid) {
    $attempt=Join-Path $work 'update-attempt.json'
    $app=Join-Path $work 'application';$doc=$selection.payload
    $start=[Diagnostics.ProcessStartInfo]::new()
    if($mode -ceq 'Repair') {
        $prior=Get-Content -LiteralPath $attempt -Raw | ConvertFrom-Json
        $retained=Get-Content -LiteralPath (Join-Path $work 'interruption-result.json') -Raw | ConvertFrom-Json
        $update=$prior.update_id
        if($prior.mode -cne 'Interrupt' -or $update -cnotmatch '\A[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\z' -or
            $retained.update_id -cne $update -or $retained.native_exit -ne 0 -or
            $retained.native_output -cnotmatch '(?m)^preparation-published-and-reservation-retained=1\r?$') {
            throw 'Repair requires this fixture''s confirmed publication interruption.'
        }
        $record=Join-Path $work 'repair-attempt.json'
        if(Test-Path -LiteralPath $record){throw 'Prior repair retained; do not replay an uncertain repair.'}
        $start.FileName=Join-Path $work 'payload/BranespaceInstaller.exe'
        $start.Arguments='repair "{0}" {1} {2} x86_64 {3} {4} {5} {6}' -f $app,$update,$doc.version,$doc.compatibility_sha256,$doc.archive_sha256,$doc.archive_bytes,$selection.pin
        JsonFile $record @{update_id=$update;mode=$mode}
        $log='repair'
    } elseif($mode -in @('Update','Interrupt')) {
        if(Test-Path -LiteralPath $attempt){throw 'Prior attempt retained; do not replay an uncertain update.'}
        $update=[guid]::NewGuid().ToString()
        $destination=Join-Path $work ('worker-'+$update)
        $stage=if($mode -ceq 'Interrupt'){'retain-published'}else{'complete'}
        $start.FileName=Join-Path $work 'OwnerInspection.exe'
        $start.Arguments='prepare "{0}" {1} {2} "{3}" "{4}" {5} {6} {7} {8} {9} {10}' -f $app,$ownerSid,$update,(Join-Path $work 'payload'),$destination,$doc.version,$doc.compatibility_sha256,$doc.archive_sha256,$doc.archive_bytes,$selection.pin,$stage
        JsonFile $attempt @{update_id=$update;mode=$mode}
        $log=if($mode -ceq 'Interrupt'){'interruption'}else{'update'}
    } else {throw 'Choose Update, Interrupt or Repair.'}
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    return @{start=$start;update_id=$update;log=$log;application=$app}
}
if($Mode -ceq 'Prepare') {
    if($Work){throw 'Prepare chooses a new disposable directory.'}
    # Refuse old test tasks before copying a runtime or introducing test trust.
    $scheduler=New-Object -ComObject Schedule.Service
    $scheduler.Connect()
    foreach($task in $scheduler.GetFolder('\').GetTasks(1)) {
        if($task.Name -cmatch '^ai\.branespace\.desktop\.[0-9a-f]{24}$') {
            $taskOwner=[Security.AccessControl.RawSecurityDescriptor]::new($task.GetSecurityDescriptor(1)).Owner.Value
            if($taskOwner -ceq $owner.SID.Value){throw 'CodexBuddy has an existing Branespace test task; inspect it before a fresh rehearsal.'}
        }
    }
    $id=[guid]::NewGuid().ToString()
    $Work=Join-Path $env:ProgramFiles ('BranespaceUpdateRnD-'+$id)
    if(Test-Path -LiteralPath $Work){throw 'Fixture already exists.'}
    $manifest=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'sources.json') -Raw | ConvertFrom-Json
    $replaced=@{};foreach($name in $manifest.replaced){$replaced[$name]=$true}
    $sources=@{}
    foreach($property in $manifest.current.PSObject.Properties) {
        $name=$property.Name
        if(-not $name.StartsWith('branespace/') -or $name.Contains('..') -or $name.Contains('\')){throw 'Invalid Core fixture path.'}
        $source=if($replaced.ContainsKey($name)){Join-Path $PSScriptRoot ('source/'+$name)}else{Join-Path $SourceRuntime ('Lib/site-packages/'+$name)}
        if((Get-FileHash -LiteralPath $source).Hash.ToLowerInvariant() -cne $property.Value){throw ('Source transfer differs: '+$name)}
        $sources[$name]=$source
    }
    $null=New-Item -ItemType Directory -Path $Work
    Seal $Work $true
    JsonFile (Join-Path $Work 'fixture-identity.json') @{fixture_id=$id;owner_sid=$owner.SID.Value;signer_owner_sid=$identity.User.Value}
    Write-Host ('DISPOSABLE_WORKSPACE '+$Work)
    $app=Join-Path $Work 'application';$next=Join-Path $Work 'candidate-content';$runtime=Join-Path $app 'runtime'
    $null=New-Item -ItemType Directory -Path $app
    Write-Host 'COPYING_DISPOSABLE_RUNTIME'
    CopyRuntime $SourceRuntime $runtime
    foreach($name in $sources.Keys) {
        $destination=Join-Path $runtime ('Lib/site-packages/'+$name)
        $null=[IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination))
        [IO.File]::Copy($sources[$name],$destination,$false)
    }
    $site=Join-Path $runtime 'Lib/site-packages'
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'running_package_support.py') -Destination (Join-Path $site 'branespace_running_fixture.py')
    [IO.File]::WriteAllText((Join-Path $site 'branespace-running-rnd.pth'),"import branespace_running_fixture; branespace_running_fixture.install()`n",$utf8)
    $bin=Join-Path $app 'bin';$release=Join-Path $app 'release'
    $null=New-Item -ItemType Directory -Path $bin,$release
    FixtureCatalog $app
    foreach($name in @('Branespace.exe','BranespaceService.exe')){Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination (Join-Path $bin $name)}
    foreach($name in @('OwnerInspection.exe','BranespaceInstaller.exe')){Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination (Join-Path $Work $name)}
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'running_package_owner.py') -Destination (Join-Path $Work 'owner.py')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'shell.tar.gz') -Destination (Join-Path $release 'shell.tar.gz')
    foreach($name in @('compatibility-lock.json','core.whl','integration-contract.md')){[IO.File]::WriteAllText((Join-Path $release $name),"Synthetic release fixture only.`n",$utf8)}
    $configuration=[ordered]@{schema='branespace.windows_running_package_rnd.v1';fixture_id=$id;owner_sid=$owner.SID.Value;generation='old'}
    JsonFile (Join-Path $app 'fixture.json') $configuration
    JsonFile (Join-Path $site 'branespace/fixture_revision.json') @{generation='old'}
    [IO.File]::WriteAllText((Join-Path $release 'shell-compatibility.json'),"Synthetic old release $id`n",$utf8)
    JsonFile (Join-Path $app 'desktop.json') @{schema='branespace.desktop_app.v1';compatibility_sha256='sha256:'+(Get-FileHash (Join-Path $release 'shell-compatibility.json')).Hash.ToLowerInvariant()}
    Write-Host 'PREPARING_DISPOSABLE_CODE_SIGNING_IDENTITY'
    $certificate=New-SelfSignedCertificate -Type CodeSigningCert -Subject ('CN=Branespace running-update RnD '+$id) -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(1) -HashAlgorithm SHA256
    JsonFile (Join-Path $Work 'certificate.json') @{thumbprint=$certificate.Thumbprint}
    # CurrentUser only; Windows may ask the operator to confirm this one-day test trust.
    $store=[Security.Cryptography.X509Certificates.X509Store]::new('Root','CurrentUser')
    try{$store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite);$store.Add($certificate)}finally{$store.Close()}
    foreach($path in @((Join-Path $bin 'Branespace.exe'),(Join-Path $bin 'BranespaceService.exe'),(Join-Path $Work 'OwnerInspection.exe'),(Join-Path $Work 'BranespaceInstaller.exe'))){SignFixture $path $certificate}
    Copy-Item -LiteralPath $app -Destination $next -Recurse
    $configuration.generation='new';JsonFile (Join-Path $next 'fixture.json') $configuration
    JsonFile (Join-Path $next 'runtime/Lib/site-packages/branespace/fixture_revision.json') @{generation='new'}
    [IO.File]::WriteAllText((Join-Path $next 'release/shell-compatibility.json'),"Synthetic new release $id`n",$utf8)
    JsonFile (Join-Path $next 'desktop.json') @{schema='branespace.desktop_app.v1';compatibility_sha256='sha256:'+(Get-FileHash (Join-Path $next 'release/shell-compatibility.json')).Hash.ToLowerInvariant()}
    # -S avoids the ordinary-account runtime hooks during Administrator preparation.
    & (Join-Path $runtime 'python.exe') -I -S -B (Join-Path $PSScriptRoot 'running_package_support.py') prepare-schema (Join-Path $next 'runtime/Lib/site-packages/branespace')
    if($LASTEXITCODE -ne 0){throw 'Candidate schema preparation failed; retain this fixture.'}
    Write-Host 'PACKAGING_AUTHENTICATED_DISPOSABLE_CANDIDATE'
    $doc=Package $next (Join-Path $Work 'payload') (Join-Path $Work 'BranespaceInstaller.exe') $certificate
    $hash=[Security.Cryptography.SHA256]::Create()
    try{$pin=([BitConverter]::ToString($hash.ComputeHash($certificate.RawData))).Replace('-','').ToLowerInvariant()}finally{$hash.Dispose()}
    JsonFile (Join-Path $Work 'selection.json') @{fixture_id=$id;owner_sid=$owner.SID.Value;signer_owner_sid=$identity.User.Value;pin=$pin;payload=$doc}
    SealTree $Work
    & (Join-Path $Work 'OwnerInspection.exe') initialize $app
    if($LASTEXITCODE -ne 0){throw 'Fresh public inventory setup failed; retain this fixture.'}
    [ordered]@{qualified=$false;prepared=$true;work=$Work;owner_prepare=('& "{0}\runtime\python.exe" -I -B "{1}\owner.py" prepare' -f $app,$Work);next='Run owner_prepare as CodexBuddy, then Update here while that account remains signed in.'}|ConvertTo-Json -Depth 4
    return
}
if(-not $Work -or [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Work)) -cne $env:ProgramFiles -or
    [IO.Path]::GetFileName($Work) -cnotmatch '\ABranespaceUpdateRnD-([0-9a-f-]{36})\z'){throw 'Select the exact prepared fixture directory.'}
$fixture=Get-Content -LiteralPath (Join-Path $Work 'fixture-identity.json') -Raw | ConvertFrom-Json
if($fixture.signer_owner_sid -cne $identity.User.Value -or [IO.Path]::GetFileName($Work) -cne ('BranespaceUpdateRnD-'+$fixture.fixture_id)){throw 'Fixture identity changed.'}
if($Mode -ceq 'Finish') {
    # Cleanup must also work when preparation failed before selection.json existed.
    $record=Join-Path $Work 'certificate.json'
    if(Test-Path -LiteralPath $record) {
        $thumb=(Get-Content -LiteralPath $record -Raw|ConvertFrom-Json).thumbprint
        if($thumb -cnotmatch '\A[0-9A-Fa-f]{40}\z'){throw 'Unexpected fixture certificate identifier.'}
        foreach($location in @('Root','My')) {
            $path='Cert:\CurrentUser\'+$location+'\'+$thumb
            if(Test-Path -LiteralPath $path){
                if((Get-Item -LiteralPath $path).Subject -cne ('CN=Branespace running-update RnD '+$fixture.fixture_id)){throw 'Unexpected fixture certificate subject.'}
                if($location -ceq 'My'){Remove-Item -LiteralPath $path -DeleteKey -Force -Confirm:$false}
                else{Remove-Item -LiteralPath $path -Force -Confirm:$false}
            }
        }
    }
    [ordered]@{qualified=$false;test_signing_identity_removed=$true;fixture_files_retained=$Work}|ConvertTo-Json
    return
}
$selection=Get-Content -LiteralPath (Join-Path $Work 'selection.json') -Raw | ConvertFrom-Json
if($selection.fixture_id -cne $fixture.fixture_id -or $selection.signer_owner_sid -cne $identity.User.Value -or $selection.owner_sid -cne $owner.SID.Value){throw 'Prepared update identity changed.'}
$plan=PlanUpdate $Mode $Work $selection $owner.SID.Value
$app=$plan.application;$update=$plan.update_id;$start=$plan.start;$log=$plan.log
$process=[Diagnostics.Process]::Start($start)
$output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
if(-not $process.WaitForExit(240000)) {
    [ordered]@{qualified=$false;outcome='unconfirmed';native_pid=$process.Id;work=$Work;instruction='Retain the attempt; do not repeat, terminate or remove the update hold.'}|ConvertTo-Json
    return
}
if(-not $output.Wait(5000) -or -not $errors.Wait(5000)){throw 'Completed process diagnostics did not settle.'}
[IO.File]::WriteAllText((Join-Path $Work ($log+'.stdout.log')),$output.Result,$utf8)
[IO.File]::WriteAllText((Join-Path $Work ($log+'.stderr.log')),$errors.Result,$utf8)
$result=[ordered]@{qualified=$false;mode=$Mode;update_id=$update;native_exit=$process.ExitCode;native_output=$output.Result;native_diagnostics=$errors.Result;owner_verify=('& "{0}\runtime\python.exe" -I -B "{1}\owner.py" verify' -f $app,$Work);work=$Work}
if($Mode -ceq 'Interrupt'){$result.owner_inspect=('& "{0}\runtime\python.exe" -I -B "{1}\owner.py" interrupted {2}' -f $app,$Work,$update)}
JsonFile (Join-Path $Work ($log+'-result.json')) $result
$result|ConvertTo-Json -Depth 4
$process.Dispose()
