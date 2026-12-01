# Fixed native inputs from the trusted build job; no arbitrary signing queue.
function CaptureApplicationInputs([string]$directory) {
    if($directory -cne [IO.Path]::GetFullPath($directory) -or
        -not [IO.Directory]::Exists($directory) -or
        ((Get-Item -LiteralPath $directory -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The native build input directory is invalid.'
    }
    $names=@('Branespace.exe','BranespaceService.exe','BranespaceInstaller.exe')
    $children=@(Get-ChildItem -LiteralPath $directory -Force)
    if($children.Count -ne $names.Count -or @($children|Where-Object {$_.Name -cnotin $names}).Count) {
        throw 'The native build input inventory differs.'
    }
    $captured=[ordered]@{}
    foreach($name in $names) {
        $file=Join-Path $directory $name
        $item=Get-Item -LiteralPath $file -Force
        if($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            $item.Length -lt 256 -or $item.Length -gt 67108864 -or
            @(Get-Item -LiteralPath $file -Stream * | Where-Object {$_.Stream -ne ':$DATA'}).Count) {
            throw 'A native build input is not a bounded ordinary file.'
        }
        $bytes=[IO.File]::ReadAllBytes($file)
        $pe=[BitConverter]::ToInt32($bytes,60)
        $subsystem=if($name -ceq 'BranespaceInstaller.exe'){3}else{2}
        if([BitConverter]::ToUInt16($bytes,0) -ne 0x5a4d -or $pe -lt 64 -or $pe -gt ($bytes.Length-264) -or
            [BitConverter]::ToUInt32($bytes,$pe) -ne 0x4550 -or
            [BitConverter]::ToUInt16($bytes,$pe+4) -ne 0x8664 -or
            [BitConverter]::ToUInt16($bytes,$pe+24) -ne 0x20b -or
            [BitConverter]::ToUInt16($bytes,$pe+92) -ne $subsystem -or
            ([BitConverter]::ToUInt16($bytes,$pe+94) -band 0x4160) -ne 0x4160 -or
            (Get-AuthenticodeSignature -LiteralPath $file).Status -ne 'NotSigned') {
            throw 'The native entrypoint must have the expected unsigned x64 image profile.'
        }
        $captured[$name]=@{bytes=$bytes;sha256=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()}
        $algorithm=[Security.Cryptography.SHA256]::Create()
        try {$digest=[BitConverter]::ToString($algorithm.ComputeHash($bytes)).Replace('-','').ToLowerInvariant()} finally {$algorithm.Dispose()}
        if($digest -cne $captured[$name].sha256) {
            throw 'A native build input changed during capture.'
        }
    }
    return $captured
}
function SignExecutable($scanner,[string]$signtool,$certificate,[string]$file) {
    ScanCode $scanner $file
    $script:report.signature_requests++
    $script:report.signing_outcome='unconfirmed'
    RunQuiet $signtool @('sign','/debug','/fd','SHA256','/tr','http://ts.ssl.com','/td','SHA256','/sha1',$certificate.Thumbprint,$file)
    VerifySigned $file
}
function SignApplicationEntries($captured,$scanner,[string]$signtool,$certificate) {
    $output=Join-Path $work 'signed-native'
    $null=New-Item -ItemType Directory -Path $output
    $entries=[ordered]@{}
    foreach($name in @('Branespace.exe','BranespaceService.exe','BranespaceInstaller.exe')) {
        $script:stage='sign-native-'+$name
        $file=Join-Path $output $name
        [IO.File]::WriteAllBytes($file,$captured[$name].bytes)
        SignExecutable $scanner $signtool $certificate $file
        $entries[$name]=@{unsigned_sha256=$captured[$name].sha256
            sha256=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
            bytes=(Get-Item -LiteralPath $file).Length}
        $script:report.checks+=($name+'-signature-and-timestamp-verified')
    }
    # This record appears only after all three native verifications. Partial
    # outputs remain diagnostic artifacts and cannot represent a completed set.
    $record=[ordered]@{schema='branespace.windows_signed_entries.v1';qualified=$false
        publication_eligible=$false;source_revision=$env:GITHUB_SHA;signer_sha256=$pin;entries=$entries}
    [IO.File]::WriteAllText((Join-Path $output 'native-inputs.json'),($record|ConvertTo-Json -Depth 5)+"`n",[Text.UTF8Encoding]::new($false))
    $script:report.signing_outcome='verified'
    $script:report.native_entries=$entries
}
