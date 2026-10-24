# Disposable native access checks; called only by the opt-in Windows CI rehearsal.
param([string]$Installer)
$ErrorActionPreference='Stop'
if($env:GITHUB_ACTIONS -cne 'true' -or $env:BRANESPACE_DISPOSABLE_AUTHENTICODE_TEST -cne '1'){throw 'Disposable Windows CI only.'}
Add-Type -Path (Join-Path $PSScriptRoot '../../../../../tools/web_shell/windows/chocolatey/protected.cs')
$root=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) ('BranespaceManagerRnD-'+[guid]::NewGuid().ToString('N'))
$null=New-Item -ItemType Directory -Path $root
$security=[Security.AccessControl.DirectorySecurity]::new()
$security.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)')
Set-Acl -LiteralPath $root -AclObject $security
$executable=Join-Path $root 'choco.exe'
Copy-Item -LiteralPath $Installer -Destination $executable
$checks=@()
try {
    $held=[Branespace.ChocolateyTools]::new($root)
    try {
        $blocked=$false
        try {$file=[IO.File]::Open($executable,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::Read);$file.Dispose()}
        catch [IO.IOException] {$blocked=$true}
        if(-not $blocked){throw 'Manager executable was mutable during observation.'}
    } finally {$held.Dispose()}
    $checks+='protected-manager-and-held-executable'
    $logs=Join-Path $root 'logs';$null=New-Item -ItemType Directory -Path $logs
    $logSecurity=[Security.AccessControl.DirectorySecurity]::new()
    $logSecurity.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)(A;OIIO;0x116;;;BU)')
    Set-Acl -LiteralPath $logs -AclObject $logSecurity
    [IO.File]::WriteAllText((Join-Path $logs 'chocolatey.log'),'inert native manager log')
    $held=[Branespace.ChocolateyTools]::new($root);$held.Dispose()
    $checks+='native-writable-log-data-with-protected-directory'

    foreach($flags in @('','OICIIO')) {
        $changed=[Security.AccessControl.DirectorySecurity]::new()
        $changed.SetSecurityDescriptorSddlForm(('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)(A;'+$flags+';WD;;;BU)'))
        Set-Acl -LiteralPath $root -AclObject $changed
        $refused=$false
        try {$unexpected=[Branespace.ChocolateyTools]::new($root);$unexpected.Dispose()} catch {$refused=$true}
        Set-Acl -LiteralPath $root -AclObject $security
        if(-not $refused){throw 'Writable manager rule was accepted.'}
        $checks+='refused-write-rule-'+$flags
    }
    Set-Content -LiteralPath $executable -Stream untrusted -Value 'inert'
    $refused=$false
    try {$unexpected=[Branespace.ChocolateyTools]::new($root);$unexpected.Dispose()} catch {$refused=$true}
    Remove-Item -LiteralPath $executable -Stream untrusted
    if(-not $refused){throw 'Manager named stream was accepted.'}
    $checks+='refused-named-stream'
    $alias=Join-Path $root 'alias.exe';$null=New-Item -ItemType HardLink -Path $alias -Target $executable
    $refused=$false
    try {$unexpected=[Branespace.ChocolateyTools]::new($root);$unexpected.Dispose()} catch {$refused=$true}
    Remove-Item -LiteralPath $alias
    if(-not $refused){throw 'Manager hard link was accepted.'}
    $checks+='refused-hard-link'
    @{qualified=$false;passed=$true;manager_custody_checks=$checks}|ConvertTo-Json
} finally {Remove-Item -LiteralPath $root -Recurse -Force}
