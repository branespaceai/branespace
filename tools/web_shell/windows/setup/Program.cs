// The signed GUI selects an embedded, publisher-verified installation route.
// No private workspace, user command, feed-selected executable or custom path is an input.
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace Branespace {
internal static class Setup {
    const string Version = "@PACKAGE_VERSION@";
    const string PackageName = "branespace." + Version + ".nupkg";
    const string Origin = "@DIRECT_ORIGIN@";
    const string Publisher = "@PUBLISHER@";
    static readonly string App = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Branespace");
    static readonly string Label = Path.Combine(App, "distribution.json");
    static readonly string SystemDir = Environment.SystemDirectory;

    static string Hash(Stream stream) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static string InstalledLabel() {
        if ((File.GetAttributes(App) & FileAttributes.ReparsePoint) != 0 ||
            (File.GetAttributes(Label) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Windows could not verify the Branespace installation folder.");
        using (var file = new FileStream(Label, FileMode.Open, FileAccess.Read, FileShare.Read)) {
            if (file.Length < 1 || file.Length > 8192) throw new IOException("The installed application could not be identified.");
            return Hash(file);
        }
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
        internal UpgradeException(string message) : base(message) {}
    }

    static string Run(ProcessStartInfo start, string failure, bool upgrading = false) {
        using (var process = Process.Start(start)) {
            process.StandardInput.Close();
            var output = process.StandardOutput.ReadToEndAsync();
            var error = process.StandardError.ReadToEndAsync();
            process.WaitForExit();
            string result = output.GetAwaiter().GetResult();
            string errorText = error.GetAwaiter().GetResult();
            if (process.ExitCode != 0) {
                if (upgrading) throw UpgradeFailure(process.ExitCode, result, errorText);
                throw new IOException(failure);
            }
            return result.Trim();
        }
    }

    // Keep diagnostic output to installer-owned fields. Chocolatey's raw output can
    // include paths, package scripts, configured sources and environment details.
    static UpgradeException UpgradeFailure(int exit, string output, string error) {
        const string pattern = @"\bNative installer exit ([0-9]{1,3}):\s+Branespace installation did not complete:\s+request=" +
            @"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\s+phase=(inventory|candidate|staging-and-owner-inspection|" +
            @"owner-inspection|preparation|stop-and-backup|publication|storage-admission|private-selection|file-completion|" +
            @"public-registration|restart-and-completion)\.";
        Match native = Regex.Match(error, pattern);
        if (!native.Success) native = Regex.Match(output, pattern);
        string details = "Chocolatey exit " + exit.ToString(System.Globalization.CultureInfo.InvariantCulture);
        if (native.Success)
            details += ", installer exit " + native.Groups[1].Value + ", phase " + native.Groups[3].Value +
                ", request " + native.Groups[2].Value;
        return new UpgradeException("Setup could not verify the upgrade. Keep Branespace installed.\r\n" + details);
    }

    static FileStream Download(BootstrapStagingV2 stage, string origin, string name, int size, string digest) {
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

    static void CheckPackageSignature(BootstrapStagingV2 stage) {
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

    static void ManagedInstall(BootstrapStagingV2 stage, string previousVersion) {
        string managerRoot = Environment.GetEnvironmentVariable("ChocolateyInstall", EnvironmentVariableTarget.Machine);
        if (String.IsNullOrEmpty(managerRoot))
            managerRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "chocolatey");
        using (var manager = new ChocolateyTools(managerRoot)) {
            string choco = Path.Combine(managerRoot, "choco.exe");
            // --no-color reconfigures Chocolatey 2.7.5 logging after startup and drops its file log.
            string query = "list --exact branespace --limit-output";
            const string inventoryError = "Chocolatey could not confirm the installed package.";
            string before = Run(Command(choco, query, managerRoot), inventoryError);
            if (before != "branespace|" + previousVersion)
                throw new IOException("Chocolatey and Branespace must agree on the installed release.");
            if (previousVersion == Version) return;
            using (var file = Download(stage, Origin + "/chocolatey", PackageName, @PACKAGE_BYTES@, "@PACKAGE_SHA256@")) {
                CheckPackageSignature(stage);
                Run(Command(choco, "upgrade branespace --version " + Version + " --source \"" + stage.Root +
                    "\" --yes --no-progress --ignore-dependencies --ignore-remembered-arguments --fail-on-not-installed --fail-on-unfound --execution-timeout 0", managerRoot),
                    null, upgrading:true);
            }
            if (Run(Command(choco, query, managerRoot), inventoryError) != "branespace|" + Version)
                throw new IOException("Chocolatey could not confirm the new version.");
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

    static void DirectInstall(BootstrapStagingV2 stage, string[] previous) {
        if (previous == null && !File.Exists(Path.Combine(SystemDir, "msvcp140.dll")))
            throw new IOException("Install the Microsoft Visual C++ v14 Redistributable (x64), then open Branespace Setup again.");
        using (var manifest = Download(stage, Origin, "payload.json", @MANIFEST_BYTES@, "@MANIFEST_SHA@"))
        using (var catalog = Download(stage, Origin, "payload.cat", @CATALOG_BYTES@, "@CATALOG_SHA@"))
        using (var executable = Download(stage, Origin, "BranespaceInstaller.exe", @INSTALLER_BYTES@, "@INSTALLER_SHA@"))
        using (var archive = Download(stage, Origin, "application.zip", @ARCHIVE_BYTES@, "@ARCHIVE_SHA@")) {
            string tool = Path.Combine(stage.Root, "BranespaceInstaller.exe");
            CheckWindowsSignature(tool);
            CheckWindowsSignature(Path.Combine(stage.Root, "payload.cat"));
            if (previous != null && previous[0] != InstalledLabel())
                throw new IOException("The installed version changed while Setup was downloading.");
            string operation = previous == null ? "install" : "update";
            string args = operation + " \"" + App + "\" " + Guid.NewGuid().ToString("D") +
                " @PRODUCT_VERSION@ x86_64 @COMPATIBILITY@ @ARCHIVE_SHA@ @ARCHIVE_BYTES@ " + Publisher;
            const string failure = "The installer could not confirm completion. The installer files are available for inspection.";
            string output = Run(Command(tool, args, null), failure);
            string completed = previous == null ? "installation-complete" : "update-complete";
            if (Array.IndexOf(output.Split(new[]{"\r\n","\n"}, StringSplitOptions.RemoveEmptyEntries), completed) < 0)
                throw new IOException(failure);
        }
    }

    static void Install(Action<string> progress) {
        if (!BootstrapStagingV2.SupportedHost()) throw new IOException("This installer is for Intel and AMD Windows PCs.");
        string marker = Path.Combine(Path.GetDirectoryName(App), ".Branespace.branespace-update-pending");
        if (File.Exists(marker) || Directory.Exists(marker))
            throw new IOException("An earlier Branespace installation is unfinished. Its files have been retained.");
        string[] installed = InstalledRelease();
        bool managed = installed != null && installed[1] == "chocolatey";
        string expected = managed ? "@MANAGED_LABEL@" : "@DIRECT_LABEL@";
        if (!managed && installed != null && installed[0] == expected) return;
        string scratch = null;
        bool completed = false;
        try {
            using (var stage = new BootstrapStagingV2()) {
                scratch = stage.Root;
                progress(managed ? "Updating Branespace through Chocolatey…" : "Installing Branespace…");
                if (managed) ManagedInstall(stage, installed[2]); else DirectInstall(stage, installed);
                if (InstalledLabel() != expected) throw new IOException("Branespace could not confirm the installed build.");
                completed = true;
            }
        } finally {
            // Leave all evidence after uncertainty. Only our known downloads are ours to remove.
            if (completed && scratch != null) {
                try {
                    var names = managed ? new[]{PackageName, "NuGet.Config", "nuget.exe"} :
                        new[]{"BranespaceInstaller.exe", "application.zip", "payload.json", "payload.cat"};
                    foreach (string name in names) File.Delete(Path.Combine(scratch, name));
                    Directory.Delete(scratch);
                }
                catch (IOException) {} catch (UnauthorizedAccessException) {}
            }
        }
    }

    [STAThread] static int Main(string[] args) {
        if (args.Length != 0) return 64;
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
            form.Controls.AddRange(new Control[]{label,bar,copy,close});
            bool done=false; int code=1;
            copy.Click += delegate {
                try {Clipboard.SetText(label.Text); copy.Text="Copied";}
                catch (System.Runtime.InteropServices.ExternalException) {copy.Text="Try copying again";}
            };
            close.Click += delegate {form.Close();};
            form.FormClosing += delegate(object sender, FormClosingEventArgs e) { if (!done) e.Cancel=true; };
            form.Shown += delegate {
                new Thread(delegate() {
                    string message;
                    bool canCopy=false;
                    try {
                        Install(delegate(string status) {form.BeginInvoke((Action)delegate {label.Text=status;});});
                        code=0;message="Branespace @PRODUCT_VERSION@ (build @REVISION@) is ready.";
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
