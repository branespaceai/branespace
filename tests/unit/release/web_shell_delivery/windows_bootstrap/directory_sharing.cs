using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;
namespace BranespaceTest {
public static class DirectorySharing {
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    struct Rename {public int Replace;public IntPtr Root;public uint Length;public char Name;}
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern SafeFileHandle CreateFileW(string path,uint access,uint share,
        IntPtr security,uint creation,uint flags,IntPtr template);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool SetFileInformationByHandle(SafeFileHandle file,int kind,IntPtr buffer,uint size);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool DeviceIoControl(SafeFileHandle handle,uint code,byte[] input,uint size,
        IntPtr output,uint outputSize,out uint returned,IntPtr overlapped);
    public static int TryJunction(string path,string target) {
        byte[] substitute=Encoding.Unicode.GetBytes(@"\??\"+target);
        byte[] display=Encoding.Unicode.GetBytes(target);
        byte[] data=new byte[16+substitute.Length+2+display.Length+2];
        Array.Copy(BitConverter.GetBytes(0xa0000003u),0,data,0,4);
        Array.Copy(BitConverter.GetBytes((ushort)(data.Length-8)),0,data,4,2);
        Array.Copy(BitConverter.GetBytes((ushort)substitute.Length),0,data,10,2);
        Array.Copy(BitConverter.GetBytes((ushort)(substitute.Length+2)),0,data,12,2);
        Array.Copy(BitConverter.GetBytes((ushort)display.Length),0,data,14,2);
        Array.Copy(substitute,0,data,16,substitute.Length);
        Array.Copy(display,0,data,18+substitute.Length,display.Length);
        using(var handle=CreateFileW(path,0x40000000,3,IntPtr.Zero,3,0x02200000,IntPtr.Zero)) {
            if(handle.IsInvalid) return Marshal.GetLastWin32Error();
            uint returned;
            return DeviceIoControl(handle,0x900a4,data,(uint)data.Length,IntPtr.Zero,0,out returned,IntPtr.Zero)
                ? 0 : Marshal.GetLastWin32Error();
        }
    }
    public static int[] Observe(string path,uint sharing) {
        if(Directory.Exists(path)||File.Exists(path)) throw new IOException("Fresh fixture required.");
        Directory.CreateDirectory(path);
        string before=Path.Combine(path,"before.txt"),after=Path.Combine(path,"after.txt");
        File.WriteAllText(before,"disposable");
        int renamed,relocation;
        try {
            using(var directory=CreateFileW(path,0x81,sharing,IntPtr.Zero,3,0x02200000,IntPtr.Zero))
            using(var file=CreateFileW(before,0xc0010000,1,IntPtr.Zero,3,0x00200000,IntPtr.Zero)) {
                if(directory.IsInvalid||file.IsInvalid) throw new IOException("Fixture handles unavailable.");
                byte[] name=Encoding.Unicode.GetBytes(after);
                int offset=(int)Marshal.OffsetOf(typeof(Rename),"Name");
                int size=Marshal.SizeOf(typeof(Rename))+name.Length;
                IntPtr info=Marshal.AllocHGlobal(size);
                try {
                    for(int i=0;i<size;++i) Marshal.WriteByte(info,i,0);
                    Marshal.WriteInt32(info,(int)Marshal.OffsetOf(typeof(Rename),"Length"),name.Length);
                    Marshal.Copy(name,0,IntPtr.Add(info,offset),name.Length);
                    renamed=SetFileInformationByHandle(file,3,info,(uint)size)?0:Marshal.GetLastWin32Error();
                } finally {Marshal.FreeHGlobal(info);}
                using(var deletion=CreateFileW(path,0x10000,7,IntPtr.Zero,3,0x02200000,IntPtr.Zero))
                    relocation=deletion.IsInvalid?Marshal.GetLastWin32Error():0;
            }
            return new[]{renamed,relocation};
        } finally {Directory.Delete(path,true);}
    }
}
}
