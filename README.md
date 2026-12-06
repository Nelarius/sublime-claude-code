# Claude Code for Sublime Text

A minimal [Claude Code](https://claude.com/product/claude-code) IDE integration for
Sublime Text 4. It adds no panels, layouts, tab colors or diff views.

- **Selection streaming:** Claude Code sees which file you're in and what you have selected.
- **@-mention:** add the selected lines (or the whole file) to Claude Code's prompt.
- **Editor context:** Claude Code can query the selection, open files, workspace
  folders and unsaved state.

## Install

Link this repository into Sublime's `Packages` directory. On macOS, run this from
the repository root:

```sh
ln -s "$PWD" "$HOME/Library/Application Support/Sublime Text/Packages/ClaudeCode"
```

On Linux the directory is `~/.config/sublime-text/Packages`; on Windows it is
`%APPDATA%\Sublime Text\Packages`. **Preferences › Browse Packages…** opens it.

Restart Sublime Text, also after updating the plugin. There are no dependencies.

## Connect

1. Open your project **folder** in Sublime Text.
2. Run `claude` inside that folder and enter `/ide`, then pick **Sublime Text**.
   (Enable "Auto-connect to IDE" in `/config` to skip this step.)
3. While connected, enter `/config` and set **Diff tool** to **terminal**.

> **Don't skip step 3.** With the default (`auto`), Claude Code expects the editor to
> show proposed edits and leaves the diff out of its permission prompt. This plugin
> shows no diffs, so you would be approving edits without seeing them.

The Sublime status bar reads `Claude Code connected`, and Claude Code's prompt shows
`⧉ In <file>` or `⧉ N lines selected`.

## @-mention

Run **Claude Code: Mention Selection** from the command palette, or
**Mention in Claude Code** from the right-click menu. With nothing selected, the
whole file is mentioned.

No key is bound by default. To add one, put this in
**Preferences › Key Bindings** (use `ctrl+alt+k` on Linux or Windows):

```json
{ "keys": ["super+alt+k"], "command": "claude_code_mention" }
```

## Good to know

- Each Sublime window with folders open is a separate IDE to Claude Code, and a
  session connects to the window whose folders contain its working directory. That
  window's selection is shared automatically with the session and is included with
  your next prompt. A session sees nothing from other windows.
- An @-mention goes to every session connected to the window it was made in.
- Claude Code reads mentioned files from disk, so save before mentioning.
- Switching to a tab that isn't a file (a terminal, an untitled buffer) keeps the
  last file's selection shared.
- If `/ide` doesn't list Sublime Text, check that `claude` is running inside a folder
  that is open in Sublime, and look for `[Claude Code] listening on port … for <folder>`
  in the console (**View › Show Console**).
- After Sublime or the plugin restarts, run `/ide` again in sessions that were
  already open.

Each window's server listens only on `127.0.0.1` and requires the random token stored
in its `~/.claude/ide/<port>.lock`.
