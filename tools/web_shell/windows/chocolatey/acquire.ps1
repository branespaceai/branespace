    # Validate the installed manager before acquisition or private-owner work.
    $manager=[Branespace.ChocolateyTools]::new($managerRoot)
    $deliveryInputs.Add($manager)
    Assert-ChocolateyInventory (GetChocolateyVersion $InstalledVersion $InstalledRevision)
    $raw=Get-UpdateBytes (Join-Path $PSScriptRoot 'nuget.exe') 8695632
    if($raw.Length -ne 8695632 -or (Get-UpdateDigest $raw) -cne '# PINNED_VERIFIER') {throw 'The bundled package verifier differs.'}
    $destination=$staging.Create('nuget.exe')
    try {$destination.Write($raw,0,$raw.Length);$destination.Flush($true)} finally {$destination.Dispose()}
    $temporaryNames.Add('nuget.exe');$raw=$null
    $verifier=Join-Path $workspace 'nuget.exe'
    $deliveryInputs.Add([IO.File]::Open($verifier,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read))
    $config=Join-Path $workspace 'NuGet.Config'
    $raw=[Text.Encoding]::UTF8.GetBytes('<?xml version="1.0" encoding="utf-8"?><configuration><packageSources><clear /></packageSources></configuration>')
    $destination=$staging.Create('NuGet.Config')
    try {$destination.Write($raw,0,$raw.Length);$destination.Flush($true)} finally {$destination.Dispose()}
    $temporaryNames.Add('NuGet.Config')
    Copy-BranespaceInput $packageName $ExpectedManifestBytes $ExpectedManifestBytes
    $temporaryNames.Add($packageName)
    $recipe=OpenChocolateyPackage (Join-Path $workspace $packageName) $ExpectedManifestSha256 $ExpectedManifestBytes $ExpectedVersion $ExpectedRevision $ExpectedCompatibilitySha256 $verifier $AllowedSignerSha256 $config
    $deliveryInputs.Add($recipe.custody)
    $ExpectedManifestBytes=$recipe.manifest_bytes.Length
    $ExpectedManifestSha256=Get-UpdateDigest $recipe.manifest_bytes
    $destination=$staging.Create('payload.json')
    try {$destination.Write($recipe.manifest_bytes,0,$ExpectedManifestBytes);$destination.Flush($true)} finally {$destination.Dispose()}
