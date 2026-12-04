// Reported status only: no probes, model calls or terminal output scraping.
export function activity(row,now=Date.now(),error='',since=null) {
 const raw=row?.status;
 const state=(typeof raw==='string'?raw:raw?.state)||'unknown';
 const report=typeof raw==='object'?raw:row?.report;
 const s=report && (!report.state || report.state===state)?report:{};
 const stamp=since??row?.status_ms;
 const age=Number.isFinite(stamp)&&stamp>0&&stamp<=now?Math.floor((now-stamp)/1000):null;
 const elapsed=age===null?'':age<60?age+'s':age<3600?Math.floor(age/60)+'m':Math.floor(age/3600)+'h '+Math.floor(age%3600/60)+'m';
 const kind=state==='blocked'?({permission:'Permission needed',question:'Question',auth:'Sign-in needed'}[s.kind]||'Input needed'):state;
 const waiting=state==='blocked' && row?.state==='live'?(age===null?'Wait time unavailable':'Waiting '+(age<60?'<1m':elapsed)):null;
 const health=error?'Status unavailable':!row?'No conversation':row.state!=='live'?'Conversation ended':state==='unknown'?'Status not reported':['error','failed'].includes(state)?'Agent reported an error':'Status available';
 return {kind,waiting,health,bad:!!error||['error','failed'].includes(state),timing:elapsed?'Last status '+elapsed+' ago':'Status time unavailable',message:[s.msg,s.title].find(v=>typeof v==='string'&&v.trim())||'',detail:error||'Reported state only; quiet output does not mean stuck. Timing is the last status report, not total task duration.'};
}

export function streamStatus(lead, rows, saved = {}, error = '') {
  const report = activity(lead);
  const waiting = [lead, ...rows].find(row => row?.state === 'live' &&
    (typeof row.status === 'string' ? row.status : row.status?.state) === 'blocked');
  const state = typeof lead?.status === 'string' ? lead.status : lead?.status?.state;
  const unavailable = error || saved.error;
  const live = lead?.state === 'live';
  const agent = !live ? report.health : ({
    working: 'Working', done: 'Turn finished', blocked: 'Waiting for input', idle: 'Idle'
  })[state] || report.health;
  const request = waiting ? activity(waiting) : null;
  const action = request ? request.kind + ' · ' + (request.message || 'Open Questions') : saved.action;
  return {
    label: request?.kind || (unavailable ? 'Status unavailable' : saved.action ? 'Action needed' : saved.current || agent),
    current: saved.current || agent,
    last: saved.last || (live && state === 'done' ? 'Agent finished its turn' : 'No confirmed step reported'),
    action: [action, request && saved.action, unavailable].filter(Boolean).join('\n') ||
      (live && state && state !== 'unknown' ? 'No input requested' : 'Input status unknown'),
    timing: report.timing,
    attention: !!action, bad: !!unavailable || report.bad
  };
}
