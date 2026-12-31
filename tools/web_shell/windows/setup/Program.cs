// The signed GUI selects an embedded, publisher-verified installation route.
// No private workspace, user command, feed-selected executable or custom path is an input.
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace Branespace {
internal static partial class Setup {
    const string Version = "@PACKAGE_VERSION@";
    const string PackageName = "branespace." + Version + ".nupkg";
    const string Origin = "@DIRECT_ORIGIN@";
    const string Publisher = "@PUBLISHER@";
    static readonly string App = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Branespace");
    static readonly string SystemDir = Environment.SystemDirectory;

    static string Hash(Stream stream) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static string InstalledLabel() { return DigestLabel(App); }

    static string DigestLabel(string application) {
        string label = Path.Combine(application, "distribution.json");
        if ((File.GetAttributes(application) & FileAttributes.ReparsePoint) != 0 ||
            (File.GetAttributes(label) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Windows could not verify the Branespace installation folder.");
        using (var file = new FileStream(label, FileMode.Open, FileAccess.Read, FileShare.Read)) {
            if (file.Length < 1 || file.Length > 8192) throw new IOException("The installed application could not be identified.");
            return Hash(file);
        }
    }

    static bool KnownManagedVersion(string version) {
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("owners"))
        using (var reader = new StreamReader(stream, Encoding.ASCII)) {
            string line;
            while ((line = reader.ReadLine()) != null) {
                string[] fields = line.Split(' ');
                if (fields[1] == "chocolatey" && fields[2] == version) return true;
            }
        }
        return false;
    }

    static string[] InstalledRelease() {
        string digest;
        try {digest = InstalledLabel();}
        catch (FileNotFoundException) {
            if (!Directory.Exists(App)) return null;
            throw new IOException("Branespace Setup could not identify the existing installation.");
        }
        catch (DirectoryNotFoundException) {
            if (!Directory.Exists(App)) return null;
            throw;
        }
        return KnownRelease(digest);
    }

    static string[] KnownRelease(string digest) {
        using (var f = Assembly.GetExecutingAssembly().GetManifestResourceStream("owners"))
        using (var r = new StreamReader(f, Encoding.ASCII)) {
            string line;
            while ((line = r.ReadLine()) != null) {
                string[] release = line.Split(' ');
                if (release[0] == digest) return release;
            }
        }
        throw new IOException("This copy of Setup does not recognize your installed version. Get the latest installer from branespace.ai.");
    }

    static ProcessStartInfo Command(string executable, string arguments, string managerRoot) {
        var start = new ProcessStartInfo(executable, arguments);
        start.WorkingDirectory = SystemDir;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        start.RedirectStandardInput = true;
        start.EnvironmentVariables.Clear();
        string win = Directory.GetParent(SystemDir).FullName;
        start.EnvironmentVariables["SystemRoot"] = start.EnvironmentVariables["windir"] = win;
        string psHome = Path.Combine(SystemDir, @"WindowsPowerShell\v1.0");
        start.EnvironmentVariables["SystemDrive"] = Path.GetPathRoot(SystemDir).TrimEnd('\\');
        start.EnvironmentVariables["PATH"] = SystemDir + ";" + psHome;
        start.EnvironmentVariables["PSModulePath"] = Path.Combine(psHome, "Modules");
        start.EnvironmentVariables["OS"] = "Windows_NT";
        start.EnvironmentVariables["PROCESSOR_ARCHITECTURE"] = "AMD64";
        start.EnvironmentVariables["ComSpec"] = Path.Combine(SystemDir, "cmd.exe");
        start.EnvironmentVariables["ProgramFiles"] = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        start.EnvironmentVariables["ProgramData"] = Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData);
        start.EnvironmentVariables["CommonProgramFiles"] = Environment.GetFolderPath(Environment.SpecialFolder.CommonProgramFiles);
        start.EnvironmentVariables["USERPROFILE"] = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        start.EnvironmentVariables["APPDATA"] = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
        start.EnvironmentVariables["LOCALAPPDATA"] = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        start.EnvironmentVariables["TEMP"] = start.EnvironmentVariables["TMP"] = Path.GetTempPath();
        if (managerRoot != null) start.EnvironmentVariables["ChocolateyInstall"] = managerRoot;
        return start;
    }

    sealed class UpgradeException : IOException {
        internal readonly bool DirectLauncherBusy;
        internal UpgradeException(string message, bool directLauncherBusy = false) : base(message) {
            DirectLauncherBusy = directLauncherBusy;
        }
    }

    static string Run(ProcessStartInfo start, string failure, bool upgrading = false,
                      string directRequest = null, bool directUpdate = false) {
        using (var process = Process.Start(start)) {
            process.StandardInput.Close();
            var output = process.StandardOutput.ReadToEndAsync();
            var error = process.StandardError.ReadToEndAsync();
            process.WaitForExit();
            string result = output.GetAwaiter().GetResult();
            string errorText = error.GetAwaiter().GetResult();
            if (process.ExitCode != 0) {
                if (upgrading) throw UpgradeFailure(process.ExitCode, result, errorText);
                if (directRequest != null)
                    throw DirectFailure(process.ExitCode, directRequest, errorText, directUpdate && result.Length == 0);
                throw new IOException(failure);
            }
            return result.Trim();
        }
    }

    // Keep diagnostic output to installer-owned fields. Chocolatey's raw output can
    // include paths, package scripts, configured sources and environment details.
    const string RequestPattern = @"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})";
    const string UpdatePhases = "inventory|cpp-runtime|candidate|staging-and-owner-inspection|owner-inspection|preparation|" +
        "stop-and-backup|publication|storage-admission|private-selection|file-completion|public-registration|restart-and-completion";

    static UpgradeException DirectFailure(int exit, string request, string error, bool updateWithoutOutput) {
        string details = "Installer exit " + exit.ToString(System.Globalization.CultureInfo.InvariantCulture);
        // Only exit 75 reaches the native phase report. The request comes from
        // Setup's own command, including the original reservation ID on repair.
        if (exit == 75) {
            const string prefix = "Branespace installation did not complete: request=";
            const string busy = "Close the Branespace Launcher and open Setup again. No update was reserved.";
            string blocked = prefix + request + " phase=launcher-busy. " + busy;
            if (updateWithoutOutput && (error == blocked + "\r\n" || error == blocked + "\n"))
                return new UpgradeException(busy + "\r\n" + details + ", phase launcher-busy, request " + request,
                    directLauncherBusy:true);
            const string pattern = @"(?m)^" + prefix + RequestPattern +
                @" phase=(initial-installation|launcher-check|" + UpdatePhases + @")\.";
            Match native = Regex.Match(error, pattern);
            if (native.Success && native.Groups[1].Value == request && !native.NextMatch().Success)
                details += ", phase " + native.Groups[2].Value;
        }
        return new UpgradeException("Setup could not confirm completion. Keep all files. Do not retry or uninstall.\r\n" +
            details + ", request " + request);
    }

    static UpgradeException UpgradeFailure(int exit, string output, string error) {
        const string pattern = @"\bNative installer exit ([0-9]{1,3}):\s+Branespace installation did not complete:\s+request=" +
            RequestPattern + @"\s+phase=(launcher-busy|launcher-check|" + UpdatePhases + @")\.";
        Match native = Regex.Match(error, pattern);
        if (!native.Success) native = Regex.Match(output, pattern);
        string details = "Chocolatey exit " + exit.ToString(System.Globalization.CultureInfo.InvariantCulture);
        if (native.Success && (native.Groups[1].Value == "75" ||
            !native.Groups[3].Value.StartsWith("launcher-", StringComparison.Ordinal)))
            details += ", installer exit " + native.Groups[1].Value + ", phase " + native.Groups[3].Value +
                ", request " + native.Groups[2].Value;
        return new UpgradeException("Setup could not verify the upgrade. Keep Branespace installed.\r\n" + details);
    }

    static FileStream Download(BootstrapStagingV4 stage, string origin, string name, int size, string digest) {
        var request = (HttpWebRequest)WebRequest.Create(origin + "/" + name);
        request.AllowAutoRedirect = false;
        request.UseDefaultCredentials = false;
        request.Timeout = request.ReadWriteTimeout = 30000;
        using (var response = (HttpWebResponse)request.GetResponse())
        using (var input = response.GetResponseStream())
        using (var file = stage.Create(name)) {
            if (response.StatusCode != HttpStatusCode.OK || (response.ContentLength >= 0 && response.ContentLength != size))
                throw new IOException("The release server did not return the selected file.");
            var buffer = new byte[65536];
            int count;
            while ((count = input.Read(buffer, 0, buffer.Length)) > 0) {
                if (file.Length + count > size) throw new IOException("The download exceeded its expected size.");
                file.Write(buffer, 0, count);
            }
        }
        var held = File.Open(Path.Combine(stage.Root, name), FileMode.Open, FileAccess.Read, FileShare.Read);
        try {
            if (held.Length != size || Hash(held) != digest)
                throw new IOException("Branespace could not verify the downloaded file.");
            return held;
        } catch {held.Dispose(); throw;}
    }

    static void CheckPackageSignature(BootstrapStagingV4 stage) {
        const string verifier = "nuget.exe";
        const string config = "NuGet.Config";
        using (var original = File.OpenRead(Path.Combine(App, "desktop", verifier)))
        using (var copy = stage.Create(verifier)) {
            if (original.Length != @NUGET_BYTES@) throw new IOException("The installed package verifier changed.");
            original.CopyTo(copy);
        }
        using (var file = stage.Create(config))
        using (var writer = new StreamWriter(file, new UTF8Encoding(false)))
            writer.Write("<configuration><packageSources><clear /></packageSources></configuration>");
        string tool = Path.Combine(stage.Root, verifier);
        using (var heldTool = File.Open(tool, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (var heldConfig = File.Open(Path.Combine(stage.Root, config), FileMode.Open, FileAccess.Read, FileShare.Read)) {
            if (Hash(heldTool) != "@NUGET_SHA256@") throw new IOException("The installed package verifier changed.");
            string arguments = "verify -All \"" + Path.Combine(stage.Root, PackageName) + "\" -CertificateFingerprint " +
                Publisher + " -ConfigFile \"" + Path.Combine(stage.Root, config) + "\" -NonInteractive -ForceEnglishOutput";
            var start = Command(tool, arguments, null);
            start.EnvironmentVariables["NUGET_CERT_REVOCATION_MODE"] = "online";
            const string error = "Windows could not verify the Branespace package signature.";
            string report = Run(start, error);
            if (!System.Text.RegularExpressions.Regex.IsMatch(report, @"(?m)^Signature type: Author\r?$") ||
                !System.Text.RegularExpressions.Regex.IsMatch(report, @"(?m)^Timestamp: \S") ||
                !System.Text.RegularExpressions.Regex.IsMatch(report, @"(?m)^Successfully verified package ") ||
                System.Text.RegularExpressions.Regex.IsMatch(report, @"\bNU[0-9]{4}\b"))
                throw new IOException(error);
        }
    }

    static void ManagedInstall(BootstrapStagingV4 stage, string previousVersion, Recovery recovery, bool nativeCompleted) {
        string managerRoot = Environment.GetEnvironmentVariable("ChocolateyInstall", EnvironmentVariableTarget.Machine);
        if (String.IsNullOrEmpty(managerRoot))
            managerRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "chocolatey");
        using (var manager = new ChocolateyTools(managerRoot)) {
            string choco = Path.Combine(managerRoot, "choco.exe");
            // --no-color reconfigures Chocolatey 2.7.5 logging after startup and drops its file log.
            string query = "list --exact branespace --limit-output";
            const string inventoryError = "Chocolatey could not confirm the installed package.";
            string before = Run(Command(choco, query, managerRoot), inventoryError);
            RequireIdleManager(managerRoot);
            if (nativeCompleted) recovery.CheckCompleted();
            if (nativeCompleted && before == "branespace|" + Version) {
                File.Delete(CompletionRecordPath);
                return;
            }
            if (before != "branespace|" + previousVersion)
                throw new IOException("Chocolatey and Branespace must agree on the installed release.");
            if (previousVersion == Version && recovery == null) return;
            if (previousVersion == Version) throw new IOException(Unconfirmed);
            using (var file = Download(stage, Origin + "/chocolatey", PackageName, @PACKAGE_BYTES@, "@PACKAGE_SHA256@")) {
                CheckPackageSignature(stage);
                if (recovery != null) {
                    if (!nativeCompleted) {
                        RepairManaged(stage, recovery);
                        RememberCompletion(recovery, previousVersion);
                    }
                    recovery.CheckCompleted(); RequireIdleManager(managerRoot);
                    if (Run(Command(choco, query, managerRoot), inventoryError) != before) throw new IOException(Unconfirmed);
                }
                Run(Command(choco, "upgrade branespace --version " + Version + " --source \"" + stage.Root +
                    "\" --yes --no-progress --ignore-dependencies --ignore-remembered-arguments --fail-on-not-installed --fail-on-unfound --execution-timeout 0" +
                    (recovery == null ? "" : " --skip-automation-scripts --skip-hooks"), managerRoot),
                    null, upgrading:true);
            }
            if (Run(Command(choco, query, managerRoot), inventoryError) != "branespace|" + Version)
                throw new IOException("Chocolatey could not confirm the new version.");
            if (recovery != null) {
                recovery.CheckCompleted(); RequireIdleManager(managerRoot); File.Delete(CompletionRecordPath);
            }
        }
    }

    static void CheckWindowsSignature(string path) {
        // A built-in read-only certificate query works with restricted script policy as well.
        // The native installer then independently verifies its own image, catalog and whole payload.
        string program = Path.Combine(SystemDir, @"WindowsPowerShell\v1.0\powershell.exe");
        string query = "$ErrorActionPreference='Stop';" +
            "$s=Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath $env:BRANESPACE_SIGNED_FILE;" +
            "if($s.Status -ne 'Valid' -or -not $s.TimeStamperCertificate){exit 1};" +
            "$h=[Security.Cryptography.SHA256]::Create();try{" +
            "if([BitConverter]::ToString($h.ComputeHash($s.SignerCertificate.RawData)).Replace('-','') -ine '" +
            Publisher + "'){exit 1}}finally{$h.Dispose()}";
        var start = Command(program, "-NoLogo -NoProfile -NonInteractive -Command \"" + query + "\"", null);
        start.EnvironmentVariables["BRANESPACE_SIGNED_FILE"] = path;
        Run(start, "Windows could not verify the Branespace publisher and timestamp.");
    }

    sealed class DirectRelease {
        internal readonly int Revision, ManifestBytes, CatalogBytes, InstallerBytes, ArchiveBytes;
        internal readonly string Label, Compatibility, Manifest, Catalog, Installer, Archive;
        internal DirectRelease(int revision, string label, string compatibility, int manifestBytes, string manifest,
                               int catalogBytes, string catalog, int installerBytes, string installer, int archiveBytes, string archive) {
            Revision = revision; Label = label; Compatibility = compatibility;
            ManifestBytes = manifestBytes; Manifest = manifest; CatalogBytes = catalogBytes; Catalog = catalog;
            InstallerBytes = installerBytes; Installer = installer; ArchiveBytes = archiveBytes; Archive = archive;
        }
    }

    // The signed Setup owns these coordinates. A retained worker can only select
    // an exact label. It cannot provide a URL, a command, or new trust roots.
    static readonly DirectRelease[] DirectReleases = {
        @DIRECT_RELEASES@
    };

    static DirectRelease DirectTarget(string worker, string[] installed, Recovery recovery) {
        foreach (var release in DirectReleases) {
            if (worker != release.Label) continue;
            // After the first native rename the original owner is in the retained tree.
            string retained = App + ".branespace-previous." + recovery.Id;
            if (installed == null || installed[0] == worker) installed = KnownRelease(DigestLabel(retained));
            else if (Exists(retained)) throw new IOException(Unconfirmed);
            if (installed[1] != "direct" || new System.Version(installed[2]).Revision >= release.Revision ||
                (recovery.OriginalLabel != null && recovery.OriginalLabel != installed[0]))
                throw new IOException(Unconfirmed);
            recovery.OriginalLabel = installed[0];
            return release;
        }
        throw new IOException(Unconfirmed);
    }

    static void DirectInstall(BootstrapStagingV4 stage, string[] previous, DirectRelease release, Recovery recovery) {
        string origin = Origin.Substring(0, Origin.LastIndexOf('/') + 1) + release.Revision;
        using (var manifest = Download(stage, origin, "payload.json", release.ManifestBytes, release.Manifest))
        using (var catalog = Download(stage, origin, "payload.cat", release.CatalogBytes, release.Catalog))
        using (var executable = Download(stage, origin, "BranespaceInstaller.exe", release.InstallerBytes, release.Installer))
        using (var archive = Download(stage, origin, "application.zip", release.ArchiveBytes, release.Archive)) {
            string tool = Path.Combine(stage.Root, "BranespaceInstaller.exe");
            CheckWindowsSignature(tool);
            CheckWindowsSignature(Path.Combine(stage.Root, "payload.cat"));
            if (recovery != null) {
                recovery.CheckPending(release.Label);
                DirectTarget(release.Label, InstalledRelease(), recovery);
            } else if (previous != null && previous[0] != InstalledLabel())
                throw new IOException("The installed version changed while Setup was downloading.");
            string operation = recovery != null ? "repair" : previous == null ? "install" : "update";
            string request = recovery == null ? Guid.NewGuid().ToString("D") : recovery.Id;
            string args = operation + " \"" + App + "\" " + request + " @PRODUCT_VERSION@ x86_64 " +
                release.Compatibility + " " + release.Archive + " " + release.ArchiveBytes + " " + Publisher;
            string output = Run(Command(tool, args, null), null, directRequest:request, directUpdate:operation == "update");
            string completed = recovery != null ? "update-repair-complete" : previous == null ? "installation-complete" : "update-complete";
            if (Array.IndexOf(output.Split(new[]{"\r\n","\n"}, StringSplitOptions.RemoveEmptyEntries), completed) < 0)
                throw DirectFailure(0, request, "", false);
            if (recovery != null) recovery.CheckCompleted(release.Label);
        }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WindowsInfo {
        public int Size, Major, Minor, Build, Platform;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string ServicePack;
        public ushort ServiceMajor, ServiceMinor, Suite;
        public byte Product, Reserved;
    }
    [DllImport("ntdll.dll")] static extern int RtlGetVersion(ref WindowsInfo info);

    static readonly System.Version MinimumWindows = new System.Version("@WINDOWS_MIN@");
    static bool SupportsWindows(System.Version version, byte product) {
        return product == 1 && version >= MinimumWindows && version < new System.Version("@WINDOWS_MAX@");
    }

    static void CheckWindows() {
        var info = new WindowsInfo { Size = Marshal.SizeOf(typeof(WindowsInfo)) };
        if (RtlGetVersion(ref info) != 0 || info.Platform != 2)
            throw new IOException("Setup could not verify your Windows version.");
        if (!SupportsWindows(new System.Version(info.Major, info.Minor, info.Build, 0), info.Product))
            throw new IOException("This release requires Windows 11 on an Intel or AMD PC (minimum OS build " +
                MinimumWindows.Build + "). Check Settings > System > About. No installation changes were made.");
    }

    static string RuntimeHelp() {
        return "Branespace needs MSVCP140.dll " + BootstrapStagingV4.MinimumCppRuntime +
            " or later. Update Microsoft Visual C++ v14 (x64) at https://aka.ms/vc14/vc_redist.x64.exe " +
            "and restart Windows if prompted.";
    }

    static string CompletionMessage(int build, bool runtimeReady) {
        string message = runtimeReady
            ? "Branespace @PRODUCT_VERSION@ (build " + build + ") is ready."
            : "Build " + build + " installed. " + RuntimeHelp();
        return build == @REVISION@ ? message : message + " Open Setup again to update to build @REVISION@.";
    }

    static int Install(Action<string> progress, Func<int, bool> finishUpdate) {
        if (!BootstrapStagingV4.SupportedHost("x86_64")) throw new IOException("This installer is for Intel and AMD Windows PCs.");
        string[] installed = null;
        Recovery recovery = null;
        DirectRelease direct = DirectReleases[0];
        string previous = null;
        bool nativeCompleted = Exists(CompletionRecordPath);
        if (nativeCompleted) {
            recovery = ReadCompletion(out previous);
        } else if (Exists(Pending)) {
            try {
                recovery = new Recovery(ReadRecord(Pending, 192));
                string worker = recovery.WorkerLabel;
                installed = InstalledRelease();
                if (worker == "@MANAGED_LABEL@") {
                    if (installed == null || installed[1] != "chocolatey" || installed[2] == Version)
                        throw new IOException(Unconfirmed);
                    previous = installed[2];
                } else {
                    direct = DirectTarget(worker, installed, recovery);
                }
                recovery.CheckPending(worker);
            } catch (IOException) { throw new IOException(Unconfirmed); }
        } else {
            installed = InstalledRelease();
            if (installed != null) previous = installed[2];
        }
        bool managed = nativeCompleted || (installed != null && installed[1] == "chocolatey");
        if (recovery == null || !managed) CheckWindows();
        if (recovery == null && !BootstrapStagingV4.HasCppRuntime())
            throw new IOException(RuntimeHelp() + " Then reopen Setup.");
        string expected = managed ? "@MANAGED_LABEL@" : direct.Label;
        if (recovery == null && !managed && installed != null && installed[0] == expected) return direct.Revision;
        if (recovery != null && !finishUpdate(direct.Revision)) throw new OperationCanceledException();
        string scratch = null;
        try {
            using (var stage = new BootstrapStagingV4()) {
                try {
                    progress(recovery != null ? "Finishing your Branespace update…" : managed ? "Updating Branespace through Chocolatey…" : "Installing Branespace…");
                    if (managed) ManagedInstall(stage, previous, recovery, nativeCompleted);
                    else DirectInstall(stage, installed, direct, recovery);
                    if (InstalledLabel() != expected) throw new IOException("Branespace could not confirm the installed build.");
                    scratch = stage.Root;
                    return direct.Revision;
                } catch (UpgradeException failure) {
                    if (failure.DirectLauncherBusy) scratch = stage.Root;
                    throw;
                } finally {
                    // Delete only known downloads while the staging path is locked.
                    // Retain every file when the outcome is uncertain.
                    if (scratch != null) {
                        try {
                            var names = managed ? new[]{PackageName, "NuGet.Config", "nuget.exe", "BranespaceInstaller.exe", "application.zip", "payload.json", "payload.cat"} :
                                new[]{"BranespaceInstaller.exe", "application.zip", "payload.json", "payload.cat"};
                            foreach (string name in names) File.Delete(Path.Combine(scratch, name));
                        } catch (IOException) {} catch (UnauthorizedAccessException) {}
                    }
                }
            }
        } finally {
            if (scratch != null) {
                try { Directory.Delete(scratch); }
                catch (IOException) {} catch (UnauthorizedAccessException) {}
            }
        }
    }

    [STAThread] static int Main(string[] args) {
        if (args.Length != 0) return 64;
        bool first;
        Mutex single;
        try { single = new Mutex(true, @"Global\Branespace.Desktop.Setup", out first); }
        catch (UnauthorizedAccessException) { single = null; first = false; }
        using (single) {
            if (first) return RunWindow();
            MessageBox.Show("Another Windows Setup session is using the Branespace installer. Close that session first.", "Branespace Setup");
            return 1;
        }
    }

    static int RunWindow() {
        Application.EnableVisualStyles();
        using (var form = new Form()) {
            form.Text = "Branespace Setup";
            form.StartPosition = FormStartPosition.CenterScreen;
            form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.MaximizeBox = form.MinimizeBox = false;
            form.ClientSize = new System.Drawing.Size(460, 162);
            form.Icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            var label = new Label { Left=20, Top=20, Width=420, Height=82, Text="Preparing Branespace…" };
            var bar = new ProgressBar { Left=20, Top=104, Width=420, Height=16, Style=ProgressBarStyle.Marquee };
            var copy = new Button { Left=20, Top=115, Width=150, Text="Copy error details", Visible=false };
            var close = new Button { Left=350, Top=115, Width=90, Text="Close", Visible=false };
            var finish = new Button { Left=208, Top=115, Width=130, Text="Finish update", Visible=false };
            var cancel = new Button { Left=350, Top=115, Width=90, Text="Cancel", Visible=false };
            form.Controls.AddRange(new Control[]{label,bar,copy,close,finish,cancel});
            bool done=false; int code=1;
            Action<bool> decide=null;
            finish.Click += delegate { if (decide != null) decide(true); };
            cancel.Click += delegate { if (decide != null) decide(false); };
            copy.Click += delegate {
                try {Clipboard.SetText(label.Text); copy.Text="Copied";}
                catch (System.Runtime.InteropServices.ExternalException) {copy.Text="Try copying again";}
            };
            close.Click += delegate {form.Close();};
            form.FormClosing += delegate(object sender, FormClosingEventArgs e) {
                if (!done) { e.Cancel=true; if (decide != null) decide(false); }
            };
            form.Shown += delegate {
                new Thread(delegate() {
                    string message;
                    bool canCopy=false;
                    try {
                        int ready = Install(delegate(string status) {form.BeginInvoke((Action)delegate {label.Text=status;});},
                            delegate(int revision) {
                                bool confirmed=false;
                                using (var answered = new ManualResetEventSlim()) {
                                    form.BeginInvoke((Action)delegate {
                                        label.Text="Close File Explorer and terminal windows in the Branespace installation folder. Finish the interrupted update to build " + revision + "?";
                                        bar.Visible=false; finish.Visible=cancel.Visible=true; finish.Focus();
                                        form.AcceptButton=finish; form.CancelButton=cancel;
                                        decide=delegate(bool answer) {
                                            decide=null; confirmed=answer;
                                            finish.Visible=cancel.Visible=false; bar.Visible=answer;
                                            form.AcceptButton=form.CancelButton=null;
                                            answered.Set();
                                        };
                                    });
                                    answered.Wait();
                                }
                                return confirmed;
                            });
                        code=0;message=CompletionMessage(ready, BootstrapStagingV4.HasCppRuntime());
                    } catch (OperationCanceledException) {
                        message="Update paused. Open Branespace Setup when you are ready.";
                    } catch (Exception e) {
                        message=e is IOException ? e.Message : "Branespace setup could not finish. Check your connection and the Windows installer policy.";
                        canCopy=e is UpgradeException;
                    }
                    form.BeginInvoke((Action)delegate {
                        done=true; label.Text=message; bar.Visible=false; copy.Visible=canCopy; close.Visible=true; close.Focus();
                    });
                }).Start();
            };
            Application.Run(form);
            return code;
        }
    }
}
}
