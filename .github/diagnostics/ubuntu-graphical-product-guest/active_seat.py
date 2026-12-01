"""Rebind real hardware input to the one disposable, unlocked GNOME user session."""
import os
from pathlib import Path
import re
import subprocess
import time


def command(*args):
    return subprocess.check_output(["/usr/bin/loginctl", "--no-ask-password", *args],text=True,timeout=4).strip()


def value(kind, identity, prop):
    return command("show-"+kind,identity,"-p",prop,"--value")


def ensure():
    if os.environ.get("XDG_SESSION_TYPE") != "wayland":
        return
    expected=str(os.getuid())
    if expected=="0":
        raise RuntimeError("The graphical test requires the ordinary owner")
    sessions=[line.split()[0] for line in command("list-sessions","--no-legend","--no-pager").splitlines()
              if re.match(r"^\s*\S+\s+"+expected+r"\s+braneqa\s+seat0\s",line)]
    sessions=[session for session in sessions if value("session",session,"Class")=="user"
              and value("session",session,"Type")=="wayland" and value("session",session,"User")==expected]
    if len(sessions)!=1:
        raise RuntimeError("Cannot identify a unique ordinary graphical seat")
    session=sessions[0]
    def facts():
        return (value("seat","seat0","ActiveSession")==session,value("session",session,"Active"),
                value("session",session,"LockedHint"),value("session",session,"VTNr"),
                Path("/sys/class/tty/tty0/active").read_text().strip())
    first=facts()
    print("GNOME_HARDWARE_SEAT",*first,flush=True)
    if first[2]!="no":
        raise RuntimeError("The synthetic GUI owner is locked")
    if not first[0] or first[1]!="yes" or first[4]!="tty"+first[3]:
        # Switch only to this authenticated, already-unlocked user's session.
        command("activate",session)
        until=time.monotonic()+3
        while time.monotonic()<until:
            now=facts()
            if now[0] and now[1:3]==("yes","no") and now[4]=="tty"+now[3]:
                print("GNOME_HARDWARE_SEAT_REACQUIRED",*now,flush=True)
                return
            time.sleep(.15)
        raise RuntimeError("The ordinary unlocked session does not own the hardware seat")
