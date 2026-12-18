#Requires -Version 5.1
<#
Read-only Windows acquisition verification. Call only from trusted bootstrap code.
RetainInputs returns live native custody for an in-process trusted bootstrap;
that caller must dispose it. The default result retains no handles.
InstallerOnly authenticates the native installer for removal; it does not verify
the archive and its observation cannot authorize installation or candidate use.
The caller supplies its selected release and signer policy; payloads cannot supply
trust roots. This script downloads, extracts, installs and executes nothing.
A returned observation does not authorize later use of reopened paths: the native
installation owner must retain or reacquire verified custody before replacement.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Directory,
    [Parameter(Mandatory=$true)][string]$ExpectedVersion,
    [Parameter(Mandatory=$true)][ValidateSet('x86_64','arm64')][string]$ExpectedArchitecture,
    [Parameter(Mandatory=$true)][string]$ExpectedCompatibilitySha256,
    [Parameter(Mandatory=$true)][string]$ExpectedArchiveSha256,
    [Parameter(Mandatory=$true)][long]$ExpectedArchiveBytes,
    [Parameter(Mandatory=$true)][string[]]$AllowedSignerSha256,
    [switch]$RetainInputs,
    [switch]$InstallerOnly
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:OS -cne 'Windows_NT') { throw 'Windows native verification is required.' }
$hex = '[0-9a-f]{64}'
$version = '(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})(?:(?:a|b|rc)[1-9][0-9]{0,3})?'
if ($ExpectedVersion -cnotmatch "\A$version\z" -or
    $ExpectedCompatibilitySha256 -cnotmatch "\A$hex\z" -or
    $ExpectedArchiveSha256 -cnotmatch "\A$hex\z" -or $ExpectedArchiveBytes -lt 1 -or
    $AllowedSignerSha256.Count -lt 1 -or $AllowedSignerSha256.Count -gt 8 -or
    @($AllowedSignerSha256 | Select-Object -Unique).Count -ne $AllowedSignerSha256.Count) {
    throw 'Select exact release coordinates and an explicit signer policy.'
}
foreach ($pin in $AllowedSignerSha256) {
    if ($pin -cnotmatch "\A$hex\z") { throw 'The signer policy contains an invalid certificate pin.' }
}

# Hold selected ancestors, catalog and executable without write/delete sharing.
# Acquire and rehash the manifest after the native catalog reader returns.
# Native object checks reject reparse points,
# hard links and named streams. This is not isolation from host administrators.
# Earlier installers can leave a class without IsExecutableFor in this session.
if (-not ('Branespace.WindowsDownloadInputsV2' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
namespace Branespace {
public sealed class WindowsDownloadInputsV2 : IDisposable {
    [StructLayout(LayoutKind.Sequential)] struct Info {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct StreamInfo {
        public long Size;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=296)] public string Name;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFileW(string path, uint access, uint share,
        IntPtr security, uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle, out Info info);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern uint GetFileType(SafeFileHandle handle);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr FindFirstStreamW(string path, int level, out StreamInfo info, uint flags);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool FindNextStreamW(IntPtr handle, out StreamInfo info);
    [DllImport("kernel32.dll")] static extern bool FindClose(IntPtr handle);
    readonly List<IDisposable> owned = new List<IDisposable>();
    public string Root { get; private set; }
    public WindowsDownloadInputsV2(string directory) {
        Root = Path.GetFullPath(directory).TrimEnd('\\');
        if (Root.Length < 3 || !Char.IsLetter(Root[0]) || Root[1] != ':' || Root[2] != '\\' ||
            Root.Substring(2).IndexOf(':') >= 0 || Root.IndexOfAny(new char[]{'*','?'}) >= 0)
            throw new IOException("Select an ordinary local acquisition directory.");
        try {
            string current = Root.Substring(0, 3);
            Lock(current, true);
            foreach (string part in Root.Substring(3).Split('\\')) {
                if (part.Length == 0 || part.EndsWith(".") || part.EndsWith(" "))
                    throw new IOException("Ambiguous acquisition path.");
                current = Path.Combine(current, part);
                Lock(current, true);
            }
        } catch { Dispose(); throw; }
    }
    SafeFileHandle Lock(string path, bool directory) {
        // Directory holds exclude relocation, not normal child publication.
        // File inputs remain read-only with no write/delete sharing.
        SafeFileHandle h = CreateFileW(path, directory ? 0x81u : 0x80000000u,
            directory ? 3u : 1u, IntPtr.Zero, 3, 0x00200000u | (directory ? 0x02000000u : 0u), IntPtr.Zero);
        if (h.IsInvalid) { h.Dispose(); throw new IOException("Acquisition input is unavailable."); }
        owned.Add(h);
        Info info;
        if (!GetFileInformationByHandle(h, out info) || GetFileType(h) != 1 ||
            (info.Attributes & 0x400) != 0 || ((info.Attributes & 0x10) != 0) != directory ||
            (!directory && info.Links != 1)) throw new IOException("Unsupported acquisition object.");
        return h;
    }
    public FileStream Open(string name, long maximum) {
        if (name != "payload.json" && name != "payload.cat" &&
            name != "application.zip" && name != "BranespaceInstaller.exe")
            throw new IOException("Unsupported acquisition input.");
        string path = Path.Combine(Root, name);
        SafeFileHandle h = Lock(path, false);
        StreamInfo info;
        IntPtr search = FindFirstStreamW(path, 0, out info, 0);
        if (search == new IntPtr(-1)) throw new IOException("Cannot inspect input streams.");
        try {
            do {
                if (info.Name != "::$DATA") throw new IOException("Named streams are not admitted.");
            } while (FindNextStreamW(search, out info));
            if (Marshal.GetLastWin32Error() != 38) throw new IOException("Cannot finish stream inspection.");
        } finally { FindClose(search); }
        FileStream stream = new FileStream(h, FileAccess.Read, 65536, false);
        owned.Add(stream);
        if (stream.Length < 1 || stream.Length > maximum) throw new IOException("Input size is invalid.");
        return stream;
    }
    // Verify the actual held desktop installer, independently of its signed manifest label.
    public static bool IsExecutableFor(FileStream image, string architecture) {
        using (BinaryReader reader = new BinaryReader(image, System.Text.Encoding.UTF8, true)) {
            image.Position = 0;
            if (image.Length < 64 || reader.ReadUInt16() != 0x5a4d) return false;
            image.Position = 60;
            long offset = reader.ReadUInt32();
            if (offset < 64 || offset > image.Length - 26) return false;
            image.Position = offset;
            if (reader.ReadUInt32() != 0x4550) return false;
            ushort machine = reader.ReadUInt16();
            image.Position = offset + 22;
            ushort flags = reader.ReadUInt16();
            return (flags & 0x2002) == 2 && reader.ReadUInt16() == 0x20b &&
                ((architecture == "x86_64" && machine == 0x8664) || (architecture == "arm64" && machine == 0xaa64));
        }
    }
    public void Dispose() {
        for (int i=owned.Count-1; i>=0; i--) owned[i].Dispose();
        owned.Clear();
    }
}
}
'@
}

function Get-StreamDigest([System.IO.Stream]$Stream) {
    $hash = [System.Security.Cryptography.SHA256]::Create()
    try {
        $Stream.Position = 0
        return [BitConverter]::ToString($hash.ComputeHash($Stream)).Replace('-', '').ToLowerInvariant()
    } finally { $hash.Dispose() }
}
function Assert-Signer($Signature) {
    if ($null -eq $Signature -or $Signature.Status -ne 'Valid' -or
        $Signature.SignatureType -ne 'Authenticode' -or $null -eq $Signature.SignerCertificate) {
        throw 'Native Authenticode verification failed.'
    }
    $hash = [System.Security.Cryptography.SHA256]::Create()
    try {
        $pin = [BitConverter]::ToString($hash.ComputeHash($Signature.SignerCertificate.RawData)).Replace('-', '').ToLowerInvariant()
    } finally { $hash.Dispose() }
    if ($AllowedSignerSha256 -cnotcontains $pin) { throw 'The signing certificate is not allowed.' }
    return $pin
}

$inputs = New-Object Branespace.WindowsDownloadInputsV2($Directory)
$retained = $false
try {
    $catalogStream = $inputs.Open('payload.cat', 16777216)
    $archiveStream = $null
    if (-not $InstallerOnly) {$archiveStream = $inputs.Open('application.zip', $ExpectedArchiveBytes)}
    $installerStream = $inputs.Open('BranespaceInstaller.exe', 67108864)
    $manifestPath = Join-Path $inputs.Root 'payload.json'
    $catalogPath = Join-Path $inputs.Root 'payload.cat'
    $installerPath = Join-Path $inputs.Root 'BranespaceInstaller.exe'
    $catalogSigner = Assert-Signer (Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $catalogPath)
    $catalog = Microsoft.PowerShell.Security\Test-FileCatalog -CatalogFilePath $catalogPath -Path $manifestPath -Detailed
    # Windows PowerShell 5.1's catalog reader conflicts with a held read handle.
    # Its manifest read is not trusted: the immutable signed catalog supplies the
    # digest, compared again below against bytes held through parsing and use.
    $manifestStream = $inputs.Open('payload.json', 4096)
    if ($catalog.Status -ne 'Valid' -or $catalog.HashAlgorithm -ne 'SHA256' -or
        $catalog.CatalogItems.Count -ne 1 -or $catalog.PathItems.Count -ne 1 -or
        -not $catalog.CatalogItems.ContainsKey('payload.json') -or
        $catalog.CatalogItems['payload.json'].ToLowerInvariant() -cne (Get-StreamDigest $manifestStream)) {
        throw 'The signed catalog does not authenticate exactly the payload manifest.'
    }
    if ((Assert-Signer $catalog.Signature) -cne $catalogSigner) { throw 'Catalog signer changed.' }
    $manifestStream.Position = 0
    $raw = New-Object byte[] ([int]$manifestStream.Length)
    $offset = 0
    while ($offset -lt $raw.Length) {
        $count = $manifestStream.Read($raw, $offset, $raw.Length - $offset)
        if ($count -eq 0) { throw 'Incomplete manifest.' }
        $offset += $count
    }
    $text = (New-Object System.Text.UTF8Encoding($false, $true)).GetString($raw)
    # A canonical closed JSON object avoids duplicate/case-folded property keys
    # and keeps this bootstrap compatible with Windows PowerShell 5.1.
    $pattern = '\A\{"schema":"branespace\.windows_download\.v1","version":"(?<version>' + $version +
        ')","architecture":"(?<architecture>x86_64|arm64)","compatibility_sha256":"(?<compatibility>' + $hex +
        ')","archive_sha256":"(?<archive>' + $hex + ')","archive_bytes":(?<archiveBytes>[1-9][0-9]{0,18}),' +
        '"installer_sha256":"(?<installer>' + $hex + ')","installer_bytes":(?<installerBytes>[1-9][0-9]{0,18})\}\n\z'
    $matched = [regex]::Match($text, $pattern, [Text.RegularExpressions.RegexOptions]::CultureInvariant)
    if (-not $matched.Success) { throw 'The payload manifest is invalid.' }
    $fields = $matched.Groups
    if ($fields['version'].Value -cne $ExpectedVersion -or
        $fields['architecture'].Value -cne $ExpectedArchitecture -or
        $fields['compatibility'].Value -cne $ExpectedCompatibilitySha256 -or
        $fields['archive'].Value -cne $ExpectedArchiveSha256 -or
        [long]$fields['archiveBytes'].Value -ne $ExpectedArchiveBytes -or
        (-not $InstallerOnly -and ($archiveStream.Length -ne $ExpectedArchiveBytes -or
            (Get-StreamDigest $archiveStream) -cne $ExpectedArchiveSha256)) -or
        [long]$fields['installerBytes'].Value -ne $installerStream.Length -or
        -not [Branespace.WindowsDownloadInputsV2]::IsExecutableFor($installerStream,$ExpectedArchitecture) -or
        (Get-StreamDigest $installerStream) -cne $fields['installer'].Value) {
        throw 'The payload differs from the selected release.'
    }
    $installerSigner = Assert-Signer (Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $installerPath)
    $observation = [pscustomobject]@{
        schema = 'branespace.windows_download_observation.v1'
        qualified = $false
        verified = $true
        scope = $(if ($InstallerOnly) {'installer'} else {'payload'})
        version = $ExpectedVersion
        architecture = $ExpectedArchitecture
        compatibility_sha256 = $ExpectedCompatibilitySha256
        archive_sha256 = $ExpectedArchiveSha256
        archive_bytes = $ExpectedArchiveBytes
        installer_sha256 = $fields['installer'].Value
        manifest_sha256 = (Get-StreamDigest $manifestStream)
        catalog_sha256 = (Get-StreamDigest $catalogStream)
        catalog_signer_sha256 = $catalogSigner
        installer_signer_sha256 = $installerSigner
    }
    if ($RetainInputs) {
        $observation | Add-Member -NotePropertyName custody -NotePropertyValue $inputs
        $retained = $true
    }
    $observation
} finally { if (-not $retained) { $inputs.Dispose() } }
