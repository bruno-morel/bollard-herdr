#!/usr/bin/env python3
"""Resolve native Compose config without changing it; isolate runtime resources."""
import json, os, pathlib, re, subprocess, sys, tempfile
from repo_compose import compose_file, environment
from repo_state import write_json


def inputs(primary, tree):
    """Compose applies later env files last, including explicit empty values."""
    files = []
    for path in dict.fromkeys([primary / '.env', tree / '.env']):
        if path.is_file():
            files.append(path)
        elif os.path.lexists(path):
            sys.exit(f'work: expected a readable environment file at {path}')
    if not files:
        for path in (tree / '.env.example', primary / '.env.example'):
            if path.is_file():
                return [path]
    return files


def resolve(primary, tree, state, base, project, api_url):
    # Never source dotenv as shell code or expose the primary file in the
    # checkout. Keep Compose's quoting, interpolation and override semantics.
    env = environment({})
    env['VITE_API_BASE_URL'] = api_url
    args = ['docker', 'compose', '--project-directory', str(tree), '-p', project, '-f', str(base)]
    override = next((tree/n for n in ('compose.override.yaml','compose.override.yml','docker-compose.override.yml','docker-compose.override.yaml') if (tree/n).is_file()), None)
    if override:
        args += ['-f', str(override)]
    files = inputs(primary, tree)
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        for index, path in enumerate(files):
            # A repository's Compose controls must not select other files,
            # profiles or projects for a managed stream.
            data = path.read_text(encoding='utf-8-sig')
            filtered = re.sub(r'(?m)^[ \t]*(?:export[ \t]+)?COMPOSE_[^\n]*', '', data)
            if filtered != data:
                path = pathlib.Path(tmp) / f'{index}.env'
                path.write_text(filtered)
            args += ['--env-file', str(path)]
        if not files:
            args += ['--env-file', os.devnull]
        result = subprocess.run(args + ['config', '--format', 'json'], cwd=tree,
                                env=env, text=True, capture_output=True)
        if result.returncode:
            # Compose diagnostics can include literal lines from a private .env.
            sys.exit('work: Docker Compose could not resolve the project. Check the Compose files and the primary and worktree .env files.')
        return json.loads(result.stdout)

source, checkout, state, repo_id, slug, slot = sys.argv[1:7]
source, checkout, state = map(pathlib.Path, (source, checkout, state))
base = compose_file(checkout)
if base is None:
    if sys.argv[7:] == ['--if-configured'] and not any(
        os.path.lexists(state / name) for name in ('compose.work.json', 'compose.refresh')
    ):
        print('Opening Work without Docker. No Compose file is configured.')
        sys.exit(0)
    sys.exit('work: repository has no Compose file')
os.umask(0o077)
slot = int(slot)
project = f'work-{repo_id}-{slug}'
api_url = f'http://localhost:{5173 + slot * 100}/api'
config = resolve(source, checkout, state, base, project, api_url)
config['name'] = project
for name, service in config.get('services',{}).items():
    if service.get('network_mode') == 'host':
        sys.exit('work: host networking cannot be isolated')
    if 'container_name' in service: service['container_name'] = f'{project}-{name}'
    for port in service.get('ports',[]):
        published = str(port.get('published',''))
        if published and published != '0':
            if not published.isdigit() or not 1 <= int(published)+slot*100 <= 65535:
                sys.exit('work: cannot offset published port: '+published)
            port['published'] = str(int(published)+slot*100)
    if name == 'tenhumans':
        service.setdefault('environment',{})['VITE_API_BASE_URL'] = api_url
for kind in ('volumes','networks'):
    for name, value in config.get(kind,{}).items():
        if value.get('external'):
            sys.exit(f'work: external {kind} resource {name} cannot be isolated automatically')
        value['name'] = f'{project}-{name}'
# Only publish after resolution and isolation checks succeed. The saved model
# already contains the values used by services, with literal dollars escaped
# for Compose. Do not escape them again or cache unrelated secrets.
with tempfile.TemporaryDirectory(dir=state) as tmp:
    pending = pathlib.Path(tmp) / 'compose.env'
    pending.write_text(f'VITE_API_BASE_URL={api_url}\n')
    write_json(state / 'compose.work.json', config, indent=2)
    pending.replace(state / 'compose.env')
