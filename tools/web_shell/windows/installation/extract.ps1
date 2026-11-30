# Embedded installer worker, never loaded from a downloaded or user-selected file.
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$PSModuleAutoLoadingPreference='None'
$archive=$null; $stream=$null; $phase='inputs'
try {
    [Console]::Out.Write("extraction-inputs`n")
    $null=[Reflection.Assembly]::Load('System.IO.Compression, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089')
    [Console]::Out.Write("extraction-library`n")
    $root=$env:BRANESPACE_EXTRACT_ROOT
    if ($root -cnotmatch '\A[A-Za-z]:\\' -or $root.Contains('/') -or $root.EndsWith('\') -or
        $env:BRANESPACE_ARCHIVE_HANDLE -cnotmatch '\A[1-9][0-9]{0,19}\z') {throw 'inputs'}
    $handle=[Microsoft.Win32.SafeHandles.SafeFileHandle]::new([IntPtr]([long]$env:BRANESPACE_ARCHIVE_HANDLE),$false)
    $stream=[IO.FileStream]::new($handle,[IO.FileAccess]::Read,65536,$false)
    $archive=[IO.Compression.ZipArchive]::new($stream,[IO.Compression.ZipArchiveMode]::Read,$true)
    $phase='inventory'
    [Console]::Out.Write("extraction-inventory`n")
    # Application-package inventory only. These are not user-file admission limits.
    if ($archive.Entries.Count -lt 1 -or $archive.Entries.Count -gt 100000) {throw 'inventory'}
    $entries=[Collections.Generic.Dictionary[string,object]]::new([StringComparer]::OrdinalIgnoreCase)
    $total=[long]0; $files=0
    foreach ($entry in $archive.Entries) {
        $name=$entry.FullName
        if ($name.Length -gt 4096 -or $name.Contains('\') -or $name.StartsWith('/')) {throw 'name'}
        $directory=$name.EndsWith('/')
        if ($directory) {$name=$name.Substring(0,$name.Length-1)}
        $parts=$name.Split('/')
        if ($parts.Count -gt 64) {throw 'depth'}
        $prefix=''
        for ($i=0;$i -lt $parts.Count;$i++) {
            $part=$parts[$i]
            if ($part.Length -lt 1 -or $part.Length -gt 255 -or $part -match '[\x00-\x1f<>:"|?*~]' -or
                $part.EndsWith('.') -or $part.EndsWith(' ') -or
                $part -match '\A(?i:CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])(?:\.|\z)') {throw 'name'}
            if ($prefix.Length) {$prefix+='/'}; $prefix+=$part
            $last=$i -eq $parts.Count-1
            $isDirectory=(-not $last) -or $directory
            if ($entries.ContainsKey($prefix)) {
                $known=$entries[$prefix]
                if ($known.name -cne $prefix -or -not $known.directory -or -not $isDirectory -or
                    ($last -and $known.explicit)) {throw 'collision'}
                if ($last) {$known.explicit=$true}
            } else {
                if ($entries.Count -ge 200000) {throw 'inventory'}
                $entries.Add($prefix,@{name=$prefix;directory=$isDirectory;explicit=$last;entry=$null})
            }
        }
        $kind=($entry.ExternalAttributes -shr 16) -band 0xf000
        if (($directory -and $kind -notin @(0,0x4000)) -or
            (-not $directory -and $kind -notin @(0,0x8000)) -or
            ($entry.ExternalAttributes -band 0x440) -or
            (($entry.ExternalAttributes -band 0x10) -and -not $directory) -or
            $entry.Length -lt 0 -or ($directory -and $entry.Length -ne 0)) {throw 'type'}
        if (-not $directory) {
            if ($total -gt [long]::MaxValue-$entry.Length) {throw 'size'}
            $total+=$entry.Length; $files++
            $entries[$name].entry=$entry
        }
    }
    if ($files -eq 0) {throw 'inventory'}
    $drive=[IO.DriveInfo]::new($root.Substring(0,3))
    if ($total -gt $drive.AvailableFreeSpace) {throw 'space'}
    $phase='materialization'
    [Console]::Out.Write("extraction-materialization`n")
    $privateDirectory=[Security.AccessControl.DirectorySecurity]::new()
    $privateDirectory.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
    $privateFile=[Security.AccessControl.FileSecurity]::new()
    $privateFile.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
    # The native parent created and holds this empty private directory and its
    # protected ancestors. No ordinary user may insert a link or destination.
    $nativeRoot='\\?\'+$root
    if ([IO.Directory]::GetFileSystemEntries($nativeRoot).Length -ne 0) {throw 'existing'}
    $ordered=[string[]]@($entries.Keys)
    [Array]::Sort($ordered,[StringComparer]::Ordinal)
    foreach ($name in $ordered) {
        $item=$entries[$name]
        if ($item.directory) {
            $null=[IO.Directory]::CreateDirectory($nativeRoot+'\'+$item.name.Replace('/','\'),$privateDirectory)
        }
    }
    $buffer=[byte[]]::new(65536)
    foreach ($name in $ordered) {
        $item=$entries[$name]
        if ($item.directory) {continue}
        $source=$null; $target=$null
        try {
            $source=$item.entry.Open()
            $target=[IO.FileStream]::new($nativeRoot+'\'+$item.name.Replace('/','\'),[IO.FileMode]::CreateNew,
                [Security.AccessControl.FileSystemRights]::FullControl,[IO.FileShare]::None,65536,
                [IO.FileOptions]::SequentialScan,$privateFile)
            $copied=[long]0
            while (($count=$source.Read($buffer,0,$buffer.Length)) -gt 0) {
                if ($copied -gt $item.entry.Length-$count) {throw 'length'}
                $target.Write($buffer,0,$count); $copied+=$count
            }
            if ($copied -ne $item.entry.Length) {throw 'length'}
            $target.Flush($true)
        } finally {
            if ($null -ne $target) {$target.Dispose()}
            if ($null -ne $source) {$source.Dispose()}
        }
    }
    # Confirm the complete tree before sharing any entry. Never descend a link.
    $pending=[Collections.Generic.Stack[string]]::new();$pending.Push($nativeRoot)
    $seen=0
    while ($pending.Count) {
        foreach ($path in [IO.Directory]::GetFileSystemEntries($pending.Pop())) {
            $name=$path.Substring($nativeRoot.Length+1).Replace('\','/')
            $attributes=[int][IO.File]::GetAttributes($path)
            if (($attributes -band 0x440) -or -not $entries.ContainsKey($name)) {throw 'tree'}
            $item=$entries[$name];$directory=($attributes -band 0x10) -ne 0
            if ($item.name -cne $name -or $item.directory -ne $directory) {throw 'tree'}
            if ($directory) {$pending.Push($path)}
            elseif ([IO.FileInfo]::new($path).Length -ne $item.entry.Length) {throw 'length'}
            $seen++
        }
    }
    if ($seen -ne $entries.Count) {throw 'tree'}
    $phase='access'
    [Console]::Out.Write("extraction-access`n")
    foreach ($name in $ordered) {
        $item=$entries[$name]
        $path=$nativeRoot+'\'+$item.name.Replace('/','\')
        # Persist clears a security object's modified flags: use one per entry.
        $acl=if ($item.directory) {[Security.AccessControl.DirectorySecurity]::new()} else {[Security.AccessControl.FileSecurity]::new()}
        $acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)')
        if ($item.directory) {[IO.Directory]::SetAccessControl($path,$acl)}
        else {[IO.File]::SetAccessControl($path,$acl)}
    }
    # The parent alone admits the root's shared read-only profile after this
    # process exits successfully and its original payload custody is current.
    [Console]::Out.Write("branespace-extracted-v1`n")
} catch {
    [Console]::Error.WriteLine('extraction-'+$phase+'-failed line='+$_.InvocationInfo.ScriptLineNumber+' type='+$_.Exception.GetType().Name+' code='+$_.Exception.HResult)
    exit 75
} finally {
    if ($null -ne $archive) {$archive.Dispose()}
    if ($null -ne $stream) {$stream.Dispose()}
}
