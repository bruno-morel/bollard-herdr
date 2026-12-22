import {div} from 'gpui-kit';
import {h_flex, v_flex, Progress, ProgressTrack, ProgressIndicator} from 'gpui-base';

// The last entry is the success receipt. Only the controller can advance a
// stage, regardless of how long a build runs or how often the view redraws.
export function checkpointProgress(job, context, unavailable = false) {
  const op = job?.operation;
  if (unavailable || op?.kind !== 'checkpoint' || !op.active || op.failed || op.stalled || op.success) return null;
  if (context && (job.stream !== context.stream ||
      (job.target && context.terminal && job.target !== context.terminal.split('/').pop()) ||
      (job.handoff?.source_base && context.role && job.handoff.source_base !== context.role))) return null;
  const steps = (op.steps || []).filter(s => s.stage !== 'started' && s.stage !== 'closed');
  const index = steps.findIndex(s => s.status === 'active');
  if (index < 0) return null;

  const step = steps[index];
  const handoff = step.stage === 'restarting' && job.handoff;
  let label = step.label;
  let message = job.message;
  let short = {saving:'Saving', committing:'Committing', pushing:'Pushing', verifying:'Verifying',
    restarting:'Restarting', closing:'Cleaning up'}[step.stage] || label;
  if (handoff) {
    if (!job.handoff_dispatched) {
      label = 'Finishing ' + ({studio:'Studio', work:'Work'}[handoff.source_base] || 'conversation');
      short = 'Finishing';
      message = 'Checkpoint verified. Waiting for the current conversation to finish.';
    } else {
      short = handoff.source_base === 'studio' && handoff.base === 'work' ? 'Docker setup' : label;
    }
  }
  const seconds = Math.max(0, Math.floor(job.elapsed_seconds || 0));
  const clock = Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
  const position = 'Step ' + (index + 1) + ' of ' + steps.length;
  return {steps, label, short, clock, position, message, description:position + ' · ' + label + ' · ' + clock + ' elapsed'};
}

export function checkpointBar(progress, t, {header = false, compact = false, attention = ''} = {}) {
  const {steps, label, short, clock, position, description} = progress;
  const color = attention ? t.blocked : t.accent;
  const height = header ? 3 : 5;
  const track = h_flex().w_full().gap(header ? 2 : 3).children(steps.map(step => {
    const active = step.status === 'active';
    const segment = active ? ProgressIndicator.new() : div();
    return segment.flex_1().min_w(0).h(height).rounded(2)
      .bg(active ? color : step.status === 'done' ? t.accent : t.border)
      .when(active && !attention, e => e.loop('opacity', {from:0.32, to:1, period:1500}));
  }));
  return v_flex().w_full().min_w(0).gap(header ? 3 : 5)
    .child(h_flex().items_center().w_full().gap(4)
      .child(div().flex_1().min_w(0).truncate().font_semibold().text_size(header ? 11 : 12).text_color(color)
        .child(attention || (header ? (compact ? short : label) : position + ' · ' + label)))
      .child(div().flex_none().text_size(header ? 10 : 11).text_color(t.muted).child(clock + (header ? '' : ' elapsed'))))
    .child(Progress.new('checkpoint-stage').indeterminate(true)
      .accessibility_label(attention ? attention + ' · ' + description : description).w_full()
      .child(ProgressTrack.new().w_full().child(track)));
}
