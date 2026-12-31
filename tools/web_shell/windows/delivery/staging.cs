using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
namespace Branespace {
// V3 can still be loaded in PowerShell.
public sealed class BootstrapStagingV4 : IDisposable {
    // USearch prerequisite. Read metadata only.
    public static readonly Version MinimumCppRuntime = new Version("14.44.35228");
    public static bool HasCppRuntime() {
        try {
            var file = System.Diagnostics.FileVersionInfo.GetVersionInfo(
                Path.Combine(Environment.SystemDirectory, "msvcp140.dll"));
            return new Version(file.FileMajorPart, file.FileMinorPart, file.FileBuildPart) >= MinimumCppRuntime;
        } catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (System.ComponentModel.Win32Exception) { return false; }
    }

    [StructLayout(LayoutKind.Sequential)] struct Info {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [StructLayout(LayoutKind.Sequential)] struct Security {
        public uint Length; public IntPtr Descriptor; public int Inherit;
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
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool IsWow64Process2(IntPtr process,out ushort processMachine,out ushort nativeMachine);
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool ConvertStringSecurityDescriptorToSecurityDescriptorW(string text, uint revision,
        out IntPtr descriptor, IntPtr size);
    readonly List<SafeFileHandle> held = new List<SafeFileHandle>();
    public string Root { get; private set; }
    public static bool SupportedHost(string architecture) {
        ushort process, native;
        if (!Environment.Is64BitProcess ||
            !IsWow64Process2(GetCurrentProcess(),out process,out native) || process != 0) return false;
        return (architecture == "x86_64" && native == 0x8664) ||
               (architecture == "arm64" && native == 0xaa64);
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
    public BootstrapStagingV4() {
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
        if (held.Count == 0 || (name != "payload.json" && name != "payload.cat" && name != "install.ps1" &&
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
