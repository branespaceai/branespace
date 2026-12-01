"""Use the published personal installer once on a clean private GitHub-hosted Mac."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import plistlib
import pwd
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing


TEAM = "5CB3KJH4XF"
HEX = re.compile("[0-9a-f]{64}")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    check(path.resolve(strict=True) == path and path.is_file(), "nonregular_selected_file")
    value=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""): value.update(block)
    return value.hexdigest()


def run(args, *, wait=180, env=None, tested=True):
    done = subprocess.run(list(map(str, args)), stdin=subprocess.DEVNULL, capture_output=True,
                          env=env, timeout=wait)
    if tested and done.returncode:
        raise RuntimeError("native_command_failed_" + Path(args[0]).name)
    return done


def write(path, value):
    with path.open("x") as handle:
        json.dump(value,handle,sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def sqlite_readback(database, marker):
    check(database.resolve(strict=True)==database and database.is_file() and database.stat().st_uid==os.getuid(),
          "unselected_personal_database")
    selected = None
    if marker.is_file():
        check(marker.resolve(strict=True)==marker and marker.stat().st_uid==os.getuid() and marker.stat().st_size==64,
              "unselected_conversation_marker")
        selected = marker.read_text(encoding="ascii")
        check(HEX.fullmatch(selected), "conversation_marker_invalid")
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True,timeout=8)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        check(connection.execute("PRAGMA integrity_check").fetchone()==("ok",),"database_integrity_failed")
        typ="kernel.local_shell_browser_binding.registered.v1"
        origins=connection.execute("SELECT b.shell_origin,b.binding_id,b.registered_event_id FROM local_shell_browser_bindings b "
            "JOIN events e ON e.id=b.registered_event_id WHERE b.lifecycle_state='active' AND e.event_type=? LIMIT 2",(typ,)).fetchall()
        total=connection.execute("SELECT COUNT(*) FROM events WHERE event_type=?",(typ,)).fetchone()[0]
        sessions=connection.execute("SELECT s.conversation_id,b.source_event_id FROM conversation_agent_sessions s "
            "JOIN branes b ON b.id=s.conversation_id JOIN events e ON e.id=b.source_event_id "
            "WHERE s.archived=0 AND s.revision>=1 AND b.brane_type='core.conversation' "
            "AND e.source='kernel.branes' AND e.event_type='kernel.brane.created' "
            "AND json_extract(e.payload_json,'$.brane_id')=b.id "
            "AND json_extract(e.payload_json,'$.brane_type')=b.brane_type LIMIT 2").fetchall()
        turns=connection.execute("SELECT COUNT(*) FROM conversation_agent_turns").fetchone()[0]
        connection.rollback()
    matches=sum(hashlib.sha256((origin+"|"+sid).encode("ascii")).hexdigest()==selected
                for origin,_,_ in origins for sid,_ in sessions)
    facts={"ordinaryActiveBindings":len(origins),"registrationEvents":total,
            "createdConversations":len(sessions),"selectedConversationMatches":matches,
            "submittedTurns":turns,"integrity":"ok"}
    identity=None
    if matches==len(origins)==len(sessions)==1:
        stat=database.stat()
        identity=(*origins[0],*sessions[0],stat.st_dev,stat.st_ino)
    return facts,identity


def observe_listener(origin, *, running):
    match=re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})",origin)
    check(match and 1024<int(match[1])<=65535 and int(match[1]) not in (5173,8774),
          "not_the_selected_local_browser_origin")
    port=int(match[1])
    until=time.monotonic()+35
    while time.monotonic()<until:
        if running:
            with closing(http.client.HTTPConnection("127.0.0.1",port,timeout=2)) as conn:
                try:
                    conn.request("GET","/")
                    response=conn.getresponse()
                    kind=response.getheader("Content-Type","").split(";",1)[0].lower()
                    document=response.read(32769)
                    if response.status==200 and kind=="text/html" and len(document)<=32768 and b'id="root"' in document:
                        return True
                except (OSError,http.client.HTTPException):
                    pass
        else:
            try:
                with socket.create_connection(("127.0.0.1",port),timeout=1):
                    pass
            except ConnectionRefusedError:
                return True
            except OSError:
                pass
        time.sleep(.25)
    return False


def stages(output):
    actions={"setup","review_local_sqlite","create_database","open_paired_workspace","close_optional_provider_wizard",
             "confirm_finish_later","stop_owned_workspace","confirm_stop_owned_workspace",
             "reopen_owned_workspace","stop_reopened_workspace","confirm_stop_reopened_workspace",
             "close_reopened_provider_wizard","confirm_reopened_finish_later"}
    observed={"first_run_paired_conversation_visible","public_setup_and_paired_conversation_verified",
              "first_run_stop_request_observed_at_modal","owned_workspace_stop_confirmed",
              "first_run_reopened_original_conversation_visible","public_same_workspace_reopened",
              "reopened_workspace_stop_confirmed"}
    observed.update("first_run_reopen_ax_"+suffix for suffix in ("acknowledged","cannot_complete","element_retired",
                                                                 "action_unsupported","access_disabled","other_response"))
    words=output.decode("ascii","replace").splitlines()
    return [word for word in words if word in observed or word in
            {"first_run_"+phase+"_"+action for action in actions for phase in ("attempt","pressed")}]


def shape(output):
    categories={"workspace_document_seen","selected_conversation_route","composer_seen","composer_disabled_observed",
                "send_control_seen","profile_choice_offered","conversation_reader_seen","conversation_composer_group_seen"}
    return sorted({word.removeprefix("first_run_") for word in output.decode("ascii","replace").splitlines()
                   if word in {"first_run_"+item for item in categories}})


def mounted_volume(image):
    observed=plistlib.loads(run(["/usr/bin/hdiutil","info","-plist"]).stdout)
    images=[row for row in observed["images"] if row.get("image-path") and Path(row["image-path"]).resolve()==image]
    check(len(images)<=1,"duplicate_mounted_image")
    if not images:
        return None
    mounts=[Path(row["mount-point"]) for row in images[0]["system-entities"] if row.get("mount-point")]
    if not mounts:
        return None
    check(len(mounts)==1 and mounts[0].parent==Path("/Volumes") and mounts[0].resolve(strict=True)==mounts[0],
          "unexpected_mount")
    check(os.statvfs(mounts[0]).f_flag & os.ST_RDONLY,"writable_disk_image")
    return mounts[0]


def selection(path, expected):
    check(HEX.fullmatch(expected) and digest(path)==expected,"direct_selector_changed")
    s = json.loads(path.read_bytes())
    fields={"schema","version","revision","core","compatibility","image","image_size","distribution","installer","apple_submission"}
    check(set(s)==fields and s["schema"]=="branespace.private_direct_installer.v1" and s["version"]=="0.1.0"
          and type(s["revision"]) is int and s["revision"]==1 and type(s["image_size"]) is int and 0<s["image_size"]<=2**31
          and re.fullmatch("[0-9a-f]{40}",s["core"])
          and all(HEX.fullmatch(s[k]) for k in ("compatibility","image","distribution","installer"))
          and re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",s["apple_submission"]),
          "direct_selector_invalid")
    return s


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection-sha256",required=True)
    a=parser.parse_args()
    os.umask(0o077)
    check(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
          and os.environ.get("GITHUB_REPOSITORY")=="branespaceai/branespace" and os.environ.get("GITHUB_RUN_ATTEMPT")=="1"
          and platform.system()=="Darwin" and os.geteuid()==os.getuid()!=0,"disposable_first_attempt_required")
    here=Path(__file__).resolve().parent
    packet=here.parent/"packet"
    s=selection(packet/"selection.json",a.selection_sha256)
    install,image=packet/"install.sh",packet/"Branespace.dmg"
    check(digest(install)==s["installer"] and digest(image)==s["image"] and image.stat().st_size==s["image_size"],
          "packet_changed")
    temp=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    area=temp/"direct-installation-check"
    area.mkdir(mode=0o700)
    proof=temp/"direct-proof"
    proof.mkdir(mode=0o700)
    app_home=Path(pwd.getpwuid(os.getuid()).pw_dir)
    target=app_home/"Applications/Branespace.app"
    database=app_home/".branespace/data/branespace.sqlite3"
    empty=area/"unused-home"
    mark=area/"press.attempt"
    result={"schema":"branespace.private_direct_installer_reopen.v1","selection":a.selection_sha256,
            "image":s["image"],"distribution":s["distribution"],"core":s["core"],
            "hosted":True,"pressed_count":0,"state":"host_check","installed_running":False,
            "installed_cli_verified":False}
    volume=None
    original=None
    try:
        check(run(["/usr/bin/sw_vers","-productVersion"]).stdout.strip()==b"27.0.1" and
              run(["/usr/bin/sw_vers","-buildVersion"]).stdout.strip()==b"26A434" and platform.machine()=="arm64",
              "host_coordinate_changed")
        check(run(["/usr/sbin/spctl","--status"]).stdout.strip()==b"assessments enabled","assessment_disabled")
        check(os.stat("/dev/console").st_uid==os.getuid() and Path.home()==app_home and not os.path.lexists(target) and
          not os.path.lexists("/Applications/Branespace.app") and not os.path.lexists(app_home/".branespace"),"ordinary_empty_aqua_required")
        run(["/bin/launchctl","print","gui/"+str(os.getuid())])
        run(["/usr/bin/xcrun","stapler","validate",image])
        run(["/bin/bash",install,"--verify-only","--image",image], wait=180)
        result["staple_and_original_installer_verified"]=True
        binary=area/"installer-button"
        shutil.copyfile(here/"InstallerButton.swift",area/"main.swift")
        run(["/usr/bin/xcrun","swiftc","-O","-module-cache-path",area/"swiftcache",area/"main.swift",here/"FirstRun.swift",
             "-o",binary],wait=240)
        native_env={k:os.environ[k] for k in ("GITHUB_ACTIONS","GITHUB_REPOSITORY","RUNNER_ENVIRONMENT","RUNNER_TEMP","HOME","TMPDIR") if k in os.environ}
        native_env["PATH"]="/usr/bin:/bin:/usr/sbin:/sbin"
        access=run([binary,"preflight"],env=native_env,tested=False)
        if access.returncode==77 and access.stdout.strip()==b"aqua_press_access_unavailable":
            result["state"]="aqua_access_unavailable_before_launch"
            return 77
        check(access.returncode==0 and access.stdout.strip()==b"aqua_press_access_available","native_preflight_refused")
        check(mounted_volume(image) is None,"image_already_mounted")
        # Launch Services opens the disk image and its actual application just
        # as Finder would. The preceding stock script was a read-only verifier.
        run(["/usr/bin/open",image],env=native_env)
        try:
            until=time.monotonic()+80
            while volume is None and time.monotonic()<until:
                volume=mounted_volume(image)
                if volume is None:
                    time.sleep(.5)
            check(volume is not None,"selected_image_not_mounted")
            source=volume/"Branespace.app"
            check(source.resolve(strict=True)==source and
                  digest(source/"Contents/Resources/distribution.json")==s["distribution"],"mounted_app_differs")
            run(["/usr/sbin/spctl","--assess","--type","execute",source])
            native_env["BRANESPACE_TEST_MOUNT"]=str(volume)
            run(["/usr/bin/open",source],env=native_env)
            result["finder_launch_services"]=True
            button=run([binary,"press",s["distribution"],mark],env=native_env,wait=260,tested=False)
            lines=button.stdout.decode("ascii","replace").splitlines()
            allowed={"ax_acknowledged","ax_cannot_complete","ax_element_retired","ax_action_unsupported",
                     "ax_access_disabled","ax_other_response","target_present","target_absent","source_running",
                     "source_closed","destination_process_present","destination_process_absent","copy_refused",
                     "reopen_refused","native_entry_refused"}
            result["installer_action_readback"]=[word.removeprefix("install_observation_") for word in lines
                if word in {"install_observation_"+category for category in allowed}]
            closed={"pressed_once_and_new_installed_app_running","press_recorded_installed_launch_unconfirmed",
                    "unrecorded_action","button_unavailable_before_press","already_attempted_or_unrecordable"}
            result["installer_final_category"]=lines[-1] if lines and lines[-1] in closed else "observer_stopped"
            if button.returncode==77 and not mark.exists():
                result["state"]="button_unavailable_before_press"
                return 77
            check(button.returncode==0 and lines[-1:]==["pressed_once_and_new_installed_app_running"] and
                  len(result["installer_action_readback"])==1 and
                  result["installer_action_readback"][0].startswith("ax_") and
                  mark.read_bytes()==(s["distribution"]+"\n").encode(),"native_press_or_reopen_unconfirmed")
            result["pressed_count"]=1
            result["installed_running"]=True
            res=target/"Contents/Resources"
            check(target.resolve(strict=True)==target and target.stat().st_uid==os.getuid() and
                  digest(res/"distribution.json")==s["distribution"] and
                  digest(res/"release/shell-compatibility.json")==s["compatibility"],"installed_owner_changed")
            dist=json.loads((res/"distribution.json").read_bytes())
            check(dist["installation_owner"]=="direct" and dist["version"]=="0.1.0" and dist["revision"]==1,
                  "incorrect_installed_owner")
            requirement='=anchor apple generic and certificate leaf[subject.OU] = "'+TEAM+'" and identifier "ai.branespace.desktop"'
            run(["/usr/bin/codesign","--verify","--deep","--strict","-R",requirement,target])
            run(["/usr/sbin/spctl","--assess","--type","execute",target])
            cli=target/"Contents/MacOS/BranespaceCLI"
            verified=run([cli,"shell","desktop","verify","--resources",res,"--home",empty],env=native_env)
            check(json.loads(verified.stdout)=={"state":"verified"} and not os.path.lexists(empty),"installed_cli_failed")
            result["installed_cli_verified"]=True
            check(not os.path.lexists(database),"fresh_storage_required")
            result["state"]="direct_install_confirmed_first_run_started"
            startup=run([binary,"first-run",s["distribution"],mark],env=native_env,wait=760,tested=False)
            result["public_first_run_stages"]=stages(startup.stdout)
            result["workspace_shape"]=shape(startup.stdout)
            result["user_cli_setup_or_pairing"]=False
            result["model_reply_measured"]=False
            if database.is_file():
                result["paired_conversation_sqlite"],original=sqlite_readback(database,area/"selected-conversation.sha256")
            if startup.returncode!=0:
                # Only a fixed program-defined category may enter the public pass/fail artifact.
                closed=startup.stdout.decode("ascii","replace").splitlines()[-1:] or ["first_run_observer_stopped"]
                result["first_run_last_category"]=closed[0] if re.fullmatch("first_run_[a-z_]{1,90}",closed[0]) else "first_run_observer_stopped"
                raise ValueError("first_run_unverified")
            check(result["public_first_run_stages"][-1:] == ["public_setup_and_paired_conversation_verified"],
                  "first_run_verdict_missing")
            store=result.get("paired_conversation_sqlite")
            check(store=={"ordinaryActiveBindings":1,"registrationEvents":1,"createdConversations":1,
                          "selectedConversationMatches":1,"submittedTurns":0,"integrity":"ok"},"durable_conversation_unconfirmed")
            check(original is not None, "original_workspace_identity_unavailable")
            result["original_listener_responded"]=observe_listener(original[0],running=True)
            check(result["original_listener_responded"],"original_shell_listener_unavailable")
            stopped=run([binary,"shutdown",s["distribution"],mark],env=native_env,wait=125,tested=False)
            result["owned_shutdown_stages"]=stages(stopped.stdout)
            result["owned_workspace_stop_confirmed"]=stopped.returncode==0 and result["owned_shutdown_stages"][-1:]==["owned_workspace_stop_confirmed"]
            check(result["owned_workspace_stop_confirmed"],"initial_stop_unconfirmed")
            result["original_listener_closed"]=observe_listener(original[0],running=False)
            check(result["original_listener_closed"],"original_listener_not_stopped")
            with (area/"selected-origin.sha256").open("x", encoding="ascii") as marker:
                marker.write(hashlib.sha256(original[0].encode("ascii")).hexdigest())
            resumed=run([binary,"reopen",s["distribution"],mark],env=native_env,wait=340,tested=False)
            prefix="first_run_reopen_observation_"
            kinds={"browser_unavailable","browser_background","browser_foreground","focused_window_unavailable",
                   "original_origin_document","bare_origin_path","explicit_root_path","other_role_path",
                   "fragment_present","no_selected_document","multiple_selected_documents","same_conversation_route",
                   "different_conversation_route","normal_composer_visible","onboarding_present"}
            result["reopen_presentation"]=sorted({word[len(prefix):] for word in resumed.stdout.decode("ascii","replace").splitlines()
                                                  if word in {prefix+k for k in kinds}})
            result["reopen_stages"]=stages(resumed.stdout)
            if resumed.returncode:
                final=resumed.stdout.decode("ascii","replace").splitlines()[-1:] or ["first_run_observer_stopped"]
                result["first_run_last_category"]=final[0] if re.fullmatch("first_run_[a-z_]{1,90}",final[0]) else "first_run_observer_stopped"
            result["reopened_listener_responded"]=observe_listener(original[0],running=True)
            after,current=sqlite_readback(database,area/"selected-conversation.sha256")
            result["reopened_conversation_sqlite"]=after
            result["same_database_inode"]=current is not None and current[-2:]==original[-2:]
            result["same_registered_binding_and_origin"]=current is not None and current[:3]==original[:3]
            result["same_conversation_and_creation_event"]=current is not None and current[3:5]==original[3:5]
            check(resumed.returncode==0 and result["reopen_stages"][-1:]==["public_same_workspace_reopened"] and
                  result["reopened_listener_responded"] and after==store and current==original,"native_reopen_unverified")
            result["state"]="verified"
            return 0
        finally:
            if (area/"reopen_owned_workspace.attempt").is_file() and not (area/"stop_reopened_workspace.attempt").exists():
                finished=run([binary,"shutdown-reopened",s["distribution"],mark],env=native_env,wait=125,tested=False)
                result["reopened_shutdown_stages"]=stages(finished.stdout)
                result["reopened_workspace_stop_confirmed"]=finished.returncode==0 and result["reopened_shutdown_stages"][-1:]==["reopened_workspace_stop_confirmed"]
                if result["reopened_workspace_stop_confirmed"] and original:
                    result["reopened_listener_closed"]=observe_listener(original[0],running=False)
                if result.get("state")=="verified" and (not result["reopened_workspace_stop_confirmed"] or
                                                         not result.get("reopened_listener_closed")):
                    result["state"]="cleanup_unconfirmed"
            elif (area/"setup.attempt").is_file() and (area/"open_paired_workspace.attempt").is_file() and not (area/"stop_owned_workspace.attempt").exists():
                stopped=run([binary,"shutdown",s["distribution"],mark],env=native_env,wait=125,tested=False)
                result["owned_shutdown_stages"]=stages(stopped.stdout)
                result["owned_workspace_stop_confirmed"]=stopped.returncode==0 and result["owned_shutdown_stages"][-1:]==["owned_workspace_stop_confirmed"]
            close=run([binary,"close",s["distribution"],mark],env=native_env,wait=20,tested=False)
            result["harness_owned_apps_closed"]=close.returncode==0 and close.stdout.strip()==b"closed"
            if volume is not None:
                check(mounted_volume(image)==volume,"mounted_image_identity_changed")
                run(["/usr/bin/hdiutil","detach",volume],wait=35)
                result["owned_image_detached"]=mounted_volume(image) is None
            if not result["harness_owned_apps_closed"] or result.get("state")=="cleanup_unconfirmed":
                result["state"]="cleanup_unconfirmed"
                raise ValueError("owned_app_cleanup_incomplete")
    except Exception:
        if mark.exists() and result["state"] not in ("cleanup_unconfirmed","direct_install_confirmed_first_run_started"):
            result["state"]="press_intent_incomplete"
        raise
    finally:
        result["press_intent_recorded"]=mark.exists()
        if result["press_intent_recorded"] and result["pressed_count"]==0: result["pressed_count"]=None
        write(proof/"observed.json",result)
        (proof/"selection.json").write_bytes((packet/"selection.json").read_bytes())


if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as exc:
        print("Direct native observation stopped:",type(exc).__name__,file=sys.stderr)
        raise SystemExit(1)
