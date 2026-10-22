#Requires -Version 5.1
$ErrorActionPreference='Stop'
# Chocolatey replaces only this recipe. The native owner keeps the installed
# application available until every registered instance permits replacement.
$result=& (Join-Path $PSScriptRoot 'branespace.ps1') -Action Install
if ($null -eq $result -or -not $result.completed -or
    $result.operation -cnotin @('install','update')) {
    throw 'Branespace installation did not confirm completion. Inspect the retained installer diagnostics before retrying.'
}
