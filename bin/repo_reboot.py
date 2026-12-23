#!/usr/bin/env python3
"""Remember live Bollard chats on macOS and resume in Herdr's kept login shells."""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess as sp
import sys
import time
from typing import NamedTuple

from repo_state import write_json
import repo_terminal_display as colors
import repo_validation_recovery as validation_recovery

BIN = Path(__file__).resolve().parent
STATE = Path(os.environ.get('XDG_STATE_HOME', Path.home()/'.local/state'))/'repo-tools'
SNAPSHOT = STATE/'reboot.json'
LABEL = 'org.bollard-herdr.reboot'
UUID = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
HOOK = '\n# Bollard reboot recovery (kept Herdr login shells only)\nif [[ -o interactive && -n ${HC_TERMINAL_ID:-} && -x "$HOME/.local/bin/repo_reboot.py" ]]; then\n  "$HOME/.local/bin/repo_reboot.py" resume "$$"\nfi\n'
ERRORS = (OSError, ValueError, sp.SubprocessError, RuntimeError)


def output(*args, timeout=8):
    return sp.check_output(args, text=True, stderr=sp.PIPE, timeout=timeout).strip()


def boot_id():
    return output('sysctl', '-n', 'kern.bootsessionuuid')


def terminal(address):
    return json.loads(output('hc', 'get', address, '--json'))


def identity(row):
    labels = row.get('labels') or {}
    role, stream, repo, provider, root = [labels.get('repo-tools.'+key, '') for key in
                                          ('role', 'stream', 'repo', 'agent', 'checkout')]
    if (not row.get('keep') or row.get('state') != 'live' or row.get('parent')
            or not re.fullmatch(r't[0-9a-z]+', row['address'])
            or role not in ('studio', 'work') or provider not in ('codex', 'claude', 'cursor')
            or not re.fullmatch('[0-9a-f]{16}', repo) or not re.fullmatch('[a-z0-9]+(?:-[a-z0-9]+)*', stream)
            or not row.get('created_ms') or not os.path.isabs(root)
            or not Path(root).is_dir() or not os.path.samefile(root, row['cwd'])):
        return None
    info = os.stat(root)
    return dict(created=row['created_ms'], root=root, directory=[info.st_dev, info.st_ino], repo=repo, stream=stream, role=role,
                profile=labels.get('repo-tools.profile', role), provider=provider)


def matching_file(path, root, provider):
    if provider == 'codex':
        sessions = Path(os.environ.get('CODEX_HOME', Path.home()/'.codex'))/'sessions'
        if sessions.resolve() not in path.parents or not path.name.startswith('rollout-'):
            return None
        with path.open('rb') as handle:
            meta = json.loads(handle.readline(1_000_000)).get('payload', {})
        chat = meta.get('id', '')
        if re.fullmatch(UUID, chat) and meta.get('cwd') and os.path.samefile(meta['cwd'], root):
            return chat
    elif provider == 'claude':
        projects = Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home()/'.claude'))/'projects'
        if path.parent.parent == projects.resolve() and re.fullmatch(UUID, path.stem):
            return path.stem
    return None


def provider_pid(row, provider, processes):
    names = {'codex': {'codex'}, 'claude': {'claude'}, 'cursor': {'agent', 'cursor-agent'}}[provider]
    level = {row['pid']}
    while level:
        matches = [pid for pid in level if pid in processes and processes[pid][1] in names]
        if matches:
            return matches[0] if len(matches) == 1 else None
        level = {pid for pid, (parent, _) in processes.items() if parent in level}
    return None


def conversation(row, identity, processes):
    provider = identity['provider']
    pid = provider_pid(row, provider, processes)
    if not pid:
        return None
    if provider != 'cursor':
        paths = output('lsof', '-a', '-p', str(pid), '-Fn').splitlines()
        matches = {}
        for line in paths:
            if line.startswith('n/') and line.endswith('.jsonl'):
                path = Path(line[1:]).resolve()
                chat = matching_file(path, identity['root'], provider)
                if chat:
                    matches[chat] = str(path)
        if matches:
            if len(matches) == 1:
                chat, path = next(iter(matches.items()))
                return dict(chat=chat, history=path)
            return None
    # Only the actual provider process can identify an explicit native resume.
    fg = row.get('foreground') or {}
    argv = fg.get('argv') or []
    if provider != 'codex' and pid == fg.get('pid') and '--resume' in argv:
        ids = argv[argv.index('--resume')+1:][:1]
        if ids and re.fullmatch(UUID, ids[0]):
            return dict(chat=ids[0])
    return None


class Container(NamedTuple):
    status: str
    folder: Path
    project: str
    service: str
    dependencies: str
    health: str


def docker_rows():
    labels = ('project.working_dir', 'oneoff', 'project', 'service', 'depends_on')
    fmt = '\t'.join(['{{.ID}}', '{{.State}}', *['{{.Label "com.docker.compose.'+k+'"}}' for k in labels], '{{.Status}}'])
    result = {}
    for line in output('docker', 'ps', '-a', '--no-trunc', '--format', fmt).splitlines():
        fields = line.split('\t')
        if len(fields) == 8 and re.fullmatch('[a-f0-9]{64}', fields[0]) and fields[2] and fields[3].lower() != 'true':
            result[fields[0]] = Container(fields[1], Path(fields[2]), *fields[4:])
    return result


def belongs(folder, entry):
    return any(path.is_dir() and folder.is_dir() and os.path.samefile(folder, path)
               for path in (Path(entry['root']), STATE/'work'/entry['repo']/entry['stream']))


@contextmanager
def state():
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE/'reboot.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        data = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else {}
        original = json.dumps(data, sort_keys=True)
        boot = boot_id()
        if data.get('boot') != boot:
            data.update(previous_boot=data.get('boot'), boot=boot, pending=data.get('live', {}), live={}, docker={}, since=time.time())
        yield data
        if json.dumps(data, sort_keys=True) != original:
            write_json(SNAPSHOT, data)


def forget_closed_chat(address):
    """A normal agent exit can happen between samples."""
    if SNAPSHOT.is_file() and address:
        with state() as data:
            data['live'].pop(address, None)
            data['docker'].pop(address, None)


def forget_closed_stream(directory_id, repo, stream):
    """A completed shutdown must not be replayed by a pending reboot restore."""
    if not SNAPSHOT.is_file():
        return
    with state() as data:
        for name in ("pending", "live", "docker"):
            entries = data.get(name, {})
            for address, saved in list(entries.items()):
                if (saved.get("repo") == repo and saved.get("stream") == stream
                        and saved.get("directory") == list(directory_id)):
                    del entries[address]


def inventory():
    rows = json.loads(output('hc', 'ls', '--json'))['terminals']
    return [t for t in rows if re.fullmatch(r't[0-9a-z]+', t['address'])]


def tick():
    with state() as data:
        rows = inventory()
        raw = output('ps', '-axo', 'pid=,ppid=,comm=')
        processes = {int(pid): (int(parent), Path(cmd).name) for pid, parent, cmd in
                     (line.split(None, 2) for line in raw.splitlines())}
        try:
            containers = docker_rows()
        except ERRORS:
            containers = None
        live = {}
        for summary in rows:
            address = summary['address']
            if summary.get('agent') not in ('codex', 'claude', 'cursor', 'cursor-agent', 'agent'):
                continue
            try:
                row = terminal(address)
                entry = identity(row)
                chat = conversation(row, entry, processes) if entry else None
            except ERRORS:
                continue  # A chat can close or switch while being sampled.
            if not chat:
                continue
            entry.update(chat)
            old = data['live'].get(address, {})
            entry['containers'] = ([cid for cid, row in containers.items()
                                    if row.status == 'running' and belongs(row.folder, entry)] if containers is not None
                                   else old.get('containers', []) if old.get('chat') == entry['chat'] else [])
            live[address] = entry
        data['live'] = live
        if time.time()-data['since'] > 900:
            data['pending'].clear()
            data['docker'].clear()
        if containers is not None:
            restore_containers(data, live, containers)
        validation_recovery.dispatch(STATE, data, containers is not None)


def ready(container, containers, captured):
    for dependency in container.dependencies.split(','):
        service, _, condition = dependency.partition(':')
        for cid in captured:
            other = containers.get(cid)
            if other and other.project == container.project and other.service == service:
                if other.status != 'running' or (condition.startswith('service_healthy:') and '(healthy)' not in other.health):
                    return False
    return True


def start_if_still_stopped(cid, boot_time):
    status, started = output('docker', 'inspect', '--format', '{{.State.Status}} {{.State.StartedAt}}', cid).split()
    # Someone may already have started and stopped this container after boot.
    if status == 'exited' and datetime.fromisoformat(started[:19]+'+00:00').timestamp() < boot_time:
        output('docker', 'start', cid, timeout=20)


def restore_containers(data, live, containers):
    for address, saved in list(data['docker'].items()):
        entry = live.get(address)
        if not entry:
            continue  # Agent or Docker may still be starting.
        if (entry['chat'], entry['created']) != (saved['chat'], saved['created']):
            del data['docker'][address]
            continue
        remaining = saved.setdefault('remaining', list(saved['containers']))
        for cid in list(remaining):
            row = containers.get(cid)
            if row and row.status == 'exited' and belongs(row.folder, entry):
                if not ready(row, containers, saved['containers']):
                    continue
                try:
                    start_if_still_stopped(cid, data['boot_time'])
                except ERRORS:
                    continue
            remaining.remove(cid)
        if not remaining:
            del data['docker'][address]


def claim(address, shell_pid):
    with state() as data:
        saved = data['pending'].get(address)
        if not saved or time.time()-data['since'] > 900:
            return None
        row = terminal(address)
        if row.get('pid') != shell_pid:
            return None  # A nested or unrelated login shell.
        del data['pending'][address]
        entry = identity(row)
        if not entry or any(saved.get(k) != v for k, v in entry.items()):
            return None
        root = entry['root']
        if not os.path.samefile(os.getcwd(), root) or output('git', '-C', root, 'branch', '--show-current') != 'codex/'+entry['stream']:
            return None
        if saved.get('history'):
            path = Path(saved['history'])
            if not path.is_file() or matching_file(path, root, entry['provider']) != saved['chat']:
                return None
        if not re.fullmatch(UUID, saved['chat']):
            return None
        for other in inventory():
            if other['address'] != address and Path(other.get('cwd') or '/').is_dir() and os.path.samefile(other['cwd'], root):
                other_id = identity(terminal(other['address']))
                if other_id and other_id['role'] == entry['role']:
                    return None
        pref = STATE/'agents'/entry['repo']/entry['stream']/entry['role']
        if pref.with_suffix('.take').exists():
            return None
        if saved['containers']:
            data['boot_time'] = int(re.search(r'sec\s*=\s*(\d+)', output('sysctl', '-n', 'kern.boottime'))[1])
            data['docker'][address] = saved.copy()
        return saved


def restore_shell(pid):
    address = os.environ.get('HC_TERMINAL_ID', '')
    if not re.fullmatch(r't[0-9a-z]+', address) or not SNAPSHOT.is_file():
        return
    for attempt in range(6):
        try:
            entry = claim(address, pid)
            break
        except (sp.SubprocessError, OSError):
            if attempt == 5:
                raise
            time.sleep(1)
    if entry:
        args = ([str(BIN/'work'), '_herdr-pane'] if entry['role'] == 'work' else
                [sys.executable, str(BIN/'repo_herdr.py'), '_pane', 'studio'])
        args += [entry['stream'], '--agent', entry['provider'], '--mode', 'resume', '--resume-id', entry['chat']]
        display = colors.saved_display(STATE/'agents'/entry['repo']/entry['stream'])
        if display:
            colors.apply_to_kept_terminal(display)
            os.environ[colors.ENV] = json.dumps(display)
        os.environ['BOLLARD_REBOOT_RESUME'] = '1'
        os.execvp(args[0], args)


def configure(enable):
    if sys.platform != 'darwin':
        raise ValueError('JumpBox reboot recovery requires macOS')
    home = Path.home()
    plist = home/'Library/LaunchAgents'/(LABEL+'.plist')
    script = BIN/'repo_reboot.py'
    if BIN != home/'.local/bin':
        raise ValueError('Run the installed copy in ~/.local/bin')
    path = os.pathsep.join(map(str, (BIN, home/'.docker/bin', '/opt/homebrew/bin', '/usr/local/bin',
                                     '/usr/bin', '/bin', '/usr/sbin', '/sbin')))
    config = dict(Label=LABEL, ProgramArguments=[str(script), 'tick'],
                  RunAtLoad=True, StartInterval=15, EnvironmentVariables={'PATH':path})
    if plist.exists() and plistlib.loads(plist.read_bytes()) != config:
        raise ValueError('Existing launch agent has different arguments')
    login = Path(os.environ.get('ZDOTDIR') or home)/'.zlogin'
    domain = 'gui/'+str(os.getuid())
    loaded = sp.run(['launchctl', 'print', domain+'/'+LABEL], capture_output=True).returncode == 0
    if not enable:
        if loaded:
            output('launchctl', 'bootout', domain+'/'+LABEL)
        if login.is_file() and HOOK in login.read_text():
            login.write_text(login.read_text().replace(HOOK, ''))
        plist.unlink(missing_ok=True)
        if SNAPSHOT.exists():
            with state() as data:
                data.update(live={}, docker={}, pending={})
        return
    tick()
    if not login.exists() or HOOK not in login.read_text():
        with login.open('a') as handle:
            handle.write(HOOK)
    plist.parent.mkdir(parents=True, exist_ok=True)
    if not plist.exists():
        plist.write_bytes(plistlib.dumps(config))
    if not loaded:
        output('launchctl', 'bootstrap', domain, str(plist))


def main():
    action = sys.argv[1:]
    if action == ['tick']:
        tick()
    elif action in (['enable'], ['disable']):
        configure(action == ['enable'])
    elif action == ['status']:
        data = json.loads(SNAPSHOT.read_text())
        for address, entry in data['live'].items():
            print(f"{entry['stream']} ({entry['role']}, {address}): {len(entry['containers'])} running containers")
        print(f"{len(data['pending'])} waiting for a shell; {len(data['docker'])} waiting for Docker recovery")
    elif len(action) == 2 and action[0] == 'resume':
        restore_shell(int(action[1]))
    else:
        raise ValueError('use enable, disable, status or tick')


if __name__ == '__main__':
    try:
        main()
    except ERRORS as exc:
        sys.exit(f'Bollard reboot recovery: {exc}')
