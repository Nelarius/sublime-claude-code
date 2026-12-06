"""Connects Sublime Text to Claude Code without changing how the editor behaves.

Every window that has folders open gets its own server and lock file, listing
only that window's folders. Claude Code matches a session to the lock file whose
folders contain its working directory, so a session sees only its own window.

Apart from the commands and the window-closing hook at the bottom, everything
that talks to a client or touches ``_bridges`` runs on Sublime's async thread.
"""

import json
import os
import pathlib
import secrets

import sublime
import sublime_plugin

from .claude_ide import lockfile, mcp, websocket

STATUS_KEY = "claude_code"
SELECTION_DEBOUNCE_MS = 100
# Claude Code starts listening for selections shortly after it says it connected.
GREETING_DELAY_MS = 500
# Folders can be added and removed without any event, so check them this often.
WINDOW_SYNC_MS = 2000
DIFF_HINT = 'To see diffs in Claude Code, set "Diff tool" to "terminal" in /config'

_bridges = {}  # window id -> Bridge
_running = False


class Bridge:
    """The server, lock file and selection state of one window."""

    def __init__(self, window):
        self._window = window
        self._token = secrets.token_hex(16)
        self._server = websocket.Server(
            self._token,
            on_open=lambda connection: sublime.set_timeout_async(self._refresh_status),
            on_message=lambda connection, text: sublime.set_timeout_async(
                lambda: self._receive(connection, text)
            ),
            on_close=lambda connection: sublime.set_timeout_async(self._refresh_status),
        )
        self._port = None
        self._folders = None
        self._latest_selection = None
        self._selection_generation = 0
        self._running = False
        self._tools = _context_tools(window, lambda: self._latest_selection)

    def start(self, folders):
        self._port = self._server.start()
        self._running = True
        self.refresh_lock(folders)
        self.schedule_selection()
        print("[Claude Code] listening on port {} for {}".format(
            self._port, ", ".join(folders)))

    def stop(self):
        if not self._running:
            return
        self._running = False
        self._server.stop()
        lockfile.remove(self._port)
        for view in self._window.views():
            view.erase_status(STATUS_KEY)

    @property
    def connected(self):
        return bool(self._server.connections())

    def notify(self, method, params):
        self._server.broadcast(mcp.notification(method, params))

    def show_status(self, view):
        if self._running and self.connected:
            view.set_status(STATUS_KEY, "Claude Code connected")
        else:
            view.erase_status(STATUS_KEY)

    def refresh_lock(self, folders):
        """Rewrite the lock file if the folders changed or it went missing."""
        if folders != self._folders or not os.path.exists(lockfile.path(self._port)):
            lockfile.write(self._port, self._token, folders)
            self._folders = folders

    def schedule_selection(self):
        """Publish the selection once it has stopped changing."""
        self._selection_generation += 1
        generation = self._selection_generation

        def publish():
            if self._running and generation == self._selection_generation:
                self._publish_selection()

        sublime.set_timeout_async(publish, SELECTION_DEBOUNCE_MS)

    def _publish_selection(self):
        selection = _selection(self._window.active_view())
        if selection is None:
            # Focus is on something that is not a file, such as a terminal tab.
            # Keep sharing the last file unless it has since been closed.
            latest = self._latest_selection
            if latest is None or self._window.find_open_file(latest["filePath"]):
                return
            self._latest_selection = None
            self.notify("selection_changed", _no_selection())
        elif selection != self._latest_selection:
            self._latest_selection = selection
            self.notify("selection_changed", selection)

    def _receive(self, connection, text):
        if not self._running:
            return
        try:
            message = json.loads(text)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        if message.get("method") == "ide_connected":
            sublime.set_timeout_async(lambda: self._greet(connection), GREETING_DELAY_MS)
            return
        if _is_diff_request(message):
            # We show no diffs, yet Claude Code has now left it out of its prompt.
            sublime.status_message(DIFF_HINT)
        reply = mcp.respond(message, self._tools)
        if reply is not None:
            connection.send_text(reply)

    def _greet(self, connection):
        """Tell a new session what is selected without waiting for a change."""
        selection = _selection(self._window.active_view()) or self._latest_selection
        if self._running and selection is not None:
            connection.send_text(mcp.notification("selection_changed", selection))

    def _refresh_status(self):
        for view in self._window.views():
            self.show_status(view)


# ---------- one bridge per window ----------


def _sync_windows():
    """Give each window with folders a bridge, and keep its lock file current."""
    windows = {window.id(): window for window in sublime.windows()}
    for window_id in list(_bridges):
        if window_id not in windows:
            _forget(window_id)
    for window_id, window in windows.items():
        folders = _workspace_folders(window)
        bridge = _bridges.get(window_id)
        if bridge is None:
            if folders:
                bridge = Bridge(window)
                bridge.start(folders)
                _bridges[window_id] = bridge
        elif folders:
            bridge.refresh_lock(folders)
        else:
            # A lock file without folders matches no session; drop it.
            _forget(window_id)


def _sync_loop():
    if _running:
        _sync_windows()
        sublime.set_timeout_async(_sync_loop, WINDOW_SYNC_MS)


def _forget(window_id):
    bridge = _bridges.pop(window_id, None)
    if bridge is not None:
        bridge.stop()


def _bridge_for(view):
    window = view.window() if view else None
    return _bridges.get(window.id()) if window else None


def _is_diff_request(message):
    params = message.get("params")
    return (
        message.get("method") == "tools/call"
        and isinstance(params, dict)
        and params.get("name") == "openDiff"
    )


def _workspace_folders(window):
    folders = []
    for folder in window.folders():
        if folder not in folders:
            folders.append(folder)
    return folders


def _file_uri(path):
    return pathlib.Path(path).as_uri()


def _selection(view):
    """Describe the first selection of a view that is backed by a file."""
    path = view.file_name() if view else None
    if path is None or len(view.sel()) == 0:
        return None
    region = view.sel()[0]
    start_row, start_column = view.rowcol(region.begin())
    end_row, end_column = view.rowcol(region.end())
    return {
        "text": view.substr(region),
        "filePath": path,
        "fileUrl": _file_uri(path),
        "selection": {
            "start": {"line": start_row, "character": start_column},
            "end": {"line": end_row, "character": end_column},
            "isEmpty": region.empty(),
        },
    }


def _no_selection():
    origin = {"line": 0, "character": 0}
    return {"text": "", "selection": {"start": origin, "end": origin, "isEmpty": True}}


def _mention(view, region):
    first_row = view.rowcol(region.begin())[0]
    last_row, last_column = view.rowcol(region.end())
    if last_column == 0 and last_row > first_row:
        last_row -= 1  # selecting whole lines leaves the caret on the next one
    return {"filePath": view.file_name(), "lineStart": first_row, "lineEnd": last_row}


# ---------- tools Claude Code can call to ask about its window ----------


def _context_tools(window, latest_selection):
    nothing = {"type": "object", "properties": {}}
    a_file = {
        "type": "object",
        "properties": {"filePath": {"type": "string"}},
        "required": ["filePath"],
    }

    def current_selection(arguments):
        selection = _selection(window.active_view())
        if selection is None:
            return {"success": False, "message": "No active editor found"}
        return dict(selection, success=True)

    def last_selection(arguments):
        selection = latest_selection()
        if selection is None:
            return {"success": False, "message": "No selection available"}
        return dict(selection, success=True)

    def open_editors(arguments):
        active = window.active_view()
        tabs = []
        for view in window.views():
            path = view.file_name()
            if path is None:
                continue
            syntax = view.syntax()
            tabs.append({
                "uri": _file_uri(path),
                "isActive": view == active,
                "label": os.path.basename(path),
                "languageId": syntax.scope.split(".")[-1] if syntax else "plaintext",
                "isDirty": view.is_dirty(),
            })
        return {"tabs": tabs}

    def folder_listing(arguments):
        folders = _workspace_folders(window)
        return {
            "success": True,
            "folders": [
                {"name": os.path.basename(f), "uri": _file_uri(f), "path": f}
                for f in folders
            ],
            "rootPath": folders[0] if folders else "",
        }

    def document_dirty(arguments):
        path = arguments.get("filePath", "")
        view = window.find_open_file(path)
        if view is None:
            return {"success": False, "message": "Document not open: {}".format(path)}
        return {
            "success": True,
            "filePath": path,
            "isDirty": view.is_dirty(),
            "isUntitled": False,
        }

    return {
        "getCurrentSelection": (
            "Get the selection in the active editor", nothing, current_selection),
        "getLatestSelection": (
            "Get the most recent selection in any file", nothing, last_selection),
        "getOpenEditors": ("List the open files", nothing, open_editors),
        "getWorkspaceFolders": (
            "List the folders open in the editor", nothing, folder_listing),
        "checkDocumentDirty": (
            "Check whether an open file has unsaved changes", a_file, document_dirty),
    }


# ---------- Sublime Text entry points ----------


def plugin_loaded():
    global _running
    _running = True
    sublime.set_timeout_async(_sync_loop)


def plugin_unloaded():
    global _running
    _running = False
    for window_id in list(_bridges):
        _forget(window_id)


class ClaudeCodeListener(sublime_plugin.EventListener):
    def on_selection_modified_async(self, view):
        # Views without a file include terminals, which "select" constantly.
        bridge = _bridge_for(view)
        if bridge and view.file_name():
            bridge.schedule_selection()

    def on_activated_async(self, view):
        bridge = _bridge_for(view)
        if bridge:
            bridge.show_status(view)
            if view.file_name():
                bridge.schedule_selection()

    def on_post_save_async(self, view):
        bridge = _bridge_for(view)
        if bridge:
            bridge.schedule_selection()  # an untitled buffer may now be a file

    def on_close(self, view):
        if view.file_name():
            # The closed view may no longer know its window.
            for bridge in list(_bridges.values()):
                bridge.schedule_selection()

    def on_new_window_async(self, window):
        if _running:
            _sync_windows()

    def on_load_project_async(self, window):
        if _running:
            _sync_windows()

    def on_pre_close_window(self, window):
        window_id = window.id()
        sublime.set_timeout_async(lambda: _forget(window_id))

    def on_exit(self):
        plugin_unloaded()


class ClaudeCodeMentionCommand(sublime_plugin.TextCommand):
    """Add an @-mention of the selected lines, or of the file, to Claude's prompt."""

    def run(self, edit):
        bridge = _bridge_for(self.view)
        if bridge is None or not bridge.connected:
            sublime.status_message(
                "Claude Code is not connected to this window (run /ide in Claude Code)")
            return
        mentions = [_mention(self.view, r) for r in self.view.sel() if not r.empty()]
        if not mentions:
            mentions = [{"filePath": self.view.file_name()}]

        def send():
            for mention in mentions:
                bridge.notify("at_mentioned", mention)

        sublime.set_timeout_async(send)

    def is_enabled(self):
        return self.view.file_name() is not None

    def is_visible(self):
        return self.is_enabled()
