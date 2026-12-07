"""Pass a viewer's palette to Herdr before an agent can query terminal colors."""
import json
import os
import re
import subprocess as sp
import sys

from repo_state import write_json

ENV = 'BOLLARD_TERMINAL_DISPLAY'


def display_from_env():
    raw = os.environ.get(ENV)
    if not raw:
        return None
    value = json.loads(raw)
    if not valid_display(value):
        raise ValueError('Invalid viewer terminal colors; reopen from the current window.')
    return value


def valid_display(value):
    return (isinstance(value, dict) and set(value) == {'fg', 'bg'} and
            all(isinstance(v, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', v)
                for v in value.values()))


def saved_display(stream_dir):
    try:
        value = json.loads((stream_dir/'terminal-display.json').read_text())
    except (OSError, ValueError):
        return None  # Older streams and damaged preferences can still resume.
    return value if valid_display(value) else None


def remember_display(stream_dir, display):
    if display and saved_display(stream_dir) != display:
        write_json(stream_dir/'terminal-display.json', display)


def apply_to_kept_terminal(display):
    # Recovery reuses a PTY. Herdr answers the agent's OSC queries from these
    # terminal defaults even when no viewer has attached since boot.
    if display and sys.stdout.isatty():
        sys.stdout.write(f"\033]10;{display['fg']}\007\033]11;{display['bg']}\007")
        sys.stdout.flush()


def launch(argv, *, display=None, **kwargs):
    """Use the current viewer or the stream's remembered initial colors."""
    display = display_from_env() or display
    if not display:
        return sp.run(argv, **kwargs)
    args = [str(x) for x in argv]
    if args[:2] != ['hc', 'run']:
        raise ValueError('Expected a Herdr terminal launch')
    params = {'display': display, 'env': {ENV: json.dumps(display)}, 'wait': False}
    flags = {'--bg': ('wait', False), '--keep': ('keep', True),
             '--no-parent': ('no_parent', True), '--no-notify': ('no_notify', True),
             '--outlive-parent': ('outlive_parent', True), '--rm': ('rm', True)}
    values = {'--cwd': 'cwd', '--name': 'name', '--parent': 'parent', '--on': 'on'}
    i = 2
    while i < len(args) and args[i] != '--':
        option = args[i]
        if option in flags:
            key, value = flags[option]; params[key] = value; i += 1
        elif option in values or option == '--label':
            value = args[i + 1]; i += 2
            if option == '--label':
                key, value = value.split('=', 1)
                params.setdefault('labels', {})[key] = value
            else:
                params[values[option]] = value
        else:
            raise ValueError('Unsupported display-aware launch option: ' + option)
    if i == len(args):
        raise ValueError('Missing Herdr launch command separator')
    params['argv'] = args[i + 1:]
    # hc connect speaks newline-delimited JSON-RPC, including over SSH.
    request = {'jsonrpc': '2.0', 'id': 1, 'method': 'terminal.run', 'params': params}
    result = sp.run(['hc', 'connect'], input=json.dumps(request)+'\n',
                    capture_output=True, text=True, timeout=kwargs.get('timeout', 20),
                    cwd=kwargs.get('cwd'))
    if result.returncode:
        raise RuntimeError('Herdr launch was not confirmed; inspect hc ls --all before retrying. ' + result.stderr.strip())
    response = next((json.loads(line) for line in result.stdout.splitlines()
                     if line.strip() and json.loads(line).get('id') == 1), None)
    if not response or 'error' in response or 'result' not in response:
        raise RuntimeError('Herdr launch was not confirmed; inspect hc ls --all before retrying. ' + str(response))
    return sp.CompletedProcess(args, 0)
