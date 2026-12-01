# Inert signed-package admission. The caller owns the verifier/configuration paths
# and must keep their directory protected through use. No recipe is executed here.
function GetChocolateyVersion([string]$version,[int]$revision) {
    $part='(?:0|[1-9][0-9]{0,3})'
    $match=[regex]::Match($version,('\A('+$part+'\.'+$part+'\.'+$part+')(?:(a|b|rc)([1-9][0-9]{0,3}))?\z'))
    if(-not $match.Success -or $revision -lt 1 -or $revision -gt 9999){throw 'An exact release and revision are required.'}
    if(-not $match.Groups[2].Success){return $match.Groups[1].Value+'.'+$revision}
    $label=@{a='alpha';b='beta';rc='rc'}[$match.Groups[2].Value]
    return $match.Groups[1].Value+'-'+$label+([int]$match.Groups[3].Value).ToString('D4')+'r'+$revision.ToString('D4')
}
function ReadChocolateyEntry($entry,[int]$maximum) {
    if($entry.Length -lt 1 -or $entry.Length -gt $maximum){throw 'A package entry exceeds its bound.'}
    $inputStream=$entry.Open()
    try {
        $bytes=[byte[]]::new([int]$entry.Length);$offset=0
        while($offset -lt $bytes.Length){
            $count=$inputStream.Read($bytes,$offset,$bytes.Length-$offset)
            if($count -eq 0){throw 'A package entry is incomplete.'}
            $offset+=$count
        }
        if($inputStream.ReadByte() -ne -1){throw 'A package entry exceeds its declared size.'}
        return ,$bytes
    } finally {$inputStream.Dispose()}
}
function ReadChocolateyPackage([IO.Stream]$stream,[string]$version,[int]$revision,[string]$compatibility) {
    $packageVersion=GetChocolateyVersion $version $revision
    if($compatibility -cnotmatch '\A[0-9a-f]{64}\z'){throw 'An exact compatibility selection is required.'}
    Add-Type -AssemblyName System.IO.Compression
    $zip=[IO.Compression.ZipArchive]::new($stream,[IO.Compression.ZipArchiveMode]::Read,$true)
    try {
        $required=@('_rels/.rels','[Content_Types].xml','branespace.nuspec','.signature.p7s',
            'tools/branespace.ps1','tools/chocolateyInstall.ps1','tools/chocolateyUninstall.ps1','tools/payload.json')
        if($zip.Entries.Count -ne 9){throw 'The package inventory differs from the supported recipe.'}
        $names=[Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        $properties=0
        foreach($entry in $zip.Entries){
            if(-not $names.Add($entry.FullName) -or $entry.Length -lt 1 -or $entry.Length -gt 1048576){throw 'The package contains ambiguous or oversized entries.'}
            if($required -cnotcontains $entry.FullName){
                if($entry.FullName -cnotmatch '\Apackage/services/metadata/core-properties/[0-9a-f]{32}\.psmdcp\z'){throw 'The package contains an unsupported recipe entry.'}
                $properties++
            }
        }
        if($properties -ne 1){throw 'The package metadata is ambiguous.'}
        foreach($name in $required){if(-not $names.Contains($name)){throw 'The package is missing a required entry.'}}
        $xmlBytes=ReadChocolateyEntry ($zip.GetEntry('branespace.nuspec')) 16384
        $settings=[Xml.XmlReaderSettings]::new();$settings.DtdProcessing=[Xml.DtdProcessing]::Prohibit
        $settings.XmlResolver=$null;$settings.MaxCharactersInDocument=16384
        $xmlStream=[IO.MemoryStream]::new($xmlBytes,$false)
        $reader=[Xml.XmlReader]::Create($xmlStream,$settings)
        try {
            $document=[Xml.XmlDocument]::new();$document.XmlResolver=$null;$document.Load($reader)
        } finally {$reader.Dispose();$xmlStream.Dispose()}
        $ns=[Xml.XmlNamespaceManager]::new($document.NameTable)
        $namespace=$document.DocumentElement.NamespaceURI
        if(@('http://schemas.microsoft.com/packaging/2010/07/nuspec.xsd',
            'http://schemas.microsoft.com/packaging/2011/10/nuspec.xsd','http://schemas.microsoft.com/packaging/2015/06/nuspec.xsd') -cnotcontains $namespace){throw 'The package metadata namespace is unsupported.'}
        $ns.AddNamespace('n',$namespace)
        $metadata=$document.SelectNodes('/n:package/n:metadata',$ns)
        if($document.DocumentElement.LocalName -cne 'package' -or $metadata.Count -ne 1 -or
            $document.DocumentElement.ChildNodes.Count -ne 1){throw 'The package metadata has an unsupported shape.'}
        $seen=[Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
        foreach($field in $metadata[0].ChildNodes){
            if($field.NodeType -ne [Xml.XmlNodeType]::Element -or
                $field.NamespaceURI -cne $ns.LookupNamespace('n') -or
                @('id','version','title','authors','owners','projectUrl','packageSourceUrl','licenseUrl',
                    'requireLicenseAcceptance','docsUrl','tags','summary','description') -cnotcontains $field.LocalName -or
                -not $seen.Add($field.LocalName) -or $field.Attributes.Count -ne 0 -or
                @($field.ChildNodes|Where-Object {$_.NodeType -ne [Xml.XmlNodeType]::Text}).Count -ne 0){
                throw 'The package declares unsupported metadata or dependencies.'
            }
        }
        $id=$metadata[0].SelectSingleNode('n:id',$ns);$label=$metadata[0].SelectSingleNode('n:version',$ns)
        if($null -eq $id -or $id.InnerText -cne 'branespace' -or $null -eq $label -or $label.InnerText -cne $packageVersion){throw 'The package identity differs from the selected release.'}
        $raw=ReadChocolateyEntry ($zip.GetEntry('tools/payload.json')) 4096
        $text=[Text.UTF8Encoding]::new($false,$true).GetString($raw)
        $hex='[0-9a-f]{64}'
        $pattern='\A\{"schema":"branespace\.windows_download\.v1","version":"'+[regex]::Escape($version)+'","architecture":"x86_64","compatibility_sha256":"'+$compatibility+'","archive_sha256":"'+$hex+'","archive_bytes":(?<archive>[1-9][0-9]{0,18}),"installer_sha256":"'+$hex+'","installer_bytes":(?<installer>[1-9][0-9]{0,18})\}\n\z'
        $manifest=[regex]::Match($text,$pattern)
        if(-not $manifest.Success -or [decimal]$manifest.Groups['archive'].Value -gt [long]::MaxValue -or
            [decimal]$manifest.Groups['installer'].Value -gt 67108864){throw 'The package payload differs from the selected release.'}
        return @{package_version=$packageVersion;manifest_bytes=$raw}
    } finally {$zip.Dispose()}
}
function OpenChocolateyPackage([string]$file,[string]$sha256,[long]$size,[string]$version,[int]$revision,
    [string]$compatibility,[string]$verifier,[string[]]$signer,[string]$config) {
    if($sha256 -cnotmatch '\A[0-9a-f]{64}\z' -or $size -lt 1 -or $size -gt 16777216){throw 'An exact bounded package selection is required.'}
    $stream=[IO.File]::Open($file,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        if($stream.Length -ne $size){throw 'The package differs from the reviewed update.'}
        $hash=[Security.Cryptography.SHA256]::Create()
        try {$digest=[BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-','').ToLowerInvariant()}
        finally {$hash.Dispose()}
        if($stream.Length -ne $size -or $digest -cne $sha256){throw 'The package differs from the reviewed update.'}
        $observed=InspectNugetSignature $verifier $file $signer $config
        if(-not $observed.accepted){throw 'Native package author or timestamp verification failed.'}
        $stream.Position=0
        $selected=ReadChocolateyPackage $stream $version $revision $compatibility
        $selected.custody=$stream
        $stream=$null
        return $selected
    } finally {if($null -ne $stream){$stream.Dispose()}}
}
