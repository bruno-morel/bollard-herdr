"""Resolve only the session belonging to the live provider in this checkout."""
import os
from pathlib import Path
import re

import repo_reboot


def live_history(folder, address):
    if not re.fullmatch('t[0-9a-z]+', address):
        raise ValueError('Invalid terminal')
    row = repo_reboot.terminal(address)
    identity = repo_reboot.identity(row)
    if not identity or not os.path.samefile(identity['root'], folder):
        raise ValueError('The terminal no longer owns this worktree.')
    processes = {int(p): (int(parent), Path(cmd).name) for p, parent, cmd in
                 (line.split(None, 2) for line in repo_reboot.output('ps', '-axo', 'pid=,ppid=,comm=').splitlines())}
    session = repo_reboot.conversation(row, identity, processes)
    if not session or not session.get('history'):
        raise ValueError('No open chat history for this conversation.')
    return session['chat'], Path(session['history'])
