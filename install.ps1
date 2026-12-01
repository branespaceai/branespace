#Requires -Version 5.1
<# Generated explicit-release Windows bootstrap. The initial script/source is a
trust input; downloading a feed cannot select a signer or a command to execute. #>
[CmdletBinding()]
param([string]$ApplicationDirectory='', [string]$PayloadDirectory='',
    [ValidateSet('Install','Uninstall','Repair')][string]$Action='Install',
    [string]$RepairRequestId='')
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$uninstall=$Action -eq 'Uninstall'
$repair=$Action -eq 'Repair'
if ($repair) {
    if ($RepairRequestId -cnotmatch '\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z') {
        throw 'Repair requires the original request ID printed by the interrupted update.'
    }
} elseif ($PSBoundParameters.ContainsKey('RepairRequestId')) {
    throw 'RepairRequestId is accepted only with -Action Repair.'
}
$Channel='production'
$BaseUrl='https://branespace.ai/downloads/windows/production/0.1.0/x86_64/1'
$ExpectedVersion='0.1.0'
$ExpectedArchitecture='x86_64'
$ExpectedCompatibilitySha256='aaf5d3914b0efb7e73ffba438d3474e4f050e88748c964e49016f48b05dfbd2f'
$ExpectedArchiveSha256='eebcdce40c7d6f183acf24f8bdbd0f835cecf1e805ec3bc203633c1bb3411bd2'
[long]$ExpectedArchiveBytes=95293098
$AllowedSignerSha256=@('c64f3415a57f2d893b92976f8313c69c5d481d44f11efb7dc0c5891106c225af')
function Get-BranespaceVerifiedPayload {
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
    [Parameter(Mandatory=$true)][ValidateSet('x86_64')][string]$ExpectedArchitecture,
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
if (-not ('Branespace.WindowsDownloadInputs' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
namespace Branespace {
public sealed class WindowsDownloadInputs : IDisposable {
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
    public WindowsDownloadInputs(string directory) {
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

$inputs = New-Object Branespace.WindowsDownloadInputs($Directory)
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
        ')","architecture":"(?<architecture>x86_64)","compatibility_sha256":"(?<compatibility>' + $hex +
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

}
if ($env:OS -cne 'Windows_NT') {throw 'Use the Windows PowerShell installer on Windows.'}
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
try {
    $principal=[Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this installation from an administrator PowerShell window. Branespace instances run under their ordinary accounts.'
    }
} finally {$identity.Dispose()}
if (-not ('Branespace.BootstrapStaging' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
namespace Branespace {
// Bootstrap-owned inert download files. No executable is launched here.
public sealed class BootstrapStaging : IDisposable {
    [StructLayout(LayoutKind.Sequential)] struct Info {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [StructLayout(LayoutKind.Sequential)] struct Security {
        public uint Length; public IntPtr Descriptor; public int Inherit;
    }
    [StructLayout(LayoutKind.Sequential)] struct SystemInfo {
        public ushort Architecture, Reserved; public uint PageSize;
        public IntPtr Minimum, Maximum; public UIntPtr Active;
        public uint Count, Type, Granularity; public ushort Level, Revision;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFileW(string path, uint access, uint share,
        IntPtr security, uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true, EntryPoint="CreateFileW")]
    static extern SafeFileHandle CreateOwnedFile(string path, uint access, uint share,
        ref Security security, uint creation, uint flags, IntPtr template);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool CreateDirectoryW(string path, ref Security security);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle, out Info info);
    [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr memory);
    [DllImport("kernel32.dll")] static extern void GetNativeSystemInfo(out SystemInfo info);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool ConvertStringSecurityDescriptorToSecurityDescriptorW(string text, uint revision,
        out IntPtr descriptor, IntPtr size);
    readonly List<SafeFileHandle> held = new List<SafeFileHandle>();
    public string Root { get; private set; }
    public static bool SupportedHost() {
        SystemInfo info; GetNativeSystemInfo(out info);
        return Environment.Is64BitProcess && info.Architecture == 9;
    }
    static Security SecurityDescriptor() {
        IntPtr descriptor;
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(
            "O:BAG:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)", 1, out descriptor, IntPtr.Zero))
            throw new IOException("Cannot prepare installer file permissions.");
        return new Security {Length=(uint)Marshal.SizeOf(typeof(Security)), Descriptor=descriptor};
    }
    void LockDirectory(string path) {
        // Keep ancestors immovable, while allowing the installer to rename
        // children (including its completion receipt) in the same directory.
        SafeFileHandle handle=CreateFileW(path,0x81,3,IntPtr.Zero,3,0x02200000,IntPtr.Zero);
        if (handle.IsInvalid) {handle.Dispose();throw new IOException("Cannot retain the installation directory.");}
        held.Add(handle);
        Info info;
        if (!GetFileInformationByHandle(handle,out info) || (info.Attributes & 0x410) != 0x10)
            throw new IOException("Unexpected installation directory object.");
    }
    public BootstrapStaging() {
        string parent=Path.GetFullPath(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles)).TrimEnd('\\');
        if (parent.Length < 4 || parent[1] != ':' || parent[2] != '\\' ||
            new DriveInfo(parent.Substring(0,3)).DriveFormat != "NTFS")
            throw new IOException("Select a supported native Program Files volume.");
        try {
            string current=parent.Substring(0,3);
            LockDirectory(current);
            foreach (string component in parent.Substring(3).Split('\\')) {
                if (component.Length == 0 || component == "." || component == "..")
                    throw new IOException("Unexpected Program Files path.");
                current=Path.Combine(current,component);LockDirectory(current);
            }
            Root=Path.Combine(parent,"BranespaceInstaller-"+Guid.NewGuid().ToString("N"));
            Security security=SecurityDescriptor();
            try {
                if (!CreateDirectoryW(Root,ref security)) throw new IOException("Cannot create a fresh installer workspace.");
            } finally {LocalFree(security.Descriptor);}
            LockDirectory(Root);
        } catch {Dispose();throw;}
    }
    public FileStream Create(string name) {
        if (held.Count == 0 || (name != "payload.json" && name != "payload.cat" &&
            name != "application.zip" && name != "BranespaceInstaller.exe" && name != "nuget.exe" &&
            name != "NuGet.Config" && !System.Text.RegularExpressions.Regex.IsMatch(name,
            @"\Abranespace\.[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:\.[1-9][0-9]{0,3}|-(?:alpha|beta|rc)[0-9]{4}r[0-9]{4})\.nupkg\z")))
            throw new IOException("Unsupported installer file.");
        Security security=SecurityDescriptor();
        SafeFileHandle handle=null;
        try {
            handle=CreateOwnedFile(Path.Combine(Root,name),0x40000000,0,ref security,1,0x00200080,IntPtr.Zero);
            if (handle.IsInvalid) {handle.Dispose();throw new IOException("Cannot create a fresh installer input.");}
            try {return new FileStream(handle,FileAccess.Write,65536,false);}
            catch {handle.Dispose();throw;}
        } finally {LocalFree(security.Descriptor);}
    }
    public void Dispose() {
        for (int i=held.Count-1;i>=0;--i) held[i].Dispose();
        held.Clear();
    }
}
}

'@
}
if (-not [Branespace.BootstrapStaging]::SupportedHost()) {throw 'This download requires 64-bit PowerShell on Windows x64.'}
if (-not $ApplicationDirectory) {$ApplicationDirectory=Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Branespace'}
if ($ApplicationDirectory -cne [IO.Path]::GetFullPath($ApplicationDirectory) -or
    $ApplicationDirectory -match '["\r\n]' -or $ApplicationDirectory.EndsWith('\')) {
    throw 'Choose an absolute application directory without a trailing separator.'
}
if ($Action -eq 'Install' -and -not [IO.Directory]::Exists($ApplicationDirectory)) {
    # The packaged vector index imports this system DLL. Check the host without
    # loading code into the administrator's PowerShell process.
    $cppRuntime=[IO.Path]::Combine([Environment]::SystemDirectory,'msvcp140.dll')
    if (-not [IO.File]::Exists($cppRuntime)) {
        throw ('Branespace needs the Microsoft Visual C++ v14 Redistributable (x64). ' +
            'Windows is missing MSVCP140.dll. Download https://aka.ms/vc14/vc_redist.x64.exe ' +
            'from Microsoft, run it, and choose Install or Repair. Then rerun this Branespace installation. ' +
            'For an offline PC, transfer the Microsoft installer from another computer.')
    }
}
if ($PayloadDirectory) {$PayloadDirectory=[IO.Path]::GetFullPath($PayloadDirectory)}
$staging=$null;$verified=$null;$process=$null;$client=$null;$handler=$null
$nativeCompleted=$false;$workspace=''
$deliveryInputs=[Collections.Generic.List[IDisposable]]::new()
$temporaryNames=[Collections.Generic.List[string]]::new()
$request=if ($repair) {$RepairRequestId} else {[guid]::NewGuid().ToString()}
function Copy-BranespaceInput([string]$name,[long]$maximum,[long]$exact=0) {
    $source=$null;$output=$null;$response=$null;$cancel=[Threading.CancellationTokenSource]::new()
    try {
        $cancel.CancelAfter(600000)
        $output=$staging.Create($name)
        if ($PayloadDirectory) {
            $source=[IO.File]::Open((Join-Path $PayloadDirectory $name),[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        } else {
            $response=$client.GetAsync(($BaseUrl+'/'+$name),[Net.Http.HttpCompletionOption]::ResponseHeadersRead,$cancel.Token).GetAwaiter().GetResult()
            if ([int]$response.StatusCode -ne 200) {throw 'The release server did not return the selected file; redirects are not accepted.'}
            if ($null -ne $response.Content.Headers.ContentLength -and $response.Content.Headers.ContentLength -gt $maximum) {throw 'The release file exceeds its expected size.'}
            $source=$response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        }
        $buffer=[byte[]]::new(65536);$total=[long]0
        while ($true) {
            $count=$source.ReadAsync($buffer,0,$buffer.Length,$cancel.Token).GetAwaiter().GetResult()
            if ($count -eq 0) {break}
            if ($count -gt ($maximum-$total)) {throw 'The release file exceeds its expected size.'}
            $output.Write($buffer,0,$count);$total+=$count
        }
        if ($total -eq 0 -or ($exact -gt 0 -and $total -ne $exact)) {throw 'The release file is incomplete.'}
        $output.Flush($true)
    } finally {
        if ($null -ne $source) {$source.Dispose()}
        if ($null -ne $output) {$output.Dispose()}
        if ($null -ne $response) {$response.Dispose()}
        $cancel.Dispose()
    }
}
try {
    $staging=[Branespace.BootstrapStaging]::new();$workspace=$staging.Root
    if (-not $PayloadDirectory) {
        Add-Type -AssemblyName System.Net.Http
        $handler=[Net.Http.HttpClientHandler]::new()
        $handler.AllowAutoRedirect=$false;$handler.UseCookies=$false;$handler.UseDefaultCredentials=$false
        $handler.Credentials=$null;$handler.PreAuthenticate=$false
        $handler.SslProtocols=[Security.Authentication.SslProtocols]::Tls12
        $client=[Net.Http.HttpClient]::new($handler)
        $client.Timeout=[TimeSpan]::FromSeconds(30)
    }
    Write-Host ('Acquiring Branespace '+$ExpectedVersion+' ('+$Channel+').')
    Copy-BranespaceInput 'payload.json' 4096

    Copy-BranespaceInput 'payload.cat' 16777216
    Copy-BranespaceInput 'BranespaceInstaller.exe' 67108864
    if (-not $uninstall) {Copy-BranespaceInput 'application.zip' $ExpectedArchiveBytes $ExpectedArchiveBytes}
    $verificationInputs=@{Directory=$workspace;ExpectedVersion=$ExpectedVersion;ExpectedArchitecture=$ExpectedArchitecture
        ExpectedCompatibilitySha256=$ExpectedCompatibilitySha256;ExpectedArchiveSha256=$ExpectedArchiveSha256
        ExpectedArchiveBytes=$ExpectedArchiveBytes;AllowedSignerSha256=$AllowedSignerSha256;RetainInputs=$true;InstallerOnly=$uninstall}
    $verified=Get-BranespaceVerifiedPayload @verificationInputs
    $scope=if ($uninstall) {'installer'} else {'payload'}
    if (-not $verified.verified -or $verified.scope -cne $scope -or $null -eq $verified.custody) {throw 'Native verification did not retain the selected inputs.'}

    $operation=if ($uninstall) {'remove'} elseif ($repair) {'repair'} elseif ([IO.Directory]::Exists($ApplicationDirectory)) {'update'} else {'install'}
    $arguments=@($operation,$ApplicationDirectory,$request)
    if (-not $uninstall) {$arguments+=@($ExpectedVersion,$ExpectedArchitecture,
        $ExpectedCompatibilitySha256,$ExpectedArchiveSha256,[string]$ExpectedArchiveBytes)+$AllowedSignerSha256}
    # Only the application path needs quoting beyond inert ASCII coordinates;
    # its trailing slash and quote/control characters were rejected above.
    $start=[Diagnostics.ProcessStartInfo]::new()
    $start.FileName=Join-Path $workspace 'BranespaceInstaller.exe'
    $start.Arguments=($arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    $start.WorkingDirectory=[Environment]::SystemDirectory
    $start.UseShellExecute=$false;$start.CreateNoWindow=$true
    $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
    Write-Host ('Running authenticated Branespace '+$operation+'.')
    $process=[Diagnostics.Process]::Start($start)
    # The native command emits only fixed phase/status lines and a request UUID;
    # ordinary participants never forward private data through these streams.
    $output=$process.StandardOutput.ReadToEndAsync();$errors=$process.StandardError.ReadToEndAsync()
    # Native phase waits remain bounded. A verified backup can legitimately take
    # longer than ten minutes; observing it must not impose a total file-size limit.
    # Cancelling this observer never kills or retries an uncertain native update.
    while (-not $process.WaitForExit(10000)) {
        Write-Progress -Id 1 -Activity ('Branespace '+$operation) -Status 'Waiting for the authenticated installer to finish.'
    }
    if (-not $output.Wait(2000) -or -not $errors.Wait(2000)) {throw 'Installer output did not settle; retain this attempt for inspection.'}
    if ($process.ExitCode -ne 0) {throw ('Native installer exit '+$process.ExitCode+': '+$errors.Result.Trim())}
    $expected=if ($uninstall) {'removal-complete-instance-data-retained'} elseif ($repair) {'update-repair-complete'} elseif ($operation -ceq 'install') {'installation-complete'} else {'update-complete'}
    if (($output.Result -split '\r?\n') -cnotcontains $expected) {throw 'Installer did not confirm completion; retain this attempt for inspection.'}
    $nativeCompleted=$true
    Write-Host ('Branespace '+$ExpectedVersion+' '+$(if ($uninstall) {'removed; instance data retained.'} elseif ($repair) {'repaired.'} elseif ($operation -ceq 'install') {'installed.'} else {'updated.'}))
    [pscustomobject]@{completed=$true;operation=$operation;request_id=$request;version=$ExpectedVersion;architecture=$ExpectedArchitecture;application=$ApplicationDirectory}

} catch {
    if ($workspace) {Write-Warning ('Installer files retained at '+$workspace+'. Request '+$request+'.')}
    throw
} finally {
    Write-Progress -Id 1 -Activity 'Branespace installation' -Completed
    # Closing observation handles must never terminate an uncertain native update.
    if ($null -ne $process) {$process.Dispose()}
    if ($null -ne $verified -and $null -ne $verified.custody) {$verified.custody.Dispose()}
    for ($i=$deliveryInputs.Count-1;$i -ge 0;--$i) {$deliveryInputs[$i].Dispose()}
    if ($null -ne $staging) {$staging.Dispose()}
    if ($null -ne $client) {$client.Dispose()}
    if ($null -ne $handler) {$handler.Dispose()}
    if ($nativeCompleted) {
        try {
            foreach ($name in @('payload.json','payload.cat','BranespaceInstaller.exe','application.zip')) {[IO.File]::Delete((Join-Path $workspace $name))}
            foreach ($name in $temporaryNames) {[IO.File]::Delete((Join-Path $workspace $name))}
            [IO.Directory]::Delete($workspace)
        } catch {Write-Warning ('Installation completed; temporary installer files remain at '+$workspace+'.')}
    }

}
