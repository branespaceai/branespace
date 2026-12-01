"""Allow only explicitly public technical facts out of the private guest console."""
import re


SHA = r"[0-9a-f]{64}"
VERSION = r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}"
PAGES = {"/api/v1/shell/authority-handoff", "/api/v1/shell/presenter-sessions"}
FIELDS = {
    "installed_firmware": "secure_boot tpm_present tpm_enabled tpm_spec os_edition build product_type",
    "awaiting_operator": "task_user_mode",
    "ordinary_account_review":"admin_group_present standard_required",
    "computer_provider":"baseline_refused candidate_registered registered_calls matched_core standard",
    "computer_provider_tests":"passed count skipped failures errors",
    "direct_onboarding":"configured provider_loaded local_defaults no_blockers",
    "direct_preapproval":"prepared denied command_effect approvals",
    "operator": "product_type build ubr edition process_machine native_machine image_machine python_platform python_version session elevated firmware_type emulated",
    "edge_binary": "version valid microsoft sha256 image_machine",
    "driver_source": "source zip_sha256 bytes",
    "browser_observation": "qualified passed identity features indexeddb_survived_reload session_closed native_images_unchanged existing_profile_used",
    "browser_observation_unavailable": "category",
    "desktop_target": "sha256","microsoft_runtime_review":"available","native_runtime_prerequisite":"initially_present active installed_for_evaluation",
    "direct_installer_review":"available","direct_program_files":"real_install clean_instance",
    "direct_wizard_observed":"review_visible finish_enabled dismissed_and_shell_visible",
    "direct_shell":"ordinal healthy paired sqlite checks","direct_stop_observed":"settled","direct_restarted":"same_installation same_origin",
    "started": "core_sha256 shell_sha256",
    "installed_core": "version sqlite_initialized doctor_healthy",
    "core_host": "architecture libc_family libc_version operating_system os_version python_implementation python_version systemd_version windows_kind",
    "launch": "ordinal", "core_http": "checks healthy status",
    "shell_http": "html proxy_healthy", "launcher_observation": "out_lines err_lines readiness_failure invalid_origin no_launch launcher_failed exit_code",
    "edge": "controls correctOrigin fragmentCleared mounted paired responses title",
    "browser_failed": "stage exit_code", "restarted": "same_home same_origins same_browser_profile launches",
    "complete": "ok", "failed": "category",
}
HASH_KEYS = {"sha256","zip_sha256","core_sha256","shell_sha256"}
VERSIONS = {"version","os_version","python_version"}
NUMBERS = {"build","product_type","ubr","process_machine","native_machine","image_machine","firmware_type","session","bytes","systemd_version","ordinal","checks","status","out_lines","err_lines","exit_code","controls","launches","count","skipped","failures","errors","registered_calls","approvals"}
CONSTANTS = {
  "task_user_mode":{"least_privilege","desktop_not_ready"}, "os_edition":{"EnterpriseEval"}, "edition":{"EnterpriseEval"},
  "python_platform":{"win-amd64"},"architecture":{"AMD64","x86_64"},"libc_family":{""},"libc_version":{""},
  "operating_system":{"windows"},"python_implementation":{"CPython"},"windows_kind":{"client"},
  "stage":{"startup","discovery","channel","navigate","observe","unknown"}
}
ERRORS = {"RuntimeError","ValueError","TimeoutExpired","TimeoutError","OSError","PermissionError","FileNotFoundError","CalledProcessError",
          "HTTPError","URLError","BadZipFile","JSONDecodeError","StopIteration","KeyError","TypeError","ConnectionError","ConnectionResetError","ConnectionRefusedError","SSLError"}
FEATURES={"eventsource","indexeddb_write","same_origin_fetch","secure_context","webcrypto_ecdsa_p256"}


def require(condition):
    if not condition:
        raise ValueError("Unexpected guest receipt shape")


def check(row):
    require(type(row) is dict)
    phase = row.get("phase")
    require(phase in FIELDS and set(row)==set(FIELDS[phase].split())|{"phase"})
    for key,val in row.items():
        if key=="phase":
            continue
        if key in HASH_KEYS:
            require(type(val) is str and re.fullmatch(SHA,val))
        elif key in VERSIONS:
            require(type(val) is str and re.fullmatch(VERSION,val))
        elif key in CONSTANTS:
            require(type(val) is str and val in CONSTANTS[key])
        elif key in NUMBERS:
            require((key=="exit_code" and val is None) or (type(val) is int and -255<=val<=2**31))
        elif key=="source":
            require(type(val) is str and re.fullmatch(r"https://msedgedriver\.microsoft\.com/"+VERSION+r"/edgedriver_win64\.zip",val))
        elif key=="tpm_spec":
            require(type(val) is str and re.fullmatch(r"2\.0(?:,\s*[0-9A-Fa-f.]{1,12}){0,4}",val))
        elif key=="category":
            require(type(val) is str and val.removeprefix("firmware_or_task_") in ERRORS)
        elif key=="responses":
            require(type(val) is dict and set(val)<=PAGES and all(type(n) in (float,int) and n==int(n) and 100<=n<=599 for n in val.values()))
        elif key=="identity":
            require(type(val) is dict and set(val)=={"name","version","platform","architecture","edge_binary_sha256","msedgedriver_version","msedgedriver_binary_sha256","msedgedriver_version_output_sha256"})
            require((val["name"],val["platform"],val["architecture"])==("edge","win32","x86_64"))
            for sub in ("version","msedgedriver_version"): require(re.fullmatch(VERSION,val[sub]))
            for sub in ("edge_binary_sha256","msedgedriver_binary_sha256","msedgedriver_version_output_sha256"): require(re.fullmatch("sha256:"+SHA,val[sub]))
        elif key=="features":
            require(type(val) is dict and set(val)==FEATURES and all(type(v) is bool for v in val.values()))
        else:
            require(type(val) is bool)
    return row
