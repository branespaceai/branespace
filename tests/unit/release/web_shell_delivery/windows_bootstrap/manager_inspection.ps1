# Read-only hosted diagnostic. It changes no manager, trust store or application.
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if($env:GITHUB_ACTIONS -cne 'true'){throw 'Hosted diagnostic only.'}
$timer=[Diagnostics.Stopwatch]::StartNew()
Write-Host 'Compiling the native Chocolatey inspector.'
$path=Join-Path $PSScriptRoot '../../../../../tools/web_shell/windows/chocolatey/protected.cs'
$source=[IO.File]::ReadAllText($path)
# Keep detailed host ACL facts in this disposable diagnostic, not product errors.
$source=$source.Replace('throw new IOException("Chocolatey has ordinary-user-writable inputs.");',
    'throw new IOException("manager-write-rule sid="+ace.SecurityIdentifier.Value+" mask="+((uint)ace.AccessMask).ToString("x")+" admitted="+admitted.ToString("x")+" flags="+ace.AceFlags);')
$source=$source.Replace('} catch {handle.Dispose();throw;}',
    '} catch(Exception error) {error.Data["inspected_path"]=path;handle.Dispose();throw;}')
Add-Type -TypeDefinition $source
$root=[Environment]::GetEnvironmentVariable('ChocolateyInstall','Machine')
if(-not $root){$root=Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'chocolatey'}
$report=[ordered]@{qualified=$false;read_only=$true;manager_root=$root;accepted=$false}
Write-Host ("Inspecting the installed Chocolatey tree ({0:n1}s elapsed)." -f $timer.Elapsed.TotalSeconds)
try {$held=[Branespace.ChocolateyTools]::new($root);$held.Dispose();$report.accepted=$true}
catch {
    $failure=$_.Exception.GetBaseException()
    $report.refusal=$failure.Message
    $report.path=$failure.Data['inspected_path']
}
if($report.accepted) {
    Write-Host ("Checking inventory in the fixed environment ({0:n1}s elapsed)." -f $timer.Elapsed.TotalSeconds)
    $source=[IO.File]::ReadAllText((Join-Path $PSScriptRoot '../../../../../tools/web_shell/windows/chocolatey/update.ps1'))
    $first=$source.IndexOf('function New-ChocolateyProcess');$last=$source.IndexOf('$managedApplication=')
    if($first -lt 0 -or $last -le $first){throw 'Manager query source differs.'}
    . ([scriptblock]::Create($source.Substring($first,$last-$first)))
    $managerRoot=$root
    $start=New-ChocolateyProcess @('list','--exact','chocolatey','--limit-output','--no-color')
    $process=[Diagnostics.Process]::Start($start)
    try {
        $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
        if(-not $process.WaitForExit(30000) -or -not $output.Wait(2000) -or -not $errors.Wait(2000)){throw 'The read-only inventory query did not settle.'}
        $report.query=@{exit_code=$process.ExitCode;output=$output.Result;errors=$errors.Result;arguments=$start.Arguments}
        Write-Host ("Checking inventory in the runner environment ({0:n1}s elapsed)." -f $timer.Elapsed.TotalSeconds)
        $report.direct_query=@(& (Join-Path $root 'choco.exe') list --exact chocolatey --limit-output --no-color)
        $report.query.passed=($LASTEXITCODE -eq 0 -and $report.direct_query.Count -eq 1 -and
            $process.ExitCode -eq 0 -and $output.Result.Trim() -ceq $report.direct_query[0])
    } finally {$process.Dispose()}
}
$report|ConvertTo-Json -Depth 4

if(-not $report.accepted){throw 'Native manager custody was refused before installation preparation.'}
if(-not $report.query.passed){throw 'The fixed manager environment differs from native inventory inspection.'}
