using System;
using System.IO;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.RegularExpressions;

namespace Branespace {
internal static partial class Setup {
    const string RecoveryRecordName = "BranespaceSetup-recovery.record";
    static readonly string Parent = Path.GetDirectoryName(App);
    static readonly string Pending = Path.Combine(Parent, ".Branespace.branespace-update-pending");
    const string Unconfirmed = "Setup could not verify the interrupted update. Keep the remaining files and workspace intact. Contact Branespace support before retrying.";
    const string RecordPattern = @"\Abranespace\.windows_package_reservation\.v1\n([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\n[a-f0-9]{64}\n\z";

    static bool Exists(string path) {
        try { File.GetAttributes(path); return true; }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
    }

    static string ReadRecord(string path, int limit, bool privateCompletion = false) {
        var attributes = File.GetAttributes(path);
        if ((attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != 0) throw new IOException(Unconfirmed);
        using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read)) {
            if (privateCompletion) CheckCompletionPermissions(file);
            if (file.Length < 1 || file.Length > limit) throw new IOException(Unconfirmed);
            using (var reader = new StreamReader(file, new UTF8Encoding(false, true), false)) return reader.ReadToEnd();
        }
    }

    static void CheckCompletionPermissions(FileStream file) {
        var acl = file.GetAccessControl();
        var admins = new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);
        var system = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
        var owner = acl.GetOwner(typeof(SecurityIdentifier));
        if ((!owner.Equals(admins) && !owner.Equals(system)) || !acl.AreAccessRulesProtected) throw new IOException(Unconfirmed);
        var rules = acl.GetAccessRules(true, true, typeof(SecurityIdentifier));
        bool administrators = false, localSystem = false;
        foreach (FileSystemAccessRule rule in rules) {
            if (rule.IsInherited || rule.AccessControlType != AccessControlType.Allow || rule.FileSystemRights != FileSystemRights.FullControl ||
                rule.InheritanceFlags != InheritanceFlags.None || rule.PropagationFlags != PropagationFlags.None) throw new IOException(Unconfirmed);
            if (rule.IdentityReference.Equals(admins)) administrators = true;
            else if (rule.IdentityReference.Equals(system)) localSystem = true;
            else throw new IOException(Unconfirmed);
        }
        if (rules.Count != 2 || !administrators || !localSystem) throw new IOException(Unconfirmed);
    }

    sealed class Recovery {
        internal readonly string Intent, Id;
        internal string OriginalLabel;
        internal string Receipt { get { return App + ".branespace-completed." + Id; } }
        internal Recovery(string intent) {
            var match = Regex.Match(intent, RecordPattern);
            if (!match.Success) throw new IOException(Unconfirmed);
            Intent = intent; Id = match.Groups[1].Value;
        }
        internal string WorkerLabel { get { return DigestLabel(App + ".branespace-worker." + Id); } }
        internal void CheckPending(string expected = "@MANAGED_LABEL@") {
            bool live = Exists(Pending + ".files");
            if (live == Exists(Receipt + ".files") || (!live && expected == "@MANAGED_LABEL@")) throw new IOException(Unconfirmed);
            string journal = ReadRecord((live ? Pending : Receipt) + ".files", 4096);
            string staged = Path.Combine(Parent, ".Branespace.branespace-next." + Id + ".branespace-update-pending");
            if (ReadRecord(Pending, 192) != Intent ||
                !journal.StartsWith("branespace.windows_application_publication.v1\n" + Intent, StringComparison.Ordinal) ||
                (!live && !journal.EndsWith("\ncomplete-files\n", StringComparison.Ordinal)) ||
                Exists(Receipt) || Exists(App + ".branespace-removal." + Id) || Exists(CompletionRecordPath) ||
                ReadRecord(staged, 192) != Intent ||
                WorkerLabel != expected) throw new IOException(Unconfirmed);
        }
        internal void CheckCompleted(string expected = "@MANAGED_LABEL@") {
            string journal = ReadRecord(Receipt + ".files", 4096);
            if (Exists(Pending) || Exists(Pending + ".files") || Exists(App + ".branespace-removal." + Id) ||
                InstalledLabel() != expected || ReadRecord(Receipt, 192) != Intent ||
                !journal.StartsWith("branespace.windows_application_publication.v1\n" + Intent, StringComparison.Ordinal) ||
                !journal.EndsWith("\ncomplete-files\n", StringComparison.Ordinal)) throw new IOException(Unconfirmed);
        }
    }

    // A native receipt covers application files. Only a successful native exit also confirms
    // completion for registered workspaces. Save that observation before invoking Chocolatey.
    static string CompletionRecordPath { get { return Path.Combine(Parent, RecoveryRecordName); } }
    static void RememberCompletion(Recovery recovery, string previousVersion) {
        string body = Version + "\n" + previousVersion + "\n" + recovery.Intent;
        var acl = new FileSecurity();
        var admins = new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);
        var system = new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null);
        acl.SetOwner(admins); acl.SetAccessRuleProtection(true, false);
        foreach (var sid in new[]{admins, system}) acl.AddAccessRule(new FileSystemAccessRule(sid, FileSystemRights.FullControl, AccessControlType.Allow));
        using (var file = new FileStream(CompletionRecordPath, FileMode.CreateNew, FileSystemRights.FullControl, FileShare.None, 4096, FileOptions.WriteThrough, acl)) {
            byte[] data = Encoding.ASCII.GetBytes(body); file.Write(data, 0, data.Length); file.Flush(true);
        }
    }

    static Recovery ReadCompletion(out string previous) {
        string[] fields = ReadRecord(CompletionRecordPath, 300, true).Split(new[]{'\n'}, 3);
        if (fields.Length != 3 || fields[0] != Version || !KnownManagedVersion(fields[1]) || fields[1] == Version) throw new IOException(Unconfirmed);
        previous = fields[1]; var recovery = new Recovery(fields[2]); recovery.CheckCompleted(); return recovery;
    }

    static void RequireIdleManager(string managerRoot) {
        if (Exists(Path.Combine(managerRoot, @"lib\branespace\.chocolateyPending"))) throw new IOException("Chocolatey still has an unfinished operation. Close Setup and allow it to finish.");
    }

    static void RepairManaged(BootstrapStagingV4 stage, Recovery recovery) {
        // The native owner revalidates the original intent, NTFS identities, signed payload,
        // registered owners and storage state before continuing the journaled moves.
        const string origin = Origin + "/chocolatey";
        using (var manifest = Download(stage, origin, "payload.json", @MANAGED_MANIFEST_BYTES@, "@MANAGED_MANIFEST_SHA@"))
        using (var catalog = Download(stage, origin, "payload.cat", @MANAGED_CATALOG_BYTES@, "@MANAGED_CATALOG_SHA@"))
        using (var executable = Download(stage, origin, "BranespaceInstaller.exe", @MANAGED_INSTALLER_BYTES@, "@MANAGED_INSTALLER_SHA@"))
        using (var archive = Download(stage, origin, "application.zip", @MANAGED_ARCHIVE_BYTES@, "@MANAGED_ARCHIVE_SHA@")) {
            recovery.CheckPending();
            string tool = Path.Combine(stage.Root, "BranespaceInstaller.exe");
            CheckWindowsSignature(tool); CheckWindowsSignature(Path.Combine(stage.Root, "payload.cat"));
            string args = "repair \"" + App + "\" " + recovery.Id + " @PRODUCT_VERSION@ x86_64 @COMPATIBILITY@ @MANAGED_ARCHIVE_SHA@ @MANAGED_ARCHIVE_BYTES@ " + Publisher;
            const string failed = "Setup could not finish the original update. Keep the installer files for inspection.";
            string result = Run(Command(tool, args, null), failed);
            if (Array.IndexOf(result.Split(new[]{"\r\n", "\n"}, StringSplitOptions.RemoveEmptyEntries), "update-repair-complete") < 0) throw new IOException(Unconfirmed);
            recovery.CheckCompleted();
        }
    }
}
}
