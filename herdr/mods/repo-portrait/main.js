import {AttachmentStrip, PictureViewer} from './attachments.js';
import {mobileRequests,publishViews,placeMobile} from './mobile-sync.js';
import Move, {receiveMove} from './move.js';
import {streamStatus} from './activity.js';
import {checkpointProgress, checkpointBar} from './checkpoint.js';
import {attentionRows,focusAttention,requestAttention} from './attention.js';
import {
  operation,
  stepText,
  progressText,
  requestCheckpoint,
  cleanupArguments,
  refreshStatuses
} from './operations.js';
import {
  showAccount
} from './account-pane.js';
import Account from './account.js';
import {
  addLane,
  removeLane,
  withoutLaneState,
  laneIds,
  findNode,
  ensureConversation,
  restoreConversation,
  fillInfoColumn,
  bindQuestion
} from './stream-tree.js';
import {
  COMPLETE,
  agentState,
  interactionTone,
  workflowForLane,
  panelFailed
} from './signals.js';
import {
  View,
  div
} from 'gpui-kit';
import {
  v_flex,
  h_flex,
  Input,
  InputState
} from 'gpui-base';
import {
  props,
  shared,
  setShared,
  spaces,
  panes,
  terminals,
  focused,
  layout,
  run,
  theme,
  openOverlay,
  closeOverlay,
  exec,
  notify,
  nextCommand,
  checking,
  appHome
} from 'herdr';
import {
  KEY,
  VIEWS,
  laneConfig,
  leadFor,
  matching,
  machineOf,
  scopedRequest
} from './scope.js';
import {
  followOpens,
  openExisting,
  retryOpen
} from './navigation.js';
import Docker from './docker.js';
import Tests from './tests.js';
import Info, {
  Questions,
  relatives
} from './info.js';
import {
  button as control,
  INFO,
  info
} from './ui.js';

function laneStatus(context, lead) {
  const key = JSON.stringify([context?.on, context?.cwd]);
  const report = (shared('repo.checkpoint-status') || {})[key];
  const health = streamStatus(lead, relatives(context), report?.activity_by_role?.[context?.role] || report?.activity,
    (shared('repo.operation-errors') || {})[key]);
  const progress = checkpointProgress(report, {...context, terminal:lead?.address || context?.terminal}, health.bad);
  return {...health, progress};
}

function find(n, id) {
  if (n?.id === id) return n;
  for (const c of n?.children || []) {
    const x = find(c, id);
    if (x) return x;
  }
  return null;
}

function picker(lane, extra = {}) {
  const context = laneConfig(lane) || Object.values(shared(KEY) || {}).find(Boolean);
  return openOverlay({
    mod: 'repo-stream-picker',
    kind: 'dialog',
    width: 720,
    props: {
      lane,
      context,
      ...extra
    }
  });
}

function dialog(lane, action, role) {
  const c = laneConfig(lane);
  if (!c) return;
  if (action === 'open') return picker(lane, {
    role: role || c.role
  });
  openOverlay({
    mod: 'repo-workflow',
    kind: 'dialog',
    width: 610,
    height: 590,
    props: {
      dialog: true,
      action,
      role: role || c.role,
      context: c,
      lane
    }
  });
}

function view(lane, name) {
  if (['read', 'files', 'changes'].includes(name)) setShared('repo.portrait.browser', {
    ...(shared('repo.portrait.browser') || {}),
    [lane]: name
  });
  setShared(VIEWS, {
    ...(shared(VIEWS) || {}),
    [lane]: name
  });
  if (!find(layout(), lane + '-views')) return;
  run(name ? 'layout.show' : 'layout.hide', {
    id: lane + '-views'
  });
  if (name) run('layout.select', {
    stack: lane + '-views',
    child: lane + '-' + name
  });
}
async function focusConversation(lane) {
  view(lane, null);
  const c = laneConfig(lane);
  if (!c) return;
  const lead = leadFor(terminals(), c);
  if (lead) {
    const done = {
      ...(shared(COMPLETE) || {})
    };
    delete done[lead.address];
    setShared(COMPLETE, done);
    run('pane.focus', {
      terminal: lead.address
    });
  } else try {
    await openExisting(c.cwd, c.stream, c.role, c.on, lane);
  }
  catch (e) {
    notify({
      title: 'Cannot open conversation',
      body: String(e),
      level: 'warning'
    });
  }
}
function sameShutdownView(pin, context) {
  return pin && context && ['on', 'cwd', 'stream', 'role', 'terminal', 'profile'].every(key => pin[key] === context[key])
    && !!pin.exactTerminal === !!context.exactTerminal;
}

function lastStreamInWindow(tree, id) {
  const ids = laneIds(tree);
  const pins = shared(KEY) || {};
  const dirty = Object.entries(shared('repo.portrait.unsaved') || {});
  const opening = Object.values(shared('repo.open-requests') || {});
  return ids.includes(id) && ids.every(lane => {
    if (lane === id) return true;
    const body = findNode(tree, lane + '-conversation')?.content;
    return !pins[lane] && body?.mod === 'repo-portrait' && body.props?.kind === 'empty'
      && !dirty.some(([key, value]) => value && key.startsWith(lane + ':'))
      && !opening.some(request => request?.lane === lane);
  });
}

export default class Portrait extends View {
  init(_p, cx) {
    this.attachments = new AttachmentStrip();
    this.started = Date.now();
    this.kind = props()?.kind || 'header';
    this.busy = false;
    if (this.kind === 'actions') this.actionStream = laneConfig();
    this.error = '';
    this.seen = new Set();
    this.polling = false;
    this.placementToken=props()?.token;
    this.agentStates = {};
    this.splitAxis = null;
    this.separateWindow = false;
    const panel = {
      picture: PictureViewer,
      move: Move,
      docker: Docker,
      tests: Tests,
      info: Info,
      questions: Questions,
      'account-header': Account
    } [this.kind];
    if (panel) {
      this.panel = new panel();
      this.panel.init?.(_p, cx);
      return;
    }
    if (this.kind === 'manager') {
      this.resumeLane = shared('repo.portrait.last-conversation');
      this.restoreWindows(cx, true);
      if (shared('repo.portrait.debug')) setShared('repo.portrait.debug', null);
      if (shared('repo.portrait.inspect')) setShared('repo.portrait.inspect', null);
      cx.spawn(async cx => {
        for (;;) {
          const cmd = await nextCommand();
          if (cmd === 'restore-windows') {
            this.restoreWindows(cx);
            continue;
          }
          if(cmd.startsWith('receive-move:')){receiveMove(JSON.parse(decodeURIComponent(cmd.slice(13))));cx.notify();continue;}
          const accountCommand = /^show-account-(claude|cursor)$/.exec(cmd);
          if (accountCommand) {
            const row = terminals().filter(t => t.state === 'live' && t.labels?.['repo-tools.account'] === accountCommand[1]).at(-1);
            if (row) showAccount(row.address, cx);
            else notify({
              title: 'Sign-in',
              body: 'Use Sign in / setup in the Usage panel to start a login.',
              level: 'info'
            });
            continue;
          }
          if (/^window-[a-z0-9-]+$/.test(cmd)) {
            this.openWindow(cmd.slice(7), cx);
            continue;
          }
          if (cmd.startsWith('attention-open:')) {
            const row=JSON.parse(decodeURIComponent(cmd.slice(15)));
            const waiting = attentionRows(terminals()).find(r => r.address === row.address);
            if (waiting) cx.spawn(async cx => { await focusAttention(waiting); cx.notify(); });
            else notify({title:'Input is no longer needed', body:'The agent has moved on.', level:'info'});
            continue;
          }
          if(cmd.startsWith('question-open:')){
            const target=JSON.parse(decodeURIComponent(cmd.slice(14)));
            if(relatives(laneConfig(target.lane)).some(r=>r.address===target.terminal)){
              setShared('repo.portrait.questions',{...(shared('repo.portrait.questions')||{}),[target.lane]:target.terminal});
              view(target.lane,'questions');
              setShared('repo.portrait.focus-pending',{lane:target.lane,terminal:target.terminal,node:target.lane+'-questions'});
            }else notify({title:'Question no longer available',body:'The agent is no longer live in this stream.',level:'info'});
            cx.notify();continue;
          }
          if (cmd.startsWith('attention-focus:')) {
            const target=JSON.parse(decodeURIComponent(cmd.slice(16)));
            if(laneIds(layout()).includes(target.lane) && find(layout(),target.lane+'-conversation')?.content?.terminal===target.terminal){
              view(target.lane,null);
              run('pane.focus',{terminal:target.terminal});
            }else notify({title:'Stream view is no longer open',body:'Select the conversation with the stream picker.',level:'info'});
            cx.notify();continue;
          }
          if (cmd.startsWith('retry-checkpoint:')) {
            this.newConversation(JSON.parse(decodeURIComponent(cmd.slice(17))), cx, true);
            continue;
          }
          if (cmd.startsWith('retry-open:')) {
            const request = JSON.parse(decodeURIComponent(cmd.slice(11)));
            cx.spawn(async cx => {
              try {
                await retryOpen(request);
              } catch (e) {
                notify({
                  title: 'Stream retry needs attention',
                  body: String(e),
                  level: 'warning'
                });
              }
              cx.notify();
            });
            continue;
          }
          if (cmd.startsWith('fresh-chat:')) {
            this.newConversation(JSON.parse(decodeURIComponent(cmd.slice(11))), cx);
            continue;
          }
          if (cmd === 'prune-empty-views') {
            this.pruneEmpty(cx);
            continue;
          }
          if(cmd==='move-stream'){openOverlay({mod:'repo-portrait',kind:'popup',width:400,props:{kind:'move'}});continue;}
          if (cmd === 'add-stream' || cmd === 'remove-stream') {
            openOverlay({
              mod: 'repo-portrait',
              kind: 'popup',
              width: 340,
              props: {
                kind: 'layout-menu',
                operation: cmd === 'add-stream' ? 'add' : 'remove'
              }
            });
            continue;
          }
          const syncCommand = /^([a-z0-9-]+)-(update|merge)$/.exec(cmd);
          if (syncCommand) {
            const c = laneConfig(syncCommand[1]);
            if (c) openOverlay({
              mod: 'repo-sync',
              kind: 'dialog',
              width: 780,
              height: 690,
              props: {
                context: c,
                source: syncCommand[2] === 'update' ? 'default' : null
              }
            });
            cx.notify();
            continue;
          }
          const infoCommand = /^([a-z0-9-]+)-info-(agents|context|usage|services|git)$/.exec(cmd);
          if (infoCommand) {
            info(infoCommand[1], infoCommand[2]);
            cx.notify();
            continue;
          }
          const m = /^([a-z0-9-]+)-(conversation|read|files|changes|tests|review|docker|questions|actions|info|choose|browser|quality|interaction)$/.exec(cmd);
          if (m) {
            const lane = m[1],
              name = m[2];
            if (['browser', 'quality', 'interaction'].includes(name)) openOverlay({
              mod: 'repo-portrait',
              kind: 'popup',
              width: 240,
              props: {
                kind: name,
                lane
              }
            });
            else if (name === 'actions') openOverlay({
              mod: 'repo-portrait',
              kind: 'popup',
              width: 285,
              props: {
                kind: 'actions',
                lane
              }
            });
            else if (name === 'choose') picker(lane);
            else if (name === 'info') info(lane, (shared(INFO) || {})[lane] ? null : 'agents');
            else if (name === 'conversation') await focusConversation(lane);
            else view(lane, name);
          }
          cx.notify();
        }
      });
      if (!shared(KEY)) setShared(KEY, props().defaults || {});
      if (!shared(VIEWS)) setShared(VIEWS, {
        top: null,
        bottom: 'docker'
      });
      cx.timer.every(5000, cx => {
        if (this.polling) return;
        this.polling = true;
        cx.spawn(async cx => {
          try {
            await followOpens();
          } finally {
            this.polling = false;
            cx.notify();
          }
        });
      });
      cx.timer.every(3000, cx => this.refresh(cx));
      this.refresh(cx);
    }
    if (this.kind === 'layout-menu' && props().operation === 'remove') {
      cx.timer.every(1000, cx => {
        const pending = this.shutdown;
        if (!pending?.token) return;
        // The window manager owns removal. Dismiss only this request's popup.
        if (!(shared('repo.portrait.shutdown') || {})[pending.id] && !sameShutdownView(laneConfig(pending.id), pending.context)) {
          closeOverlay(props().overlay);
          return;
        }
        cx.notify();
      });
    }
    if (this.kind === 'choose') {
      const id = props().overlay;
      picker(props().lane);
      if (id) closeOverlay(id);
    }

  }
  newConversation(target, cx, retry = false) {
    if (this.chatBusy) return;
    this.chatBusy = true;
    cx.spawn(async cx => {
      try {
        const result = await requestCheckpoint(target, retry);
        notify({
          title: 'New conversation',
          body: result.message,
          level: 'info'
        });
      } catch (e) {
        notify({
          title: 'New conversation needs attention',
          body: String(e),
          level: 'warning'
        });
      } finally {
        this.chatBusy = false;
        cx.notify();
      }
    });
  }
  button(id, text, fn, on = false) {
    const t = theme();
    return div().id(id).px(9).py(5).rounded(5).text_size(12).text_color(on ? t.foreground : t.accent).bg(on ? t.selected : t.chrome).hover(s => s.bg(t.hover)).cursor_pointer().on_click(fn).child(text);
  }
  refresh(cx) {
    if (Object.values(shared(VIEWS) || {}).includes('questions') && terminals().some(r => agentState(r) === 'blocked')) {
      const minute = Math.floor(Date.now() / 60000);
      if (shared('repo.questions.minute') !== minute) setShared('repo.questions.minute', minute);
    }
    if (this.busy) return;
    this.busy = true;
    cx.spawn(async cx => {
      try {
        this.closeFinishedStreams(cx);
        try { await publishViews(this,shared('repo.portrait.displayed')||{}); this.syncError=''; }
        catch(e) { this.syncError=String(e); }
        await refreshStatuses(shared(KEY) || {});
        this.closeFinishedStreams(cx);
      } finally {
        this.busy = false;
        cx.notify();
      }
    });
  }

  sync() {
    const current = layout();
    if (!find(current, 'portrait-root')) return;
    const complete = {
      ...(shared(COMPLETE) || {})
    };
    let completionChanged = false;
    for (const row of terminals()) {
      const state = agentState(row),
        old = this.agentStates[row.address];
      if (state === 'working' && complete[row.address]) {
        delete complete[row.address];
        completionChanged = true;
      } else if (state === 'done' || (old === 'working' && state === 'idle')) {
        if (!complete[row.address]) {
          complete[row.address] = true;
          completionChanged = true;
        }
      }
      this.agentStates[row.address] = state;
    }
    if (completionChanged) setShared(COMPLETE, complete);
    // Publish the displayed terminal, which can differ from a saved stream pin
    // after restarting a conversation. Other windows use this for navigation.
    const displayed = Object.fromEntries(laneIds(current).map(lane => {
      const c=laneConfig(lane), lead=leadFor(terminals(),c);
      return [lane,{...c,terminal:lead?.address||null,created:lead?.created_ms??null}];
    }));
    if(JSON.stringify(shared('repo.portrait.displayed'))!==JSON.stringify(displayed))
      setShared('repo.portrait.displayed',displayed);
    const pendingFocus=shared('repo.portrait.focus-pending');
    this.rememberConversation(current, displayed, pendingFocus);
    if(pendingFocus && find(current,pendingFocus.node||pendingFocus.lane+'-conversation')?.content?.terminal===pendingFocus.terminal){
      setShared('repo.portrait.focus-pending',null);
      run('pane.focus',{terminal:pendingFocus.terminal});
    }
    const copy = JSON.parse(JSON.stringify(current));
    let changed = false;
    const selected = shared(VIEWS) || {};
    for (const lane of laneIds(copy)) {
      const c = laneConfig(lane),
        lead = leadFor(terminals(), c),
        existingBody = find(copy, lane + '-conversation'),
        body = ensureConversation(copy, lane);
      if (body && !existingBody) changed = true;
      const content = lead ? {
        terminal: lead.address
      } : {
        mod: 'repo-portrait',
        props: {
          kind: 'empty',
          lane
        }
      };
      if (!body) continue;
      if (JSON.stringify(body.content) !== JSON.stringify(content)) {
        body.content = content;
        changed = true;
      }
      if(restoreConversation(copy,lane))changed=true;
      const dock = find(copy, lane + '-views'),
        stack = dock,
        hide = !selected[lane];
      if (!dock) {
        this.error = 'Missing view: ' + lane + '-views';
        continue;
      }
      const question=(shared('repo.portrait.questions')||{})[lane];
      const questionLive=question && relatives(c).some(r=>r.address===question);
      if(bindQuestion(copy,lane,questionLive?question:null))changed=true;
      if(fillInfoColumn(copy,lane))changed=true;
      const side = find(copy, lane + '-info');
      if (side && side.hidden !== !(shared(INFO) || {})[lane]) {
        side.hidden = !(shared(INFO) || {})[lane];
        changed = true;
      }
      if (dock.hidden !== hide) {
        dock.hidden = hide;
        changed = true;
      }
      if (selected[lane] && stack.active !== lane + '-' + selected[lane]) {
        stack.active = lane + '-' + selected[lane];
        changed = true;
      }
    }
    if (changed) {
      try {
        run('layout.set', {
          layout: copy
        });
        this.error = '';
      } catch (e) {
        this.error = String(e);
      }
    }
  }
  rememberConversation(current, displayed, pendingFocus) {
    const key = 'repo.portrait.last-conversation';
    const active = focused();
    const bound = lane => displayed[lane]?.terminal &&
      find(current, lane + '-conversation')?.content?.terminal === displayed[lane].terminal;
    const selected = active && active.pane === null &&
      Object.keys(displayed).find(lane => bound(lane) && displayed[lane].terminal === active.terminal);
    if (selected && shared(key) !== selected) setShared(key, selected);
    // A fresh layout can initially focus an unrelated, hidden native tab.
    // Never override an explicit selection, a move, or a new user action.
    const lane = this.resumeLane;
    if (!lane) return;
    if (selected || pendingFocus || !displayed[lane] || Date.now() - this.started > 10000) {
      this.resumeLane = null;
    } else if (bound(lane)) {
      this.resumeLane = null;
      run('pane.focus', {terminal: displayed[lane].terminal});
    }
  }
  restoreWindows(cx, startup = false) {
    if (checking() || this.restoringWindows) return;
    this.restoringWindows = true;
    const home = appHome();
    cx.spawn(async cx => {
      try {
        const r = await exec('python3', [home + '/helpers/window.py',
          startup ? 'startup' : 'restore-windows', '--source', home], {timeout: 120000});
        if (r.code) throw Error(r.stderr || 'The saved windows could not be opened.');
        const {failed} = JSON.parse(r.stdout);
        if (failed.length) throw Error('Some saved windows could not be restored. Retry from Add stream → Restore windows.');
      } catch (error) {
        notify({title:'Window restore needs attention', body:String(error), level:'warning'});
      } finally {
        this.restoringWindows = false;
        cx.notify();
      }
    });
  }
  openWindow(lane, cx) {
    if (this.busy) return;
    this.busy = true;
    this.error = '';
    cx.notify();
    const overlay = props()?.overlay;
    cx.spawn(async cx => {
      try {
        const r = await exec('python3', [appHome() + '/helpers/window.py', 'open', '--source', appHome(), '--lane', lane]);
        if (r.code) throw Error(r.stderr || r.stdout);
        const out = JSON.parse(r.stdout);
        if (overlay) closeOverlay(overlay);
        notify({
          title: 'Separate Herdr window',
          body: out.message,
          level: 'success'
        });
      } catch (e) {
        this.error = String(e);
        notify({
          title: 'Cannot open a separate window',
          body: this.error,
          level: 'warning'
        });
      } finally {
        this.busy = false;
        cx.notify();
      }
    });
  }
  render(cx) {
    const t = theme(),
      p = props() || {},
      lane = p.lane,
      c = this.actionStream || laneConfig(),
      lead = leadFor(terminals(), c),
      buttons = (items) => h_flex().gap(4).flex_wrap().items_center().children(items);
    if (this.panel) return this.panel.render(cx);
    if (this.kind === 'stream-status') {
      const summary = laneStatus(c, lead);
      const key = JSON.stringify([c?.on, c?.cwd]);
      const job = (shared('repo.checkpoint-status') || {})[key];
      return v_flex().p(12).gap(6).bg(t.background).text_color(t.foreground)
        .child(summary.progress ? checkpointBar(summary.progress, t) : div().font_semibold().child(summary.current))
        .when(!!summary.progress?.message, e => e.child(div().text_size(12).child(summary.progress.message)))
        .child(div().text_size(12).child('Last confirmed · ' + summary.last))
        .when(!summary.progress || summary.attention, e => e.child(div().text_size(12).text_color(summary.attention ? t.blocked : t.muted).child(summary.action)))
        .when(!summary.progress, e => e.child(div().text_size(10).text_color(t.muted).child(summary.timing)))
        .when(!!job?.state, e => e.child(control('checkpoint-details', 'Checkpoint details', () => {
          closeOverlay(p.overlay);
          openOverlay({mod:'repo-portrait', kind:'dialog', width:430, props:{kind:'progress', key}});
        })));
    }
    if (this.kind === 'progress') {
      const job = (shared('repo.checkpoint-status') || {})[p.key] || {},
        op = operation(job),
        error = (shared('repo.operation-errors') || {})[p.key],
        progress = checkpointProgress(job, null, error);
      return v_flex().p(16).gap(10).bg(t.background).text_color(t.foreground)
        .child(div().font_semibold().child(job.handoff ? 'Role handoff' : 'Conversation checkpoint'))
        .when(!!progress, e => e.child(checkpointBar(progress, t)))
        .children((op.steps || []).map(step => div().text_size(12).text_color(step.status === 'failed' ? t.blocked : step.status === 'active' ? t.accent : t.muted)
          .child(stepText(progress && step.status === 'active' ? {...step, label:progress.label} : step))))
        .child(div().text_size(12).text_color(op.failed || error ? t.blocked : t.foreground).child(error || progress?.message || job.message || 'Waiting for checkpoint status…'))
        .when(op.can_retry, e => e.child(control('retry-checkpoint', 'Retry unfinished step', () => {
          const c = Object.values(shared(KEY) || {}).find(c => JSON.stringify([c.on, c.cwd]) === p.key);
          if (c) this.newConversation({
            ...c,
            terminal: job.target,
            token: job.token
          }, cx, true);
        }, {
          icon: 'refresh'
        })))
        .child(div().text_size(11).text_color(t.muted).child('Stage reports show activity. Only verification confirms the saved checkpoint.'));
    }
    if (this.kind === 'mobile-placement') {
      const pending=mobileRequests(terminals());
      const request=pending.find(r=>r.token===this.placementToken);
      let el=v_flex().p(12).gap(6).bg(t.surface).text_color(t.foreground)
        .child(div().font_semibold().child(request?'Where should '+request.name+' open?':'Streams opened on mobile'));
      const place=(choice,target,cx)=>{
        if(this.busy)return;
        this.busy=true;this.error='';cx.notify();
        cx.spawn(async cx=>{try{await placeMobile(request,choice,target,p.overlay);}
          catch(e){this.error=String(e);}finally{this.busy=false;cx.notify();}});
      };
      if(!request)el=el.children(pending.map(r=>control('mobile-'+r.address,r.name+' · '+r.role,(_e,cx)=>{this.placementToken=r.token;cx.notify();})))
        .when(!pending.length,e=>e.child('No streams waiting for placement.'));
      else {
        el=el.child(control('mobile-window','In a new window',(_e,cx)=>place('window',null,cx)));
        for(const id of laneIds(layout())){
          const name=laneConfig(id)?.stream || 'empty stream';
          for(const [axis,label] of [['row','Beside '],['column','Below ']])
            el=el.child(control('mobile-'+id+axis,label+name,(_e,cx)=>place(axis,id,cx)));
        }
        el=el.child(control('mobile-dismiss','Keep on mobile only',(_e,cx)=>place('dismiss',null,cx)));
      }
      return el.when(!!this.error,e=>e.child(div().text_color(t.blocked).child(this.error)));
    }
    if (this.kind === 'attention') {
      const waiting=attentionRows(terminals());
      return v_flex().p(10).gap(5).bg(t.background).text_color(t.foreground)
        .child(div().px(8).py(4).font_semibold().child('Waiting for input · '+waiting.length))
        .children(waiting.map(row=>control('attention-'+row.address,row.display+' · '+row.reason,()=>{
          requestAttention(row,p.overlay);
        },{icon:'message',tone:'attention'})))
        .when(!waiting.length,e=>e.child(div().px(8).py(6).text_color(t.muted).child('All caught up')));
    }
    if (this.kind === 'manager') {
      this.sync();
      const waiting=attentionRows(terminals()), placements=mobileRequests(terminals());
      return h_flex().size_full().pl(85).pr(10).gap(8).items_center().bg(t.chrome)
        .child(div().flex_1().text_size(13).font_semibold().text_color(t.foreground).child(this.error || p.windowTitle || 'Studio / Work · Portrait'))
        .when(!!placements.length,e=>e.child(control('portrait-mobile',placements.length===1?'Place '+placements[0].name:placements.length+' mobile streams to place',
          ()=>openOverlay({mod:'repo-portrait',kind:'popup',width:390,props:{kind:'mobile-placement',token:placements.length===1?placements[0].token:null}}),{icon:'columns',dropdown:true})))
        .when(!!this.syncError,e=>e.child(div().text_size(11).tooltip(this.syncError).child('Stream sync unavailable')))
        .child(control('portrait-attention',waiting.length ? waiting.length+' agent'+(waiting.length===1?' needs':'s need')+' you' : 'All caught up',()=>{
          if(waiting.length===1)requestAttention(waiting[0]);
          else openOverlay({mod:'repo-portrait',kind:'popup',width:430,props:{kind:'attention'}});
        },{icon:'message',tone:waiting.length?'attention':null}).rounded(4))
        .child(control('portrait-sidebar', 'Spaces & agents', () => run('layout.toggle', {
          id: 'sidebar'
        }), {
          icon: 'tree',
          compact: true
        }))
        .child(control('portrait-add', 'Add stream', () => openOverlay({
          mod: 'repo-portrait',
          kind: 'popup',
          width: 340,
          props: {
            kind: 'layout-menu',
            operation: 'add'
          }
        }), {
          icon: 'plus',
          dropdown: true
        }))
        .child(control('portrait-move', 'Move stream', () => openOverlay({mod:'repo-portrait',kind:'popup',width:400,props:{kind:'move'}}), {icon:'columns',dropdown:true}))
        .child(control('portrait-remove', 'Close down workstream', () => openOverlay({
          mod: 'repo-portrait',
          kind: 'popup',
          width: 340,
          props: {
            kind: 'layout-menu',
            operation: 'remove'
          }
        }), {
          icon: 'minus',
          compact: true
        }));
    }
    if (this.kind === 'empty') {
      const empty = v_flex().size_full().justify_center().items_center().gap(12).bg(t.background).text_color(t.muted)
        .child(div().text_size(16).child((c?.repo || 'Repository') + ' · ' + (c?.stream || '')));
      // The source terminal may disappear before the new one is verified.
      // Offering Open here would invite a second launch.
      const progress = c && laneStatus(c, lead).progress;
      if (progress) return empty.child(v_flex().w_full().max_w(360).px(12).gap(8)
        .child(checkpointBar(progress, t))
        .when(!!progress.message, e => e.child(div().text_size(12).child(progress.message))));
      return empty
        .child(div().text_size(12).child('No live ' + (c?.role === 'studio' ? 'Studio' : 'Work') + ' conversation in Herdr.'))
        .child(this.button('empty-open', c ? 'Open conversation' : 'Choose stream', () => c ? dialog(lane, 'open') : picker(lane)))
        .child(div().text_size(11).child('Your checkout and saved conversations remain available.'));
    }
    if (this.kind === 'layout-menu') {
      const ids = laneIds(layout()),
        configs = shared(KEY) || {};
      let el = v_flex().p(12).gap(5).bg(t.surface).text_color(t.foreground)
        .child(div().px(8).py(4).font_semibold().child(p.operation === 'remove' ? 'Close down workstream' : this.separateWindow ? 'Open which stream in a new window?' : this.splitAxis ? 'Which stream should split?' : 'Add a stream'));
      if (this.error) el = el.child(div().text_size(12).text_color(t.muted).child(this.error));
      if (this.confirmLast) return el
        .child(div().text_size(12).child('This is the last stream view. Close this Herdr instance too?'))
        .child(control('close-last-window', 'Close this Herdr instance', (_e, cx) => this.removeSlot(this.confirmLast.id, cx, this.confirmLast.discard, 'close'), {icon:'external'}))
        .child(control('keep-empty-window', 'Keep an empty window', (_e, cx) => this.removeSlot(this.confirmLast.id, cx, this.confirmLast.discard, 'keep'), {icon:'minus'}))
        .child(control('cancel-last-window', 'Cancel', (_e, cx) => { this.confirmLast=null; this.confirmRemove=null; cx.notify(); }));
      if (this.confirmRemove) return el
        .child(div().text_size(12).child('This view has unsaved editor text. Close it and discard that text? Files on disk and running agents will be preserved.'))
        .child(control('confirm-remove-view', 'Discard editor text and close view', (_e, cx) => this.removeSlot(this.confirmRemove, cx, true), {icon:'minus'}))
        .child(control('cancel-remove-view', 'Keep view', (_e, cx) => { this.confirmRemove=null; cx.notify(); }));
      if (p.operation === 'remove' && this.shutdown) {
        const {id, context, token} = this.shutdown;
        const key = JSON.stringify([context.on, context.cwd]);
        const job = (shared('repo.checkpoint-status') || {})[key];
        const result = token && job?.token === token ? job : null;
        const progress = checkpointProgress(result, context, (shared('repo.operation-errors') || {})[key]);
        el = el.child(div().font_semibold().child(context.repo + ' / ' + context.stream));
        if (result?.state === 'closed') return el
          .child(div().text_size(12).child(result.message))
          .child(control('finish-close', 'Close saved view', (_e, cx) => this.finishShutdown(cx), {strong:true}));
        if (this.busy || token && !result?.operation?.failed) return el
          .when(!!progress, e => e.child(checkpointBar(progress, t)))
          .child(div().text_size(12).child(result?.message || 'Requesting shutdown…'))
          .when(!!token, e => e.child(control('continue-background', 'Return to conversation', () => closeOverlay(p.overlay))));
        const back = control('back-shutdown', 'Back', (_e, cx) => { this.shutdown=null; this.error=''; cx.notify(); });
        if (result || !this.shutdown.plan) return el
          .child(div().text_size(12).child(result?.operation?.failed ? 'Previous shutdown attempt: ' + result.message : (this.shutdown.loading ? 'Checking the remote merge and Docker volumes…' : 'Could not verify this stream.')))
          .when(!this.shutdown.loading, e => e.child(control('retry-preview', 'Check again', (_e, cx) => this.previewShutdown(id, context, cx))))
          .child(back);
        const {plan, keep, keptVolumes} = this.shutdown;
        if (plan.other_terminals?.length) return el
          .child(div().text_size(12).child('Other terminals still use this checkout. Finish them before cleanup.'))
          .children(plan.other_terminals.map(name => div().text_size(12).child(name)))
          .child(control('refresh-owners', 'Check again', (_e, cx) => this.previewShutdown(id, context, cx)))
          .child(control('view-only', 'Only close the view', (_e, cx) => this.removeSlot(id, cx)))
          .child(back);
        const option = (id, label) => control('keep-' + id, (keep[id] ? '☑ ' : '☐ ') + label, (_e, cx) => {
          keep[id] = !keep[id];
          cx.notify();
        });
        const retiring = plan.linked && plan.base && !keep.checkout && !keep.scratch && !keep.docker;
        el = el.child(div().text_size(12).child('Save pending changes, verify the remote commit and close the lead conversation.'));
        if (plan.helpers?.length) el = el.child(div().text_size(12).child('Terminals that will close: ' + plan.helpers.map(h => h.name).join(', ')));
        if (plan.scratch) el = el.child(option('scratch', 'Keep scratch files and worktree'));
        if (plan.scratch && !retiring && !keep.scratch)
          el = el.child(div().text_size(12).child('Test and review logs stay with this worktree. Other scratch files will be removed.'));
        if (plan.docker) el = el.child(option('docker', 'Keep running Docker project, volumes and worktree'));
        if (!keep.docker) for (const name of plan.volumes) {
          el = el.child(control('keep-volume-' + name, (keptVolumes.includes(name) ? '☑ ' : '☐ ') + 'Keep ' + name,
            (_e, cx) => {
              this.shutdown.keptVolumes = keptVolumes.includes(name) ? keptVolumes.filter(v => v !== name) : [...keptVolumes, name];
              cx.notify();
            }));
        }
        if (plan.linked && plan.base && !keep.scratch && !keep.docker)
          el = el.child(option('checkout', 'Keep worktree and local branch'));
        if (retiring) el = el.child(div().text_size(12).child('Removing this worktree also deletes its ignored local files, including any .env files.'))
          .child(option('branch', 'Keep local branch after removing worktree'));
        if (plan.remote_branch || plan.stale_tracking) el = el.child(option('remote', plan.remote_branch ? 'Keep merged remote branch' : 'Keep cached branch entry'));
        if (lastStreamInWindow(layout(), id)) el = el.child(option('window', 'Keep this window open after cleanup'));
        if (!plan.base) el = el.child(div().text_size(12).child('Worktree, Git branches and volumes are kept until a clean merge can be verified.'));
        return el.child(control('confirm-shutdown', 'Save and clean up', (_e, cx) => this.startShutdown(id, context, cx), {strong:true}))
          .child(back);
      }
      if (p.operation === 'remove') {
        el = el.child(control('only-close-view', (this.onlyView ? '☑' : '☐') + ' Only close the view', (_e, cx) => { this.onlyView=!this.onlyView; this.error=''; cx.notify(); }));
        return el.children(ids.map(id => control('target-' + id, (configs[id]?.repo || 'Empty') + ' / ' + (configs[id]?.stream || id), (_e, cx) => {
          const context = configs[id];
          if (this.onlyView || !context) return this.removeSlot(id, cx);
          const saved = (shared('repo.portrait.shutdown') || {})[id];
          const job = (shared('repo.checkpoint-status') || {})[JSON.stringify([context.on, context.cwd])];
          const same = saved && saved.context.cwd === context.cwd && saved.context.on === context.on && saved.context.stream === context.stream && saved.context.role === context.role && job?.token === saved.token;
          // An owner from a failed preflight may already have exited. Recheck before offering shutdown.
          const failedPreflight = job?.close_stream && job.operation?.failed && job.failed_stage === 'queued';
          if (!same || failedPreflight || (job.state === 'closed' && leadFor(terminals(), context))) {
            return this.previewShutdown(id, context, cx);
          }
          this.shutdown = saved;
          this.error = '';
          cx.notify();
        }, {icon:'minus'}).w_full()));
      }
      if (this.splitAxis || this.separateWindow) {
        el = el.children(ids.map(id => control('target-' + id, (configs[id]?.repo || 'Empty') + ' / ' + (configs[id]?.stream || id), (_e, cx) => this.separateWindow ? this.openWindow(id, cx) : this.addSlot(this.splitAxis, id, cx), {
          icon: this.separateWindow ? 'external' : 'columns'
        }).w_full()));
      } else {
        el = el.child(control('add-below', 'Below · stack vertically', (_e, cx) => this.addSlot('column', null, cx), {
            icon: 'rows'
          }).w_full())
          .child(control('add-beside', 'Beside · side by side', (_e, cx) => this.addSlot('row', null, cx), {
            icon: 'columns'
          }).w_full())
          .child(control('split-below', 'Split a stream · top / bottom', (_e, cx) => {
            this.splitAxis = 'column';
            cx.notify();
          }, {
            icon: 'rows'
          }).w_full())
          .child(control('split-beside', 'Split a stream · left / right', (_e, cx) => {
            this.splitAxis = 'row';
            cx.notify();
          }, {
            icon: 'columns'
          }).w_full())
          .child(control('add-window', 'In a separate Herdr window', (_e, cx) => {
            const template = ids[0];
            closeOverlay(p.overlay);
            picker(template, {
              newWindow: true,
              context: p.attention?.context,
              activeTerminal: p.attention?.address
            });
          }, {
            icon: 'external'
          }).w_full())
          .child(control('restore-windows', 'Restore windows', () => {
            closeOverlay(p.overlay);
            run('repo-portrait.restore-windows');
          }, {icon:'refresh'}).w_full());
      }
      return el.when(!!this.error, e => e.child(div().px(8).text_size(12).text_color(t.blocked).child(this.error)));
    }
    if (this.kind === 'interaction') {
      const rows = relatives(c),
        flow = workflowForLane((shared('repo.flow-status') || {})[JSON.stringify([c?.on, c?.cwd])], c),
        tone = interactionTone(rows, lead, shared(COMPLETE), flow);
      return v_flex().p(8).gap(4).bg(t.surface).text_color(t.foreground)
        .child(control('interaction-conversation', 'Conversation', (_e, cx) => {
          closeOverlay(p.overlay);
          cx.spawn(async cx => {
            await focusConversation(lane);
            cx.notify();
          });
        }, {
          icon: 'message',
          tone: tone === 'ready' ? 'ready' : tone === 'error' ? 'error' : null
        }).w_full())
        .child(control('interaction-questions', 'Questions' + ((rows.some(r => agentState(r) === 'blocked') || flow?.state === 'needs-you') ? ' · needs you' : ''), () => {
          setShared('repo.portrait.questions',{...(shared('repo.portrait.questions')||{}),[lane]:null});
          view(lane, 'questions');
          closeOverlay(p.overlay);
        }, {
          icon: 'question',
          tone: tone === 'attention' ? 'attention' : null
        }).w_full())
        .child(this.attachments.menu(c,lead,cx));
    }
    if (this.kind === 'actions') {
      const item = (id, label, action, role) => control(id, label, () => {
        closeOverlay(p.overlay);
        dialog(lane, action, role);
      }, {
        icon: ({
          open: 'message',
          prepare: 'book',
          implement: 'play',
          helper: 'agents',
          pause: 'pause'
        })[action]
      });
      return v_flex().p(12).gap(5).bg(t.surface).text_color(t.foreground)
        .child(div().px(8).py(4).text_size(12).font_semibold().child(c.repo + ' · ' + c.stream))
        .when(!!lead, e => e.child(control('new-chat', 'New conversation · same stream', () => {
          const target = {
            ...c,
            terminal: lead.address
          };
          closeOverlay(p.overlay);
          openOverlay({
            mod: 'confirm',
            kind: 'dialog',
            width: 470,
            height: 260,
            props: {
              title: 'Save checkpoint and start fresh?',
              detail: 'Ask the current agent to save progress and next steps in the handoff, commit intended changes (WIP is fine), and push this stream branch. Restart only after that checkpoint is verified. No full test run or review. Busy agents/workflows must finish first; commit or push failures keep the chat open.',
              command: {
                name: 'repo-portrait.fresh-chat:' + encodeURIComponent(JSON.stringify(target))
              }
            }
          });
        }, {
          icon: 'message'
        })))
        .when(!!lead, e => e.child(control('handoff-role', 'Hand off to…', () => {
          closeOverlay(p.overlay);
          openOverlay({mod:'repo-stream-picker',kind:'dialog',width:560,height:340,props:{handoff:true,lane,context:{...c,terminal:lead.address}}});
        }, {icon:'message'})))
        .child(item('open-studio', 'Open Studio conversation', 'open', 'studio'))
        .child(item('open-work', 'Open Work conversation', 'open', 'work'))
        .child(item('prepare', 'Prepare implementation', 'prepare', 'work'))
        .child(item('implement', 'Implement → Review', 'implement', 'work'))
        .child(item('helper', 'Add scoped helper', 'helper', c.role))
        .child(item('pause', 'Pause workflow', 'pause', c.role));
    }
    if (this.kind === 'browser') {
      const picked = (shared(VIEWS) || {})[lane];
      return v_flex().p(8).gap(4).bg(t.surface).text_color(t.foreground)
        .children([
          ['read', 'Docs', 'book', 'Markdown and text documents'],
          ['files', 'Files', 'folder', 'Browse and edit repository files'],
          ['changes', 'Git', 'changes', 'Working changes and staging']
        ].map(([id, label, icon, detail]) =>
          control('browser-' + id, label, () => {
            view(lane, id);
            closeOverlay(p.overlay);
          }, {
            icon,
            selected: picked === id
          }).w_full().tooltip(detail)));
    }
    if (this.kind === 'quality') {
      const picked = (shared(VIEWS) || {})[lane];
      return v_flex().p(8).gap(4).bg(t.surface).text_color(t.foreground)
        .children([
          ['tests', 'Tests', 'test'],
          ['review', 'Review', 'shield']
        ].map(([id, label, icon]) => control('quality-' + id, label, () => {
          view(lane, id);
          closeOverlay(p.overlay);
        }, {
          icon,
          selected: picked === id
        }).w_full()));
    }
    if (this.kind === 'choose') return div();
    const r = scopedRequest();
    if (r && !this.seen.has(r.key)) {
      this.seen.add(r.key);
      let ack = false;
      try {
        const result = JSON.parse(terminals().find(t => t.address === r.address)?.labels?.['repo-read.result'] || '{}');
        ack = !r.local && result.id === r.id && (r.time < this.started || (result.viewer !== 'tui' && result.status === 'shown'));
      } catch {}
      if (!ack) view(lane, /\.(md|markdown|mdown|mkd|txt|docx|odt|pdf)$/i.test(r.path) ? 'read' : 'files');
    }
    const key = c ? JSON.stringify([c.on, c.cwd]) : null,
      status = workflowForLane((shared('repo.flow-status') || {})[key], c);
    const picked = (shared(VIEWS) || {})[lane],
      browser = ['read', 'files', 'changes'].includes(picked) ? picked : (shared('repo.portrait.browser') || {})[lane] || 'read';
    const state = agentState(lead) || 'not open';
    if (!c) return h_flex().size_full().px(10).items_center().bg(t.chrome).child(control('configure-empty', 'Choose a stream', () => picker(lane), {
      icon: 'plus',
      dropdown: true
    }));
    const tone = interactionTone(relatives(c), lead, shared(COMPLETE), status),
      failed = panels => panelFailed(lane, c, panels);
    const health = laneStatus(c, lead);
    const compact = (this.width || 1500) < 1250;
    const statusWidth = compact ? (health.progress ? 110 : 100) : 190;
    return h_flex().id('stream-controls').size_full().px(8).gap(4).items_center().bg(t.chrome).text_color(t.foreground)
      .on_size_change((size, cx) => {
        if ((size.width < 1250) !== ((this.width || 1500) < 1250)) {
          this.width = size.width;
          cx.notify();
        }
      })
      .child(div().id('choose-stream').min_w(120).max_w(300).flex_none().truncate().font_semibold().text_size(12).cursor_pointer().tooltip('Change stream or agent · ' + (c?.repo || '') + ' / ' + (c?.stream || ''))
        .on_click(() => picker(lane)).child((c?.repo || 'Choose') + ' / ' + (c?.stream || 'stream') + ' ▾'))
      .child(div().text_size(10).flex_none().text_color(state === 'working' ? t.working : state === 'blocked' ? t.blocked : t.muted).child(c?.role || ''))
      .when(!!(shared('repo.operation-status') || {})[lane]?.active, e => {
        const opening = shared('repo.operation-status')[lane];
        return e.child(div().max_w(150).truncate().text_size(11).text_color(t.accent)
          .tooltip(opening.message || '').child(progressText(opening)));
      })
      .when(!!(shared('repo.operation-status') || {})[lane]?.retry, e => e.child(control('retry-opening', 'Retry', () => run('repo-portrait.retry-open:' + encodeURIComponent(JSON.stringify((shared('repo.operation-status') || {})[lane].retry))), {
        icon: 'refresh',
        compact: true
      })))
      .child(div().id('stream-status').max_w(statusWidth).min_w(0).text_size(11)
        .when(!!health.progress, e => e.w(statusWidth))
        .when(!health.progress, e => e.truncate())
        .text_color(health.bad || health.attention ? t.blocked : t.muted).cursor_pointer()
        .on_click(() => openOverlay({mod:'repo-portrait', kind:'popup', width:335, props:{kind:'stream-status', lane}}))
        .tooltip([health.progress?.description || health.current, 'Last confirmed · ' + health.last, health.action, health.timing].join('\n'))
        .child(health.progress ? checkpointBar(health.progress, t, {
          header:true, compact, attention:health.attention ? health.label : ''
        }) : health.label))
      .child(div().flex_1().min_w(8))
      .child(this.attachments.render(c,lead,cx))
      .child(control('view-agent', picked === 'questions' ? 'Questions' : 'Conversation', () => openOverlay({
        mod: 'repo-portrait',
        kind: 'popup',
        width: 245,
        props: {
          kind: 'interaction',
          lane
        }
      }), {
        icon: picked === 'questions' ? 'question' : 'message',
        selected: !picked || picked === 'questions',
        compact,
        dropdown: true,
        tone
      }))
      .when(picked==='questions' && !!(shared('repo.portrait.questions')||{})[lane],e=>e.child(control('question-back','Back to questions',()=>setShared('repo.portrait.questions',{...(shared('repo.portrait.questions')||{}),[lane]:null}),{icon:'rows',compact:true})))
      .child(control('view-docker', 'Docker', () => view(lane, picked === 'docker' ? null : 'docker'), {
        icon: 'docker',
        selected: picked === 'docker',
        compact,
        tone: failed(['docker']) ? 'error' : null
      }))
      .child(control('view-browser', browser === 'read' ? 'Docs' : browser === 'files' ? 'Files' : 'Git', () => openOverlay({
        mod: 'repo-portrait',
        kind: 'popup',
        width: 230,
        props: {
          kind: 'browser',
          lane
        }
      }), {
        icon: browser === 'read' ? 'book' : browser === 'files' ? 'folder' : 'changes',
        selected: ['read', 'files', 'changes'].includes(picked),
        compact,
        dropdown: true,
        tone: failed(['read', 'files', 'changes']) ? 'error' : null
      }))
      .child(control('view-quality', picked === 'review' ? 'Review' : 'Tests', () => openOverlay({
        mod: 'repo-portrait',
        kind: 'popup',
        width: 210,
        props: {
          kind: 'quality',
          lane
        }
      }), {
        icon: picked === 'review' ? 'shield' : 'test',
        selected: ['tests', 'review'].includes(picked),
        compact,
        dropdown: true,
        tone: failed(['tests', 'review']) ? 'error' : null
      }))
      .child(control('flow-actions', 'Actions', () => openOverlay({
        mod: 'repo-portrait',
        kind: 'popup',
        width: 300,
        props: {
          kind: 'actions',
          lane
        }
      }), {
        icon: 'bolt',
        compact,
        dropdown: true
      }))
      .child(control('stream-info', 'Information', () => info(lane, (shared(INFO) || {})[lane] ? null : 'agents'), {
        icon: 'sidebar',
        selected: !!(shared(INFO) || {})[lane],
        compact: true
      }));
  }

  addSlot(axis, target, cx) {
    const template = target || laneIds(layout())[0];
    closeOverlay(props().overlay);
    picker(template, {
      placement: {
        axis,
        target
      },
      fresh: !props().attention,
      context: props().attention?.context,
      activeTerminal: props().attention?.address
    });
  }
  pruneEmpty(cx) {
    let tree = layout();
    const configs = shared(KEY) || {};
    let changed = false;
    for (const id of laneIds(tree)) {
      if (laneIds(tree).length <= 1) break;
      const node = find(tree, id + '-conversation');
      if (!configs[id] && node?.content?.mod === 'repo-portrait' && node.content.props?.kind === 'empty' && !Object.entries(shared('repo.portrait.unsaved') || {}).some(([key, value]) => key.startsWith(id + ':') && value)) {
        tree = removeLane(tree, id);
        changed = true;
      }
    }
    if (changed) run('layout.set', {
      layout: tree
    });
    cx.notify();
  }
  previewShutdown(id, context, cx) {
    const selection = {id, context, loading:true};
    this.shutdown = selection;
    this.error = '';
    cx.notify();
    cx.spawn(async cx => {
      try {
        const args = [context.stream, '--close-preview'];
        const lead = leadFor(terminals(), context);
        if (lead) args.push('--target', lead.address.split('/').pop());
        const result = await exec('repo-new-conversation.py', args, {on:context.on, cwd:context.cwd});
        if (result.code) throw Error(result.stderr || 'Could not check the stream.');
        selection.plan = JSON.parse(result.stdout);
        selection.keep = {};
        selection.keptVolumes = [];
        selection.target = lead?.address;
      } catch (e) {
        if (this.shutdown === selection) this.error = String(e);
      } finally {
        selection.loading = false;
        cx.notify();
      }
    });
  }

  startShutdown(id, context, cx) {
    if (this.busy) return;
    if (Object.entries(shared('repo.portrait.unsaved') || {}).some(([key, dirty]) => key.startsWith(id + ':') && dirty)) {
      this.error = 'Save your open editor changes before shutting down.';
      cx.notify();
      return;
    }
    const current = (shared(KEY) || {})[id];
    if (!current || current.on !== context.on || current.cwd !== context.cwd || current.stream !== context.stream || current.role !== context.role) {
      this.error = 'The selected stream changed. Reopen the close menu.';
      cx.notify();
      return;
    }
    this.busy = true;
    this.error = '';
    cx.notify();
    cx.spawn(async cx => {
      try {
        const lead = leadFor(terminals(), current);
        if (lead?.address !== this.shutdown.target) throw Error('Lead conversation changed. Check again.');
        const {plan} = this.shutdown;
        const args = cleanupArguments(current.stream, this.shutdown);
        const result = await exec('repo-new-conversation.py', args, {on:current.on, cwd:current.cwd});
        if (result.code) throw Error(result.stderr || result.stdout || 'Could not start shutdown.');
        this.shutdown.token = JSON.parse(result.stdout).token;
        const pending = {...(shared('repo.portrait.shutdown') || {})};
        this.shutdown.keepWindow = !!this.shutdown.keep.window;
        pending[id] = {id, context, primary:plan.primary, token:this.shutdown.token, closedShell:plan.shell_target, keepWindow:this.shutdown.keepWindow};
        setShared('repo.portrait.shutdown', pending);
      } catch (e) {
        this.error = String(e);
      } finally {
        this.busy = false;
        cx.notify();
      }
    });
  }

  closeFinishedStreams(cx) {
    const pending = shared('repo.portrait.shutdown') || {};
    const jobs = shared('repo.checkpoint-status') || {};
    for (const [id, request] of Object.entries(pending)) {
      const context = request.context;
      const result = jobs[JSON.stringify([context.on, context.cwd])];
      if (!request.token || result?.token !== request.token || !result.close_stream || result.state !== 'closed') continue;
      if (!sameShutdownView((shared(KEY) || {})[id], context)) {
        setShared('repo.portrait.shutdown', withoutLaneState(shared('repo.portrait.shutdown'), id));
        continue;
      }
      const lead = leadFor(terminals(), context);
      if (lead && lead.address.split('/').pop() !== (result.target || request.closedShell)) {
        // A new conversation claimed the slot after the confirmed shutdown.
        setShared('repo.portrait.shutdown', withoutLaneState(shared('repo.portrait.shutdown'), id));
        continue;
      }
      if (lead || Object.values(shared('repo.open-requests') || {}).some(open => open?.lane === id)) continue;
      if (Object.entries(shared('repo.portrait.unsaved') || {}).some(([key, dirty]) => dirty && key.startsWith(id + ':'))) continue;
      this.removeSlot(id, cx, false, request.keepWindow ? 'keep' : 'close');
    }
  }

  finishShutdown(cx) {
    const {id, context, keepWindow} = this.shutdown;
    if (sameShutdownView((shared(KEY) || {})[id], context) && !leadFor(terminals(), context))
      this.removeSlot(id, cx, false, keepWindow ? 'keep' : 'close');
    else closeOverlay(props().overlay);
  }

  removeSlot(id, cx, discard=false, lastChoice=null) {
    try {
      if (!discard && Object.entries(shared('repo.portrait.unsaved') || {}).some(([key, value]) => key.startsWith(id + ':') && value)) {
        this.confirmRemove=id;
        cx.notify();
        return;
      }
      const current = layout();
      const last = laneIds(current).length === 1 && laneIds(current)[0] === id;
      if (last && !lastChoice) {
        this.confirmLast={id, discard};
        this.confirmRemove=null;
        cx.notify();
        return;
      }
      const quitWindow = lastChoice === 'close' && lastStreamInWindow(current, id);
      const tree = removeLane(current, id);
      run('layout.set', {
        layout: tree
      });
      for (const key of [KEY, VIEWS, INFO, 'repo.portrait.displayed', 'repo.portrait.shutdown', 'repo.portrait.browser', 'repo.portrait.questions']) {
        setShared(key, withoutLaneState(shared(key), id));
      }
      setShared('repo.portrait.unsaved', withoutLaneState(shared('repo.portrait.unsaved'), id, true));
      // A pending open must not put a closed stream back in this view.
      setShared('repo.open-requests', Object.fromEntries(Object.entries(shared('repo.open-requests') || {}).filter(([, request]) => request?.lane !== id)));
      if (props()?.overlay) closeOverlay(props().overlay);
      // Each managed window is its own Herdr app instance; never stop hc.
      if (quitWindow) run('app.quit');
    } catch (e) {
      this.error = e?.message || (e ? String(e) : 'Could not close this view. Reopen the stream menu and try again.');
      cx.notify();
    }
  }

  close() {
    this.panel?.close?.();
    this.path?.release();
    this.stream?.release();
    this.repo?.release();
  }
}
