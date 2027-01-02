// Shared by graphical Setup and the PowerShell installers.
namespace Branespace {
using System;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32;

public static class WindowsHostV1 {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WindowsInfo {
        public int Size, Major, Minor, Build, Platform;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string ServicePack;
        public ushort ServiceMajor, ServiceMinor, Suite;
        public byte Product, Reserved;
    }
    [DllImport("ntdll.dll")] static extern int RtlGetVersion(ref WindowsInfo info);

    static bool SupportsWindows(Version version, byte product, RegistryValueKind kind, string installationType,
                                Version minimum, Version maximumExclusive, int[] serverDesktopBuilds) {
        if (product == 1) return version >= minimum && version < maximumExclusive;
        return product == 3 && version.Major == 10 && version.Minor == 0 &&
            Array.IndexOf(serverDesktopBuilds, version.Build) >= 0 &&
            kind == RegistryValueKind.String && installationType == "Server";
    }

    public static void CheckWindows(Version minimum, Version maximumExclusive, int[] serverDesktopBuilds) {
        var info = new WindowsInfo { Size = Marshal.SizeOf(typeof(WindowsInfo)) };
        if (RtlGetVersion(ref info) != 0 || info.Platform != 2)
            throw new IOException("Setup could not verify your Windows version.");
        var kind = RegistryValueKind.Unknown;
        string installationType = null;
        if (info.Product == 3 && serverDesktopBuilds.Length != 0) {
            const string error = "Setup could not verify the Windows Server installation type.";
            try {
                using (var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
                using (var key = machine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion")) {
                    if (key == null) throw new IOException(error);
                    kind = key.GetValueKind("InstallationType");
                    installationType = key.GetValue("InstallationType", null,
                        RegistryValueOptions.DoNotExpandEnvironmentNames) as string;
                }
            } catch (IOException) { throw new IOException(error); }
            catch (UnauthorizedAccessException) { throw new IOException(error); }
            catch (System.Security.SecurityException) { throw new IOException(error); }
        }
        var version = new Version(info.Major, info.Minor, info.Build, 0);
        if (!SupportsWindows(version, info.Product, kind, installationType, minimum, maximumExclusive, serverDesktopBuilds)) {
            string server = serverDesktopBuilds.Length == 0 ? "" :
                " or Windows Server x64 with Desktop Experience (OS build " +
                String.Join(" or ", serverDesktopBuilds) + ", excluding domain controllers)";
            throw new IOException("This release requires Windows 11 x64 (minimum OS build " +
                minimum.Build + ")" + server + ". No installation changes were made.");
        }
    }
}
}
