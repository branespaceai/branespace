#Requires -Version 5.1
$ErrorActionPreference='Stop'
$result=& (Join-Path $PSScriptRoot 'branespace.ps1') -Action Uninstall
if ($null -eq $result -or -not $result.completed -or $result.operation -cne 'remove') {
    throw 'Branespace removal did not confirm completion. Inspect the retained installer diagnostics before retrying.'
}
