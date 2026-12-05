"""The ``~/.claude/ide/<port>.lock`` file through which Claude Code finds us."""

import json
import os


def path(port):
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(
        os.path.expanduser("~"), ".claude"
    )
    return os.path.join(config, "ide", "{}.lock".format(port))


def write(port, token, folders):
    target = path(port)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    temporary = target + ".tmp"
    # The file holds the auth token, so keep it private to the user.
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with open(descriptor, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "pid": os.getpid(),
                "workspaceFolders": folders,
                "ideName": "Sublime Text",
                "transport": "ws",
                "authToken": token,
            },
            handle,
        )
    os.replace(temporary, target)


def remove(port):
    try:
        os.remove(path(port))
    except FileNotFoundError:
        pass
