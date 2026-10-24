# Authenticated installed code: fixed manager invocation, no advisory commands.
if (-not ('Branespace.ChocolateyTools' -as [type])) {
    Add-Type -TypeDefinition @'
# PROTECTED_MANAGER
'@
}
function New-ChocolateyProcess([string[]]$arguments,[string]$handoff='') {
    $start=[Diagnostics.ProcessStartInfo]::new((Join-Path $managerRoot 'choco.exe'))
    foreach($argument in $arguments) {
        if($argument -match '["\r\n]' -or $argument.EndsWith('\')){throw 'Unsupported manager argument.'}
    }
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    $start.WorkingDirectory=[Environment]::SystemDirectory
    $start.EnvironmentVariables.Clear()
    $system=[Environment]::SystemDirectory
    $start.EnvironmentVariables['SystemRoot']=[IO.Directory]::GetParent($system).FullName
    $start.EnvironmentVariables['WINDIR']=$start.EnvironmentVariables['SystemRoot']
    # Windows expands this native drive when resolving ProgramData for Chocolatey's cache.
    $start.EnvironmentVariables['SystemDrive']=[IO.Path]::GetPathRoot($system).TrimEnd('\')
    $start.EnvironmentVariables['PATH']=$system+';'+$PSHOME
    $start.EnvironmentVariables['PSModulePath']=Join-Path $PSHOME 'Modules'
    $start.EnvironmentVariables['OS']='Windows_NT'
    $start.EnvironmentVariables['PROCESSOR_ARCHITECTURE']='AMD64'
    foreach($name in @('USERPROFILE','APPDATA','LOCALAPPDATA','ProgramData','ProgramFiles','CommonProgramFiles')) {
        $folder=@{USERPROFILE='UserProfile';APPDATA='ApplicationData';LOCALAPPDATA='LocalApplicationData';
            ProgramData='CommonApplicationData';ProgramFiles='ProgramFiles';CommonProgramFiles='CommonProgramFiles'}[$name]
        $start.EnvironmentVariables[$name]=[Environment]::GetFolderPath($folder)
    }
    $start.EnvironmentVariables['TEMP']=[IO.Path]::GetTempPath()
    $start.EnvironmentVariables['TMP']=$start.EnvironmentVariables['TEMP']
    $start.EnvironmentVariables['ChocolateyInstall']=$managerRoot
    if($handoff){$start.EnvironmentVariables['BRANESPACE_UPDATE_INPUTS']=$handoff}
    return $start
}
function Assert-ChocolateyInventory([string]$version) {
    $query=[Diagnostics.Process]::Start((New-ChocolateyProcess @('list','--exact','branespace','--limit-output','--no-color')))
    try {
        $text=$query.StandardOutput.ReadToEndAsync();$errors=$query.StandardError.ReadToEndAsync()
        if(-not $query.WaitForExit(60000)) {throw 'Chocolatey inventory inspection did not finish; retain this attempt for inspection.'}
        if(-not $text.Wait(2000) -or -not $errors.Wait(2000) -or $query.ExitCode -ne 0 -or
            $text.Result.Trim() -cne ('branespace|'+$version)) {throw 'Chocolatey no longer owns the selected installed package.'}
    } finally {$query.Dispose()}
}
$managedApplication=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Branespace'
if(-not [string]::Equals($ApplicationDirectory,$managedApplication,[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Chocolatey owns the standard Branespace application directory. A moved copy cannot update its package inventory.'
}
$managerRoot=[Environment]::GetEnvironmentVariable('ChocolateyInstall',[EnvironmentVariableTarget]::Machine)
if(-not $managerRoot){$managerRoot=Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'chocolatey'}
$packageVersion=GetChocolateyVersion $ExpectedVersion $ExpectedRevision
$packageName='branespace.'+$packageVersion+'.nupkg'
