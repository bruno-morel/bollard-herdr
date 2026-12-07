import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

async function loadModule(path, imports = '') {
  const source = readFileSync(new URL(path, import.meta.url), 'utf8').replace(/^import .*;$/gm, '');
  return import('data:text/javascript;base64,' + Buffer.from(imports + source).toString('base64'));
}
const {interactionTone, workflowForLane} = await loadModule('../../desktop/shared/signals.js');
const row = status => ({address:'lead', status:{state:status}});

test('Conversation distinguishes readiness, requests, work and failure', () => {
  const completed = {lead:true};
  for (const state of ['idle', 'done']) {
    const lead = row(state);
    assert.equal(interactionTone([lead], lead, completed), 'ready');
    assert.equal(interactionTone([lead], lead, completed, {state:'needs-you'}), 'attention');
    assert.equal(interactionTone([lead, {status:'blocked'}], lead, completed), 'attention');
  }
  assert.equal(interactionTone([row('failed')], row('failed'), completed, {state:'needs-you'}), 'error');
  assert.equal(interactionTone([row('working')], row('working'), completed), null);
  assert.equal(interactionTone([], undefined, completed), null);
});

test('an earlier Work launch cannot mark an idle Studio conversation as waiting', () => {
  const lead = row('idle');
  const flow = {role:'work', state:'needs-you', action:'open'};
  const studioFlow = workflowForLane(flow, {role:'studio'});
  assert.equal(studioFlow, null);
  assert.equal(interactionTone([lead], lead, {}, studioFlow), 'ready');
  assert.equal(interactionTone([lead, {status:'blocked'}], lead, {}, studioFlow), 'attention');
  assert.equal(interactionTone([lead], lead, {}, workflowForLane(flow, {role:'work'})), 'attention');
});

test('the Conversation button renders distinct fills and pulses only for attention', async () => {
  const {button} = await loadModule('../../herdr/mods/repo-portrait/ui.js', `
    const theme = () => ({}), settings = () => ({dark:false});
    function h_flex() {
      const styles = {};
      const node = new Proxy(styles, {get(target, prop) {
        if (prop === 'styles') return styles;
        if (prop === 'when') return (flag, fn) => flag ? fn(node) : node;
        return value => { styles[prop] = value; return node; };
      }});
      return node;
    }
    const div = h_flex;
  `);
  const render = tone => button('chat', 'Conversation', ()=>{}, {tone, dropdown:true}).styles;
  const ready = render('ready'), attention = render('attention');
  assert.equal(ready.bg, '#16836625');
  assert.equal(attention.bg, '#bd851525');
  assert.equal(ready.child.styles.loop, undefined);
  assert.equal(attention.child.styles.loop, 'opacity');
});
