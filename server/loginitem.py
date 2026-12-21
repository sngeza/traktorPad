#!/usr/bin/env python3
"""Runs the TraktorPad server at login (a LaunchAgent), restarting it if it exits.

    python3 server/loginitem.py install [server options]   # default: start.sh's
    python3 server/loginitem.py status
    python3 server/loginitem.py restart
    python3 server/loginitem.py uninstall

The agent runs start.sh, so `install --led-brightness 0.1` works as it would
there. Output goes to ~/Library/Logs/traktorpad.log.
"""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "com.traktorpad.server"
ROOT = Path(__file__).resolve().parent.parent
START = ROOT / "start.sh"
PLIST = Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")
LOG = Path.home() / "Library" / "Logs" / "traktorpad.log"
DOMAIN = "gui/%d" % os.getuid()


def agent_plist(extra_args, python):
    # launchd's PATH is /usr/bin:/bin:/usr/sbin:/sbin; put the python3 found
    # now (e.g. Homebrew's) first, so start.sh runs the same one as the terminal.
    path = ":".join(dict.fromkeys([str(Path(python).parent), "/usr/bin", "/bin",
                                   "/usr/sbin", "/sbin"]))
    return {
        "Label": LABEL,
        "ProgramArguments": ["/bin/sh", str(START)] + list(extra_args),
        "WorkingDirectory": str(ROOT),
        "EnvironmentVariables": {"PATH": path, "PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "ProcessType": "Interactive",
        "StandardOutPath": str(LOG),
        "StandardErrorPath": str(LOG),
    }


def launchctl(*args, check=False):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=check)


def loaded():
    return launchctl("print", "%s/%s" % (DOMAIN, LABEL)).returncode == 0


def install(extra_args):
    python = shutil.which("python3") or sys.executable
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump(agent_plist(extra_args, python), f)
    if loaded():
        launchctl("bootout", "%s/%s" % (DOMAIN, LABEL))
    result = launchctl("bootstrap", DOMAIN, str(PLIST))
    if result.returncode != 0:
        sys.exit("launchctl bootstrap failed: %s" % result.stderr.strip())
    print("Installed %s; it starts now and at every login." % PLIST)
    print("Server options: %s" % (" ".join(extra_args) or "start.sh's defaults"))
    print("Log: %s" % LOG)


def uninstall():
    if loaded():
        launchctl("bootout", "%s/%s" % (DOMAIN, LABEL))
    PLIST.unlink(missing_ok=True)
    print("Removed the login item. The server is stopped.")


def restart():
    if not loaded():
        sys.exit("Not installed. Run: python3 server/loginitem.py install")
    launchctl("kickstart", "-k", "%s/%s" % (DOMAIN, LABEL), check=True)
    print("Restarted.")


def status():
    if not loaded():
        print("Login item: not installed")
        return
    info = launchctl("print", "%s/%s" % (DOMAIN, LABEL)).stdout
    fields = dict(line.strip().split(" = ", 1) for line in info.splitlines()
                  if line.startswith("\t") and not line.startswith("\t\t") and " = " in line)
    print("Login item: %s, pid %s" % (fields.get("state", "?"), fields.get("pid", "-")))

    sys.path.insert(0, str(ROOT / "server"))
    import traktorpad
    key = traktorpad.load_key()
    for ip in traktorpad.lan_addresses():
        print("iPad URL:   http://%s:%d/k/%s/" % (ip, traktorpad.DEFAULT_PORT, key))

    pid = fields.get("pid")
    held = bool(pid) and subprocess.run(["pgrep", "-P", pid, "caffeinate"],
                                        capture_output=True).returncode == 0
    print("Mac:        %s" % ("kept awake (a deck is playing)" if held else "may sleep"))
    if LOG.exists():
        print("\nLast log lines (%s):" % LOG)
        print("".join(LOG.read_text(errors="replace").splitlines(True)[-8:]), end="")


def main(argv):
    command, rest = (argv[0], argv[1:]) if argv else ("status", [])
    if command == "install":
        install(rest)
    elif command == "uninstall":
        uninstall()
    elif command == "restart":
        restart()
    elif command == "status":
        status()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
