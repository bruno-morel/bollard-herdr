import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {streamStatus} from '../../desktop/shared/activity.js';

// Exercise the actual controller projection and desktop render paths without
// launching a conversation, writing shared state or connecting to a host.
const reports = JSON.parse(execFileSync('python3', ['-B', '-c', `
import json, repo_operations as ops
job = dict(stream='sample', target='lead', started_at=100, updated=120, heartbeat=280,
           handoff=dict(id='work', base='work', source_base='studio'))
def report(stage, now=290, **extra):
    state = 'saving' if stage in ('committing','pushing') else stage
    return ops.describe('checkpoint', dict(job, state=state, stage=stage, **extra), now=now)
print(json.dumps([report('saving'), report('pushing'), report('restarting'),
    report('restarting', handoff_dispatched=True), report('restarting', 308, handoff_dispatched=True),
    report('started', destination_terminal='destination'), report('restarting', 400, handoff_dispatched=True)]))
`], {cwd:new URL('../../bin/', import.meta.url), encoding:'utf8'}));

function element() {
  const node = {items:[], child(x){this.items.push(x);return this;}, children(xs){this.items.push(...xs);return this;},
    when(condition, fn){return condition ? fn(this) : this;}, id(x){this.name=x;return this;},
    loop(){this.pulses=true;return this;}, on_click(fn){this.click=fn;return this;}};
  return new Proxy(node,{get:(o,k,proxy)=>k in o ? o[k] : ()=>proxy});
}
function nodes(root) {
  return typeof root === 'string' ? [root] : [root, ...root.items.flatMap(nodes)];
}
const mod = file => readFileSync(new URL('../../herdr/mods/repo-portrait/'+file,import.meta.url),'utf8')
  .replace(/^import [^;]*;\n/gm,'').replaceAll('export default ','').replaceAll('export ','');
const code = mod('checkpoint.js') + '\n' + mod('main.js') + '\nreturn Portrait;';
function fixture() {
  const context = {on:'host', cwd:'/sample', stream:'sample', terminal:'host/lead', role:'studio'};
  const key = JSON.stringify([context.on, context.cwd]);
  const ui = {context, job:reports[0], error:'', children:[], props:{lane:'top',kind:'header'}};
  const part = {new:element};
  const api = {View:class {}, div:element, v_flex:element, h_flex:element,
    Progress:part, ProgressTrack:part, ProgressIndicator:part, theme:()=>({}),
    props:()=>ui.props, laneConfig:()=>context, scopedRequest:()=>null, terminals:()=>[],
    leadFor:()=>null, relatives:()=>ui.children, streamStatus, workflowForLane:()=>null,
    shared:name=>({'repo.checkpoint-status':{[key]:ui.job},'repo.operation-errors':{[key]:ui.error}})[name],
    interactionTone:()=>null, panelFailed:()=>false, agentState:()=>null, VIEWS:'views', INFO:'info', COMPLETE:'done',
    control:(id,text,fn)=>element().id(id).child(text).on_click(fn),
    openOverlay:options=>{ui.props=options.props;}, closeOverlay:()=>{},
    operation:job=>job.operation, stepText:step=>step.label};
  const Portrait = new Function(...Object.keys(api), code)(...Object.values(api));
  ui.render = (job=ui.job, width=1500) => {
    ui.job=job;
    const view=Object.assign(new Portrait(), {kind:ui.props.kind, width, attachments:{render:element}});
    const tree=nodes(view.render({}));
    const status=tree.find(e=>e.name==='stream-status');
    return status ? nodes(status) : tree;
  };
  return ui;
}
const pulses = tree => tree.filter(e=>e.pulses === true).length;

test('handoff header follows reported stages through source exit and slow Docker startup',()=>{
  const ui=fixture();
  assert.ok(ui.render(reports[0]).includes('Saving context'));
  assert.ok(ui.render(reports[1]).includes('Pushing branch'));
  assert.ok(ui.render(reports[2]).includes('Finishing Studio'));
  const wide=ui.render(reports[3]);
  assert.ok(wide.includes('Opening Work · Docker setup') && wide.includes('3:10'));
  const narrow=ui.render(reports[4], 850);
  assert.ok(narrow.includes('Docker setup') && narrow.includes('3:28'));
  assert.equal(pulses(narrow),1);
  narrow[0].click();
  const popup=ui.render();
  assert.ok(popup.includes('Step 6 of 6 · Opening Work · Docker setup'));
  assert.ok(popup.includes(reports[4].message));
  popup.find(e=>e.name==='checkpoint-details').click();
  assert.ok(ui.render().includes('Pushing branch'));
  assert.equal(pulses(ui.render(reports[5])),0);
});

test('no active bar for another lane, a stale report, a failed refresh or a finished handoff',()=>{
  const ui=fixture();
  for (const field of ['on','cwd','stream','terminal','role']) {
    const initial=ui.context[field];
    ui.context[field]='other';
    assert.equal(pulses(ui.render(reports[3])),0,field);
    ui.context[field]=initial;
  }
  ui.error='Offline';
  const offline=ui.render();
  assert.equal(pulses(offline),0);
  assert.ok(offline.includes('Status unavailable'));
  ui.error='';
  for (const job of [reports[5],reports[6],{}]) assert.equal(pulses(ui.render(job)),0);
});

test('an outstanding helper permission keeps priority over the progress label',()=>{
  const ui=fixture();
  ui.children=[{state:'live',status:{state:'blocked',kind:'permission'}}];
  const waiting=ui.render();
  assert.ok(waiting.includes('Permission needed'));
  assert.equal(pulses(waiting),0);
  ui.children=[];
  assert.equal(pulses(ui.render()),1);
});

test('the gap between source exit and verified launch never offers a duplicate open',()=>{
  const ui=fixture();
  ui.props.kind='empty';
  const opening=ui.render(reports[3]);
  assert.ok(opening.includes(reports[3].message));
  assert.equal(pulses(opening),1);
  assert.ok(!opening.includes('Open conversation'));
  assert.ok(ui.render({}).includes('Open conversation'));
});
