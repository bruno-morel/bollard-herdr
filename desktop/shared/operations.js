import {
  exec,
  shared,
  setShared,
  notify
} from 'herdr';

// Display the controller's operation contract; do not infer retry safety in UI code.
export function operation(job) {
  return job?.operation || {};
}

export function stepText(step) {
  const mark = {
    done: '✓',
    failed: '⚠',
    active: '◷',
    pending: '○'
  } [step.status] || '○';
  return mark + ' ' + step.label;
}

export function progressText(job) {
  const state = operation(job);
  const mark = state.failed || job?.error ? '⚠' : state.success ? '✓' : '◷';
  const label = state.label || job?.stage || job?.state || 'Opening';
  const seconds = Math.max(0, job?.elapsed_seconds || 0);
  return mark + ' ' + label + ' · ' + Math.floor(seconds / 60) + 'm';
}

// These are the only desktop calls needed to observe or request checkpoints.
// The backend owns validation, retries and operation state.
export async function requestCheckpoint(target, retry = false) {
  const args = [target.stream, '--target', target.terminal.split('/').pop()];
  args.push(...(retry ? ['--retry', target.token] : ['--confirm']));
  return command('repo-new-conversation.py', args, target);
}

export function cleanupArguments(stream, {plan, keep, keptVolumes, target}) {
  const args = [stream, '--close-stream', '--confirm'];
  if (keep.scratch) args.push('--keep-scratch');
  if (keep.docker) args.push('--keep-docker');
  const volumes = keep.docker ? [] : plan.volumes.filter(name => !keptVolumes.includes(name));
  if (volumes.length) args.push('--volume-head', plan.head);
  for (const name of volumes) args.push('--volume', name);
  for (const helper of plan.helpers || []) args.push('--helper', helper.ticket);
  if (plan.base) {
    args.push('--cleanup-head', plan.head);
    if (plan.linked && !keep.checkout && !keep.scratch && !keep.docker) {
      args.push('--remove-checkout');
      if (!keep.branch) args.push('--remove-branch');
    }
    if (plan.remote_branch && !keep.remote) args.push('--remove-remote');
    if (plan.stale_tracking && !keep.remote) args.push('--prune-tracking');
  }
  const lead = target?.split('/').pop();
  if (lead && lead !== plan.shell_target) args.push('--target', lead);
  return args;
}

async function command(binary, args, context) {
  const result = await exec(binary, args, {
    cwd: context.cwd,
    on: context.on
  });
  if (result.code) throw Error(result.stderr || result.stdout || binary + ' failed');
  return JSON.parse(result.stdout);
}

export async function refreshStatuses(lanes) {
  for (const [lane, context] of Object.entries(lanes)) {
    if (!context) continue;
    const key = JSON.stringify([context.on, context.cwd]);
    const close = (shared('repo.portrait.shutdown') || {})[lane];
    const closing = close?.primary && close.context?.cwd === context.cwd && close.context?.on === context.on && close.context?.stream === context.stream;
    const results = await Promise.allSettled([
      command('work', ['flow', 'status', context.stream], context),
      command('repo-new-conversation.py', [context.stream, '--status', '--activity'], context).catch(error => {
        if (!closing) throw error;
        return command('repo-new-conversation.py', [context.stream, '--shutdown-status', close.token], {...context, cwd:close.primary});
      }),
    ]);
    const errors = [];
    for (let i = 0; i < results.length; i++) {
      const result = results[i];
      if (result.status !== 'fulfilled') {
        if (!(i === 0 && closing && results[1].value?.state === 'closed')) errors.push(String(result.reason));
        continue;
      }
      const job = result.value;
      const storage = i === 0 ? 'repo.flow-status' : 'repo.checkpoint-status';
      setShared(storage, {
        ...(shared(storage) || {}),
        [key]: job
      });
      const state = operation(job);
      if (!state.notification) continue;
      const seen = shared('repo.operation-notifications') || {};
      const eventKey = key + ':' + state.kind;
      if (seen[eventKey] === state.event_id) continue;
      setShared('repo.operation-notifications', {
        ...seen,
        [eventKey]: state.event_id
      });
      if (i === 1 && job.state === 'started' && job.handoff && job.destination_terminal) {
        const pins = shared('repo.portrait.lanes') || {};
        const terminal = context.on && !job.destination_terminal.startsWith(context.on + '/') ? context.on + '/' + job.destination_terminal : job.destination_terminal;
        for (const [lane, pin] of Object.entries(pins)) {
          if (pin.on === context.on && pin.cwd === context.cwd && pin.terminal?.split('/').pop() === job.target.split('/').pop())
            pins[lane] = {...pin, role:job.handoff.base, terminal};
        }
        setShared('repo.portrait.lanes', pins);
      }
      const action = i === 1 && state.can_retry ? {
        name: 'repo-portrait.retry-checkpoint:' + encodeURIComponent(JSON.stringify({
          ...context,
          terminal: job.target,
          token: job.token,
        })),
      } : undefined;
      notify({
        title: context.stream + ' · ' + state.label,
        body: job.message,
        level: state.notification,
        action
      });
    }
    const stored = {
      ...(shared('repo.operation-errors') || {})
    };
    if (errors.length) stored[key] = errors.join('\n');
    else delete stored[key];
    setShared('repo.operation-errors', stored);
  }
}
