using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using Microsoft.Win32.SafeHandles;
namespace Branespace {
// The machine-selected manager must be administrator-controlled. This checks its
// existing installation, not package trust, and never repairs ACLs or registration.
public sealed class ChocolateyTools : IDisposable {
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
    static extern SafeFileHandle CreateFileW(string path,uint access,uint share,IntPtr security,
        uint creation,uint flags,IntPtr template);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle,out Info info);
    [DllImport("advapi32.dll", SetLastError=true)]
    static extern uint GetSecurityInfo(SafeFileHandle handle,int type,uint information,
        out IntPtr owner,out IntPtr group,out IntPtr dacl,out IntPtr sacl,out IntPtr descriptor);
    [DllImport("advapi32.dll")] static extern uint GetSecurityDescriptorLength(IntPtr descriptor);
    [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr pointer);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr FindFirstStreamW(string path,int level,out StreamInfo info,uint flags);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool FindNextStreamW(IntPtr handle,out StreamInfo info);
    [DllImport("kernel32.dll")] static extern bool FindClose(IntPtr handle);
    readonly List<SafeFileHandle> held=new List<SafeFileHandle>();
    static bool Trusted(string sid,bool ancestor) {
        return sid=="S-1-5-18" || sid=="S-1-5-32-544" || (ancestor &&
            sid=="S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464");
    }
    static void CheckAccess(SafeFileHandle handle,bool ancestor,bool directory,bool logData) {
        IntPtr owner,group,dacl,sacl,descriptor;
        if(GetSecurityInfo(handle,1,5,out owner,out group,out dacl,out sacl,out descriptor)!=0)
            throw new IOException("Cannot inspect Chocolatey file permissions.");
        try {
            uint length=GetSecurityDescriptorLength(descriptor);
            if(length<20 || length>65536) throw new IOException("Unsupported manager permissions.");
            byte[] raw=new byte[length];Marshal.Copy(descriptor,raw,0,raw.Length);
            var security=new RawSecurityDescriptor(raw,0);
            if(security.Owner==null || !Trusted(security.Owner.Value,ancestor) || security.DiscretionaryAcl==null)
                throw new IOException("Chocolatey must be owned by Administrators or SYSTEM.");
            // Native ProgramData grants Write (0x116) on the parent. Retained
            // child handles prevent emptying or relocating the chain; NTFS
            // refuses reparse conversion of a nonempty directory. The manager
            // itself and its code retain the stricter read-only rule below.
            uint readOnly=0xa01200a9u | (ancestor ? 0x116u : 0u);
            foreach(GenericAce item in security.DiscretionaryAcl) {
                CommonAce ace=item as CommonAce;
                if(ace==null || ace.IsCallback) throw new IOException("Unsupported manager access rule.");
                if(ace.AceQualifier==AceQualifier.AccessDenied) continue;
                // Inherited write grants also matter for the manager's new files.
                // CREATOR OWNER resolves to the administrator creating those files;
                // existing descendants must independently have a trusted owner.
                if((item.AceFlags&AceFlags.InheritOnly)!=0 &&
                    (ancestor || ace.SecurityIdentifier.Value=="S-1-3-0")) continue;
                uint admitted=readOnly;
                // Chocolatey's own setup grants Write on existing log data, not
                // directory replacement or executable inputs. Keep that precise
                // data-only exception: inherited file rules cannot create dirs.
                if(logData && (!directory || ((ace.AceFlags&AceFlags.InheritOnly)!=0 &&
                    (ace.AceFlags&AceFlags.ObjectInherit)!=0 && (ace.AceFlags&AceFlags.ContainerInherit)==0)))
                    admitted|=0x116u;
                if(ace.AceQualifier!=AceQualifier.AccessAllowed ||
                    (!Trusted(ace.SecurityIdentifier.Value,ancestor) && ((uint)ace.AccessMask&~admitted)!=0))
                    throw new IOException("Chocolatey has ordinary-user-writable inputs.");
            }
        } finally {LocalFree(descriptor);}
    }
    static void CheckStreams(string path) {
        StreamInfo info;IntPtr search=FindFirstStreamW(path,0,out info,0);
        if(search==new IntPtr(-1)) throw new IOException("Cannot inspect manager streams.");
        try {
            do {if(info.Name!="::$DATA") throw new IOException("Named manager streams are not supported.");}
            while(FindNextStreamW(search,out info));
            if(Marshal.GetLastWin32Error()!=38) throw new IOException("Cannot finish manager stream inspection.");
        } finally {FindClose(search);}
    }
    SafeFileHandle Inspect(string path,bool directory,bool ancestor,bool logData=false) {
        SafeFileHandle handle=CreateFileW(path,0x20081,directory ? 3u : 1u,IntPtr.Zero,3,
            0x00200000u | (directory ? 0x02000000u : 0u),IntPtr.Zero);
        if(handle.IsInvalid){handle.Dispose();throw new IOException("Chocolatey inputs are unavailable.");}
        try {
            Info info;
            if(!GetFileInformationByHandle(handle,out info) || (info.Attributes&0x400)!=0 ||
                ((info.Attributes&0x10)!=0)!=directory || (!directory && info.Links!=1))
                throw new IOException("Unexpected Chocolatey filesystem object.");
            CheckAccess(handle,ancestor,directory,logData);
            if(!directory) CheckStreams(path);
            return handle;
        } catch {handle.Dispose();throw;}
    }
    void InspectTree(string root) {
        // Once every existing directory is protected, ordinary accounts cannot
        // replace descendants. Do not hold mutable package directories through
        // the manager's own transaction (it must be able to rename them).
        var pending=new Stack<string>();pending.Push(root);int entries=0;
        while(pending.Count>0) {
            string parent=pending.Pop();
            string logs=Path.Combine(root,"logs");
            bool logParent=String.Equals(parent,logs,StringComparison.OrdinalIgnoreCase) ||
                parent.StartsWith(logs+"\\",StringComparison.OrdinalIgnoreCase);
            using(Inspect(parent,true,false,logParent)) {
                foreach(string path in Directory.EnumerateFileSystemEntries(parent)) {
                    if(++entries>100000) throw new IOException("Chocolatey inventory exceeds the inspection bound.");
                    bool directory=(File.GetAttributes(path)&FileAttributes.Directory)!=0;
                    bool logData=logParent || String.Equals(path,logs,StringComparison.OrdinalIgnoreCase);
                    using(Inspect(path,directory,false,logData)) {if(directory) pending.Push(path);}
                }
            }
        }
    }
    public ChocolateyTools(string root) {
        if(String.IsNullOrEmpty(root) || root!=Path.GetFullPath(root) || root.Length<4 ||
            root[1]!=':' || root[2]!='\\' || root.Substring(2).IndexOf(':')>=0 ||
            root.IndexOfAny(new char[]{'"','\r','\n','*','?'})>=0 || root.EndsWith("\\") ||
            new DriveInfo(root.Substring(0,3)).DriveFormat!="NTFS")
            throw new IOException("Chocolatey requires an ordinary protected local directory.");
        try {
            string current=root.Substring(0,3);held.Add(Inspect(current,true,true));
            foreach(string component in root.Substring(3).Split('\\')) {
                if(component.Length==0 || component.EndsWith(".") || component.EndsWith(" "))
                    throw new IOException("Ambiguous Chocolatey installation path.");
                current=Path.Combine(current,component);held.Add(Inspect(current,true,current!=root));
            }
            InspectTree(root);
            held.Add(Inspect(Path.Combine(root,"choco.exe"),false,false));
        } catch {Dispose();throw;}
    }
    public void Dispose() {
        for(int i=held.Count-1;i>=0;--i) held[i].Dispose();held.Clear();
    }
}
}
