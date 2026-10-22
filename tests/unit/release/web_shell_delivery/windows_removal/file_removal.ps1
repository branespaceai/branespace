# Native file-removal failure paths; every application and sentinel is disposable.
$installer=Join-Path $installerBuild 'BranespaceInstaller.exe'
function InvokeRemoval([string]$image,[string[]]$arguments,[int]$expected) {
    & $image @arguments | Out-Host
    if ($LASTEXITCODE -ne $expected) {throw "Native removal command returned $LASTEXITCODE; expected $expected."}
}
function EmptyApplication {
    $path=Join-Path $env:ProgramFiles ('BranespaceRemovalRnD-'+[guid]::NewGuid().ToString('N'))
    $null=New-Item -ItemType Directory -Path $path
    $null=New-Item -ItemType Directory -Path (Join-Path $path 'bin')
    foreach ($name in @('bin\Branespace.exe','bin\BranespaceService.exe','retained.txt')) {
        [IO.File]::WriteAllText((Join-Path $path $name),'data-free native file-removal fixture')
        Seal (Join-Path $path $name) $false
    }
    Seal (Join-Path $path 'bin') $true
    Seal $path $true
    $materializations.Add($path)
    $registry=Join-Path ([IO.Path]::GetDirectoryName($path)) ('.'+[IO.Path]::GetFileName($path)+'.branespace-consumers')
    $materializations.Add($registry)
    InvokeRemoval $probe @('initialize',$path) 0
    return $path
}
function RecoveryPath([string]$app,[string]$operation) {
    $path=$app+'.branespace-removal.'+$operation
    $materializations.Add($path)
    $completionFiles.Add($app+'.branespace-removed.'+$operation)
    return Join-Path $path 'BranespaceInstaller.exe'
}
function RegistryPath([string]$app) {
    return Join-Path ([IO.Path]::GetDirectoryName($app)) ('.'+[IO.Path]::GetFileName($app)+'.branespace-consumers')
}
function RequireRemoved([string]$app,[string]$operation,[string]$helper) {
    $hold=Join-Path ([IO.Path]::GetDirectoryName($app)) ('.'+[IO.Path]::GetFileName($app)+'.branespace-update-pending')
    if ([IO.Directory]::Exists($app) -or [IO.Directory]::Exists((RegistryPath $app)) -or [IO.File]::Exists($hold) -or
        -not [IO.File]::Exists($app+'.branespace-removed.'+$operation)) {throw 'Removal completion facts are incomplete.'}
    InvokeRemoval $helper @('finish-remove') 0 # Observe completed state; do not replay deletion.
}

# Ordinary native installer command, read-only files and an application file over
# 1 MiB. File removal reads metadata, never these content bytes.
$app=EmptyApplication
$id=[guid]::NewGuid().ToString()
$helper=RecoveryPath $app $id
$large=Join-Path $app 'large-program-input.bin'
[IO.File]::WriteAllBytes($large,(New-Object byte[] 4194304));Seal $large $false
[IO.File]::SetAttributes($large,[IO.FileAttributes]::ReadOnly)
InvokeRemoval $installer @('remove',$app,$id) 0
RequireRemoved $app $id $helper
Record 'native-installer-removes-readonly-and-large-application-files-retains-exact-recovery'

# The final directory deletion is blocked after children have gone. A replacement
# directory at the same name must never be adopted by explicit recovery.
$app=EmptyApplication
$id=[guid]::NewGuid().ToString()
$helper=RecoveryPath $app $id
$holder=StartChild $probe ('hold-root "{0}"' -f $app) $false 'removal-root-reader'
Line $holder 'root-held'
try {
    InvokeRemoval $installer @('remove',$app,$id) 75
    if (-not [IO.Directory]::Exists($app) -or @(Get-ChildItem -LiteralPath $app -Force).Count -ne 0) {
        throw 'Expected a partial removal with only the held root remaining.'
    }
} finally {
    $holder.Process.StandardInput.WriteLine('release');$holder.Process.StandardInput.Flush()
    Finished $holder
}
$old=$app+'.original'
[IO.Directory]::Move($app,$old);$materializations.Add($old)
$null=New-Item -ItemType Directory -Path $app;Seal $app $true
$replacement=Join-Path $app 'replacement.txt'
[IO.File]::WriteAllText($replacement,'replacement must stay');Seal $replacement $false
InvokeRemoval $helper @('finish-remove') 75
if ([IO.File]::ReadAllText($replacement) -cne 'replacement must stay') {throw 'Repair changed a replacement tree.'}
Remove-Item -LiteralPath $app -Recurse -Force
[IO.Directory]::Move($old,$app)
InvokeRemoval $helper @('finish-remove') 0
RequireRemoved $app $id $helper
Record 'interrupted-directory-removal-keeps-hold-refuses-replacement-and-finishes-exact-original'

# Completion can be interrupted after all application files are gone: a reader
# denies the marker's final rename. Repair verifies absence and archives that
# same pending record, rather than starting a second removal transaction.
$app=EmptyApplication
$id=[guid]::NewGuid().ToString()
$helper=RecoveryPath $app $id
InvokeRemoval $probe @('remove-group',$app,$id,'receipt-block') 0
$hold=Join-Path ([IO.Path]::GetDirectoryName($app)) ('.'+[IO.Path]::GetFileName($app)+'.branespace-update-pending')
if ([IO.Directory]::Exists($app) -or -not [IO.File]::Exists($hold)) {throw 'Interrupted completion lost its pending evidence.'}
InvokeRemoval $helper @('finish-remove') 0
RequireRemoved $app $id $helper
Record 'interrupted-completion-after-application-absence-finishes-exact-retained-receipt'

# Untrusted tree forms fail the complete preflight before even an entry image is
# deleted. Explicit fixture correction then permits the retained repair command.
foreach ($kind in @('hardlink','junction','stream')) {
    $app=EmptyApplication
    $id=[guid]::NewGuid().ToString()
    $helper=RecoveryPath $app $id
    $outside=$app+'-physical' # Hard links require the same volume as the application.
    $materializations.Add($outside)
    $null=New-Item -ItemType Directory -Path $outside
    $sentinel=Join-Path $outside 'private.bin'
    [IO.File]::WriteAllText($sentinel,'physical data remains outside application removal')
    $before=(Get-FileHash -LiteralPath $sentinel).Hash
    $bad=Join-Path $app 'unexpected'
    if ($kind -ceq 'hardlink') {$null=New-Item -ItemType HardLink -Path $bad -Target $sentinel}
    elseif ($kind -ceq 'junction') {$null=New-Item -ItemType Junction -Path $bad -Target $outside}
    else {$bad=Join-Path $app 'retained.txt';Set-Content -LiteralPath $bad -Stream extra -Value 'named stream' -Encoding UTF8 -NoNewline}
    InvokeRemoval $installer @('remove',$app,$id) 75
    foreach ($name in @('bin\Branespace.exe','bin\BranespaceService.exe','retained.txt')) {
        if (-not [IO.File]::Exists((Join-Path $app $name))) {throw 'Rejected preflight removed an application file.'}
    }
    if ($kind -ceq 'junction') {[IO.Directory]::Delete($bad)}
    elseif ($kind -ceq 'stream') {Remove-Item -LiteralPath $bad -Stream extra}
    else {[IO.File]::Delete($bad)}
    InvokeRemoval $helper @('finish-remove') 0
    RequireRemoved $app $id $helper
    if ((Get-FileHash -LiteralPath $sentinel).Hash -cne $before) {throw 'Application removal changed an outside physical file.'}
    Record ('removal-preflight-refuses-'+$kind+'-before-deletion-and-preserves-outside-file')
}


foreach ($partial in @($false,$true)) {
    $app=EmptyApplication
    $id=[guid]::NewGuid().ToString()
    $helper=RecoveryPath $app $id
    $registry=RegistryPath $app
    $lock=Join-Path $registry 'registry.lock'
    $share=[IO.FileShare]::ReadWrite
    if ($partial) {$share=$share -bor [IO.FileShare]::Delete}
    $reader=[IO.File]::Open($lock,[IO.FileMode]::Open,[IO.FileAccess]::Read,$share)
    try {InvokeRemoval $installer @('remove',$app,$id) 75} finally {$reader.Dispose()}
    if ([IO.Directory]::Exists($app) -or -not [IO.Directory]::Exists($registry)) {
        throw 'Expected application absence and retained registry after interrupted removal.'
    }
    if ($partial) {
        if ([IO.File]::Exists($lock)) {throw 'Expected the original lock to disappear after its reader closed.'}
    } else {
        if (-not [IO.File]::Exists($lock)) {throw 'A reader that denies deletion lost its lock file.'}
        $original=$registry+'.retained'
        [IO.Directory]::Move($registry,$original);$materializations.Add($original)
        InvokeRemoval $probe @('initialize',$app) 1 # The pending hold forbids a new registry.
        if ([IO.Directory]::Exists($registry)) {throw 'Initialization created a registry during removal.'}
        $null=New-Item -ItemType Directory -Path $registry
        [IO.Directory]::SetAccessControl($registry,[IO.Directory]::GetAccessControl($original))
        $replacement=Join-Path $registry 'registry.lock'
        Copy-Item -LiteralPath (Join-Path $original 'registry.lock') -Destination $replacement
        [IO.File]::SetAccessControl($replacement,[IO.File]::GetAccessControl((Join-Path $original 'registry.lock')))
        InvokeRemoval $helper @('finish-remove') 75
        if ([IO.File]::ReadAllText($replacement) -cne '1') {throw 'Repair changed a replacement registry.'}
        Remove-Item -LiteralPath $registry -Recurse -Force
        [IO.Directory]::Move($original,$registry)
        $unknown=Join-Path $registry 'unexpected-record'
        [IO.File]::WriteAllText($unknown,'unrecognized data remains')
        InvokeRemoval $helper @('finish-remove') 75
        if ([IO.File]::ReadAllText($unknown) -cne 'unrecognized data remains' -or -not [IO.File]::Exists($lock)) {
            throw 'Repair discarded an unknown registry file.'
        }
        [IO.File]::Delete($unknown) # Explicit fixture correction, not product cleanup.
    }
    InvokeRemoval $helper @('finish-remove') 0
    RequireRemoved $app $id $helper
    Record $(if ($partial) {'interrupted-empty-registry-removal-finishes-after-lock-deletion'} else {
        'interrupted-empty-registry-removal-refuses-replacement-and-unknown-files'})
}
