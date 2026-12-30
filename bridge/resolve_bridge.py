#!/usr/bin/env python3
"""relink bridge: one JSON request on stdin -> one JSON response on stdout.

The Blood app spawns this script once per request, writes the request and reads the
response. Nothing is kept between calls, so a crashed or killed bridge cannot leave the
app in a strange state. Anything diagnostic goes to stderr.

    echo '{"op":"ping"}' | python3 resolve_bridge.py
    python3 resolve_bridge.py --selftest        # no Resolve needed

Requests:
    {"op": "ping"}
    {"op": "project"}
    {"op": "list"}
    {"op": "apply", "actions": [
        {"kind": "relink_folder", "media_ids": ["..."], "folder": "/new/folder"},
        {"kind": "replace_clip", "media_id": "...", "path": "/new/file.mp4",
         "preserve_subclips": true}]}
    {"op": "select", "media_id": "..."}

Responses are {"ok": true, ...} or {"ok": false, "error": CODE, "hint": TEXT?}.
"""
import json
import os
import sys

# Per-platform defaults from Resolve's scripting README. RESOLVE_SCRIPT_API and
# RESOLVE_SCRIPT_LIB override them.
LINUX_ROOTS = ("/opt/resolve", "/home/resolve")
DEFAULTS = {
    "darwin": (
        "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting",
        "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so",
    ),
    "win32": (
        os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Blackmagic Design",
                     "DaVinci Resolve", "Support", "Developer", "Scripting"),
        r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll",
    ),
}

# Resolve clip property -> JSON field (must match `Clip` in src/model.blood).
CLIP_KEYS = {
    "File Path": "file_path",
    "File Name": "file_name",
    "Online Status": "online",
    "Type": "kind",
    "Duration": "duration",
    "FPS": "fps",
    "Resolution": "resolution",
    "Frames": "frames",
}


class BridgeError(Exception):
    def __init__(self, code, hint=None):
        super().__init__(code)
        self.code = code
        self.hint = hint


# ---------------------------------------------------------------- connection

def scripting_paths():
    api = os.environ.get("RESOLVE_SCRIPT_API")
    lib = os.environ.get("RESOLVE_SCRIPT_LIB")
    if sys.platform == "linux":
        for root in LINUX_ROOTS:
            if api is None and os.path.isdir(os.path.join(root, "Developer", "Scripting", "Modules")):
                api = os.path.join(root, "Developer", "Scripting")
            if lib is None and os.path.isfile(os.path.join(root, "libs", "Fusion", "fusionscript.so")):
                lib = os.path.join(root, "libs", "Fusion", "fusionscript.so")
    else:
        default_api, default_lib = DEFAULTS.get(sys.platform, (None, None))
        api = api or default_api
        lib = lib or default_lib
    return api, lib


def connect():
    api, lib = scripting_paths()
    modules = os.path.join(api, "Modules") if api else None
    if not modules or not os.path.isdir(modules):
        raise BridgeError("scripting_module_missing",
                          "DaVinci Resolve scripting modules not found; set RESOLVE_SCRIPT_API")
    if lib and os.path.isfile(lib):
        os.environ.setdefault("RESOLVE_SCRIPT_LIB", lib)
    sys.path.insert(0, modules)
    import DaVinciResolveScript as dvr  # needs the path set up above
    resolve = dvr.scriptapp("Resolve")
    if resolve is None:
        raise BridgeError("not_connected",
                          "DaVinci Resolve is not running, or external scripting is off "
                          "(Preferences > System > General > External scripting using).")
    return resolve


# ---------------------------------------------------------------- media pool

def walk_media_pool(mp):
    """Yields (clip, folder, folder_path) for every clip, depth first; folder paths use "/"."""
    stack = [(mp.GetRootFolder(), "")]
    while stack:
        folder, path = stack.pop()
        for clip in folder.GetClipList() or []:
            yield clip, folder, path
        subs = list(folder.GetSubFolderList() or [])
        for sub in reversed(subs):
            name = sub.GetName() or ""
            stack.append((sub, path + "/" + name if path else name))


def clip_record(clip, folder_path):
    props = clip.GetClipProperty() or {}
    rec = {
        "media_id": clip.GetMediaId() or "",
        "name": clip.GetName() or "",
        "folder": folder_path,
    }
    for key, field in CLIP_KEYS.items():
        value = props.get(key)
        if value is None:
            value = 0.0 if field == "fps" else ""
        elif field == "fps":
            try:
                value = float(value)
            except (TypeError, ValueError):
                value = 0.0
        elif not isinstance(value, str):
            value = str(value)
        rec[field] = value
    return rec


def current_project(resolve):
    project = resolve.GetProjectManager().GetCurrentProject()
    if project is None:
        raise BridgeError("no_project", "No project is open in DaVinci Resolve.")
    return project


def expect_project(resolve, req):
    """The current project, refused when the caller meant another one: the user may
    switch projects in Resolve while the tool's window still shows the old one."""
    project = current_project(resolve)
    wanted = req.get("project")
    if wanted and project.GetName() != wanted:
        raise BridgeError("project_changed",
                          "Resolve has the project {!r} open, not {!r}.".format(project.GetName(), wanted))
    return project


def items_by_media_id(mp):
    """media_id -> clip for every clip that has an id."""
    found = {}
    for clip, _folder, _path in walk_media_pool(mp):
        media_id = clip.GetMediaId()
        if media_id:
            found[media_id] = clip
    return found


def timeline_items_of(project, media_id):
    """(timeline_item, flags) for every timeline item that uses the media pool item."""
    found = []
    for index in range(1, (project.GetTimelineCount() or 0) + 1):
        timeline = project.GetTimelineByIndex(index)
        for track in ("video", "audio"):
            for number in range(1, (timeline.GetTrackCount(track) or 0) + 1):
                for item in timeline.GetItemListInTrack(track, number) or []:
                    used = item.GetMediaPoolItem()
                    if used is not None and used.GetMediaId() == media_id:
                        found.append((item, list(item.GetFlagList() or [])))
    return found


def replace_clip(project, item, media_id, path, preserve):
    """ReplaceClip* drops the clip's flags (measured on Resolve 21.2), so they are
    collected first and put back on the pool item and its timeline items."""
    flags = list(item.GetFlagList() or [])
    used = timeline_items_of(project, media_id)
    if preserve:
        ok = bool(item.ReplaceClipPreserveSubClip(path))
    else:
        ok = bool(item.ReplaceClip(path))
    if ok:
        restore_flags(item, flags)
        for tl_item, tl_flags in used:
            restore_flags(tl_item, tl_flags)
    return ok


def restore_flags(item, flags):
    """Puts back the flags ReplaceClip* dropped; never adds one twice."""
    present = set(item.GetFlagList() or [])
    for color in flags:
        if color not in present:
            item.AddFlag(color)


# ---------------------------------------------------------------- operations

def op_ping(resolve, _req):
    return {"product": resolve.GetProductName() or "", "version": resolve.GetVersionString() or ""}


def op_project(resolve, _req):
    project = resolve.GetProjectManager().GetCurrentProject()
    return {"name": project.GetName() if project else None}


def op_list(resolve, _req):
    project = current_project(resolve)
    clips = [clip_record(clip, path) for clip, _folder, path in walk_media_pool(project.GetMediaPool())]
    return {"project": project.GetName() or "", "clips": clips}


def op_apply(resolve, req):
    project = expect_project(resolve, req)
    mp = project.GetMediaPool()
    items = items_by_media_id(mp)
    results = []
    for action in req.get("actions") or []:
        kind = action.get("kind")
        if kind == "relink_folder":
            ids = [m for m in action.get("media_ids") or [] if m in items]
            ok = bool(ids) and bool(mp.RelinkClips([items[m] for m in ids], action.get("folder") or ""))
            results.append({"kind": kind, "media_ids": ids, "ok": ok})
        elif kind == "replace_clip":
            item = items.get(action.get("media_id"))
            path = action.get("path") or ""
            if item is None or not path:
                results.append({"kind": kind, "media_id": action.get("media_id"), "path": path,
                                "ok": False, "error": "unknown_media_id" if item is None else "bad_path"})
                continue
            if action.get("preserve_subclips", True):
                ok = replace_clip(project, item, action.get("media_id"), path, True)
            else:
                ok = replace_clip(project, item, action.get("media_id"), path, False)
            results.append({"kind": kind, "media_id": action.get("media_id"), "path": path,
                            "ok": ok, "error": None if ok else "replace_failed"})
        else:
            results.append({"kind": kind, "ok": False, "error": "unknown_action"})
    return {"results": results}


def op_select(resolve, req):
    """Shows a clip in Resolve's media pool: the Media page, its folder, the clip selected."""
    project = expect_project(resolve, req)
    mp = project.GetMediaPool()
    media_id = req.get("media_id")
    for clip, folder, _path in walk_media_pool(mp):
        if clip.GetMediaId() == media_id:
            # The pool is only in sight from the Media page (measured on Resolve 21.2).
            resolve.OpenPage("media")
            mp.SetCurrentFolder(folder)
            mp.SetSelectedClip(clip)
            return {"selected": True}
    raise BridgeError("unknown_media_id", "The clip is no longer in the media pool.")


OPS = {
    "ping": op_ping,
    "project": op_project,
    "list": op_list,
    "apply": op_apply,
    "select": op_select,
}


# ---------------------------------------------------------------- entry

def handle(req):
    if not isinstance(req, dict) or req.get("op") not in OPS:
        raise BridgeError("bad_request", 'expected {"op": ping|project|list|apply|select}')
    return OPS[req["op"]](connect(), req)


def respond(stream, payload):
    stream.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
    stream.flush()


def main(argv):
    if "--selftest" in argv:
        return selftest()
    out = sys.stdout.buffer  # keep stdout for the response only
    real_stdout = sys.stdout
    sys.stdout = sys.stderr
    try:
        try:
            req = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        except ValueError:
            raise BridgeError("bad_request", "the request is not valid JSON")
        payload = {"ok": True}
        payload.update(handle(req))
        respond(out, payload)
        return 0
    except BridgeError as err:
        payload = {"ok": False, "error": err.code}
        if err.hint:
            payload["hint"] = err.hint
        respond(out, payload)
        return 0
    except Exception as err:  # anything else: report, never hang the caller
        import traceback
        traceback.print_exc()
        respond(out, {"ok": False, "error": "internal", "hint": str(err)})
        return 0
    finally:
        sys.stdout = real_stdout


# ---------------------------------------------------------------- selftest

class FakeClip:
    def __init__(self, media_id, name, file_path, online="Online"):
        self._id, self._name, self._flags = media_id, name, []
        self._props = {"File Path": file_path, "File Name": file_path.rsplit("/", 1)[-1],
                       "Online Status": online, "Type": "Video", "Duration": "00:00:01:00",
                       "FPS": 25.0, "Resolution": "1920x1080", "Frames": "25"}

    def GetMediaId(self):
        return self._id

    def GetName(self):
        return self._name

    def GetClipProperty(self, key=None):
        return dict(self._props) if key is None else self._props.get(key)

    def GetFlagList(self):
        return tuple(self._flags)

    def AddFlag(self, color):
        self._flags.append(color)
        return True

    def ReplaceClipPreserveSubClip(self, path):
        self._flags = []  # Resolve drops the flags on ReplaceClip*
        self._props["File Path"] = path
        self._props["File Name"] = path.rsplit("/", 1)[-1]
        return True

    def ReplaceClip(self, path):
        return self.ReplaceClipPreserveSubClip(path)


class FakeTimelineItem:
    def __init__(self, clip, flags):
        self._clip, self._flags = clip, list(flags)

    def GetMediaPoolItem(self):
        return self._clip

    def GetFlagList(self):
        return tuple(self._flags)

    def AddFlag(self, color):
        self._flags.append(color)
        return True


class FakeTimeline:
    def __init__(self, items):
        self._items = list(items)

    def GetTrackCount(self, track):
        return 1 if track == "video" else 0

    def GetItemListInTrack(self, track, _index):
        return tuple(self._items) if track == "video" else ()


class FakeFolder:
    def __init__(self, name, clips, subs=()):
        self._name, self._clips, self._subs = name, list(clips), list(subs)

    def GetName(self):
        return self._name

    def GetClipList(self):
        return tuple(self._clips)

    def GetSubFolderList(self):
        return tuple(self._subs)


class FakeMediaPool:
    def __init__(self, root):
        self.root, self.current, self.selected, self.relinks = root, root, None, []

    def GetRootFolder(self):
        return self.root

    def RelinkClips(self, items, folder):
        self.relinks.append(([i.GetMediaId() for i in items], folder))
        for item in items:
            name = item.GetClipProperty("File Name")
            item.ReplaceClipPreserveSubClip(folder + "/" + name)
        return True

    def SetCurrentFolder(self, folder):
        self.current = folder
        return True

    def SetSelectedClip(self, item):
        self.selected = item
        return True


class FakeResolve:
    def __init__(self, clips):
        sub = FakeFolder("B-Roll", clips[1:])
        self.mp = FakeMediaPool(FakeFolder("Media Pool", clips[:1], [sub]))
        clips[0].AddFlag("Red")
        self.timeline = FakeTimeline([FakeTimelineItem(clips[0], ["Red"])])

    def GetProductName(self):
        return "Fake Resolve"

    def GetVersionString(self):
        return "0.0"

    def OpenPage(self, page):
        self.page = page
        return True

    def GetProjectManager(self):
        return self

    def GetCurrentProject(self):
        return self

    def GetName(self):
        return "Selftest"

    def GetMediaPool(self):
        return self.mp

    def GetTimelineCount(self):
        return 1

    def GetTimelineByIndex(self, _index):
        return self.timeline


def selftest():
    clips = [FakeClip("id1", "A001.MP4", "/old/A001.MP4", "Offline"),
             FakeClip("id2", "A002.MP4", "/old/A002.MP4", "Offline")]
    fake = FakeResolve(clips)
    checks = 0

    def run(req):
        return OPS[req["op"]](fake, req)

    out = run({"op": "ping"})
    assert out == {"product": "Fake Resolve", "version": "0.0"}, out
    out = run({"op": "list"})
    assert [c["media_id"] for c in out["clips"]] == ["id1", "id2"], out
    assert out["clips"][1]["folder"] == "B-Roll" and out["clips"][0]["folder"] == "", out
    assert out["clips"][0]["online"] == "Offline" and out["clips"][0]["fps"] == 25.0, out
    assert out["clips"][0]["file_name"] == "A001.MP4", out
    out = run({"op": "apply", "actions": [
        {"kind": "replace_clip", "media_id": "id1", "path": "/new/A001.MP4"},
        {"kind": "replace_clip", "media_id": "nope", "path": "/x"},
        {"kind": "relink_folder", "media_ids": ["id2"], "folder": "/new"},
        {"kind": "bogus"}]})
    kinds = [(r["kind"], r["ok"]) for r in out["results"]]
    assert kinds == [("replace_clip", True), ("replace_clip", False), ("relink_folder", True),
                     ("bogus", False)], kinds
    assert clips[0].GetClipProperty("File Path") == "/new/A001.MP4"
    assert clips[1].GetClipProperty("File Path") == "/new/A002.MP4"
    assert clips[0].GetFlagList() == ("Red",), clips[0].GetFlagList()  # flags restored
    tl_item = fake.timeline.GetItemListInTrack("video", 1)[0]
    assert tl_item.GetFlagList() == ("Red",), tl_item.GetFlagList()
    assert fake.mp.relinks == [(["id2"], "/new")], fake.mp.relinks
    out = run({"op": "select", "media_id": "id2", "project": "Selftest"})
    assert out == {"selected": True} and fake.mp.selected is clips[1], out
    assert fake.mp.current.GetName() == "B-Roll", fake.mp.current.GetName()
    assert fake.page == "media", fake.page  # the pool is in sight from there
    # Another project open in Resolve than the one the caller meant: nothing happens.
    relinks = list(fake.mp.relinks)
    for op in ({"op": "apply", "project": "Other", "actions": [{"kind": "relink_folder", "media_ids": ["id2"], "folder": "/x"}]},
               {"op": "select", "project": "Other", "media_id": "id2"}):
        try:
            run(op)
            raise AssertionError("project_changed expected")
        except BridgeError as err:
            assert err.code == "project_changed", err.code
    assert fake.mp.relinks == relinks and fake.mp.selected is clips[1]
    try:
        run({"op": "select", "media_id": "?"})
        raise AssertionError("unknown_media_id expected")
    except BridgeError as err:
        assert err.code == "unknown_media_id"
    try:
        handle({"op": "nope"})
        raise AssertionError("bad_request expected")
    except BridgeError as err:
        assert err.code == "bad_request"
    checks = 20
    print("selftest ok ({})".format(checks))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
