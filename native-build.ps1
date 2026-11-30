[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$root=(Resolve-Path -LiteralPath $PSScriptRoot).Path
$source=Join-Path $root 'tools/web_shell/windows'
$manifest=Get-Content -LiteralPath (Join-Path $root 'source-closure.json') -Raw | ConvertFrom-Json
$hash=(Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root 'source-closure.json')).Hash.ToLowerInvariant()
$expected=@($manifest.sources.PSObject.Properties.Name | Sort-Object -CaseSensitive)
$actual=@(Get-ChildItem -Recurse -File -LiteralPath $source | ForEach-Object {$_.FullName.Substring($source.Length+1).Replace('\','/')} | Sort-Object -CaseSensitive)
if($expected.Count -ne 48 -or @(Compare-Object $expected $actual -CaseSensitive).Count){throw 'Native source file inventory differs'}
function Confirm-Sources {
    foreach($n in $expected) {
        $entry=$manifest.sources.PSObject.Properties[$n].Value
        if((Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $source $n)).Hash.ToLowerInvariant() -cne $entry.sha256) {throw 'Native source bytes differ'}
    }
}
Confirm-Sources
$artifact=Join-Path $env:RUNNER_TEMP 'branespace-native-unsigned'
$null=New-Item -ItemType Directory -Path $artifact
$native=@('desktop','service','installer')
$shas=@{}
foreach($pass in @(1,2)) {
    $retained=Join-Path $artifact ('build'+$pass)
    $null=New-Item -ItemType Directory -Path $retained
    $output=@{}
    $buildSources=@{}
    foreach($role in $native) {
        $work=Join-Path $env:RUNNER_TEMP ('branespace-build-'+$pass+'-'+$role)
        $built=& (Join-Path $source 'preparation/installer.ps1') -OutputDirectory $work -EntryPoint $role
        $name=[IO.Path]::GetFileName($built.executable)
        $copied=Join-Path $retained $name
        Copy-Item -LiteralPath $built.executable -Destination $copied
        $expectedNames=@{desktop='Branespace.exe';service='BranespaceService.exe';installer='BranespaceInstaller.exe'}
        if($name -cne $expectedNames[$role] -or $built.qualified -ne $false -or $built.signing_performed -ne $false -or $built.installation_performed -ne $false) {throw 'Unexpected native build result'}
        if((Get-AuthenticodeSignature -LiteralPath $copied).Status -ne 'NotSigned'){throw 'Compiler must produce untouched unsigned images'}
        $digest=(Get-FileHash -Algorithm SHA256 -LiteralPath $copied).Hash.ToLowerInvariant()
        if($digest -cne $built.sha256){throw 'Captured image differs from compiler readback'}
        foreach($n in $built.sources.Keys){
            if($expected -cnotcontains $n -or $manifest.sources.PSObject.Properties[$n].Value.sha256 -cne $built.sources[$n]){throw 'Compiler opened a different native source'}
            $buildSources[$n]=$true
        }
        $output[$name]=@{sha256=$digest;bytes=(Get-Item -LiteralPath $copied).Length;unsigned=$true}
    }
    Confirm-Sources
    if($buildSources.Count -ne 48){throw 'Not all selected native sources were compiled or captured'}
    $shas[[string]$pass]=$output
    [IO.File]::WriteAllText((Join-Path $retained 'entries.json'),($output|ConvertTo-Json -Depth 5),[Text.UTF8Encoding]::new($false))
}
$repeated=$true
foreach($name in $shas['1'].Keys) { if($shas['1'][$name].sha256 -cne $shas['2'][$name].sha256){$repeated=$false} }
$report=[ordered]@{core_source=$manifest.core_source;source_lf_sha256=$manifest.source_lf_sha256;inventory_sha256=$hash;runner_image=$env:ImageVersion;runner_os=$env:RUNNER_OS;runner_arch=$env:RUNNER_ARCH;run_id=$env:GITHUB_RUN_ID;ci_commit=$env:GITHUB_SHA;entries=$shas;reproducible=$repeated;signature_requests=0;publication_performed=$false;qualification_claim=$false}
[IO.File]::WriteAllText((Join-Path $artifact 'result.json'),($report|ConvertTo-Json -Depth 8),[Text.UTF8Encoding]::new($false))
Copy-Item -LiteralPath (Join-Path $root 'source-closure.json') -Destination $artifact
if(-not $repeated){throw 'Independent unsigned native images differ. Both captures are retained.'}
Write-Output 'Six real native compilations and both independent readbacks passed.'
