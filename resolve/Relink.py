#!/usr/bin/env python3
"""Starts the Relink window from DaVinci Resolve's menu (Workspace > Scripts > Relink).

Resolve lists this file as a menu entry once it lies in its scripts folder for the
current user, under `Utility`, which shows on every page. It scans that folder at
startup only, so Resolve has to be restarted once after installing.

    Linux:   ~/.local/share/DaVinciResolve/Fusion/Scripts/Utility/
    macOS:   ~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/
    Windows: %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\

The window opens as a process of its own and this script returns at once, so Resolve
does not wait. What it prints goes to Resolve's console (Workspace > Console) and to
ResolveDebug.txt in Resolve's logs folder; the window's own output goes to
launcher.log in the tool's state folder.
"""
import os
import subprocess
import time

# The folder with the `relink` binary and `bridge/`. Resolve runs the script text
# without `__file__`, so the path cannot follow the script's location: change it here
# when the project moves.
PROJECT = "/home/michael/.zcode/workspace/draft-14ca9a3c-ec3e-4b0a-874a-c9fe2b206003"


def open_log():
    """The tool's state folder is where the window keeps its files; the log joins them."""
    home = os.path.expanduser("~")
    if os.name == "nt":
        folder = os.path.join(os.environ.get("LOCALAPPDATA", home), "Relink", "State")
    elif os.uname().sysname == "Darwin":
        folder = os.path.join(home, "Library", "Application Support", "Relink")
    else:
        folder = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.join(home, ".local", "state")), "relink")
    try:
        os.makedirs(folder, exist_ok=True)
        return open(os.path.join(folder, "launcher.log"), "ab")
    except OSError:
        return None


def main():
    binary = os.path.join(PROJECT, "relink")
    bridge = os.path.join(PROJECT, "bridge", "resolve_bridge.py")
    missing = [p for p in (binary, bridge) if not os.path.isfile(p)]
    if missing:
        print("Relink: nicht gefunden - " + "; ".join(missing))
        return
    log = open_log()
    # The binary looks for its adapter next to the working directory; the variable makes
    # that independent of where Resolve starts it.
    env = dict(os.environ, RELINK_BRIDGE=bridge)
    try:
        window = subprocess.Popen(
            [binary],
            cwd=PROJECT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log if log is not None else subprocess.DEVNULL,
            stderr=log if log is not None else subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as error:
        print("Relink: Start fehlgeschlagen - " + str(error))
        return
    if log is not None:
        log.write(("--- %s pid %d\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), window.pid)).encode("utf-8"))
        log.close()
    print("Relink: Fenster geoeffnet fuer " + PROJECT)


main()
