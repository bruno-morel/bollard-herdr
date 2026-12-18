import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const source=readFileSync(new URL('../../herdr/mods/repo-portrait/main.js', import.meta.url),'utf8');
const methods=source.slice(source.indexOf('  rememberConversation('),source.indexOf('  openWindow('));

function fixture(check=false,fail=false) {
  const calls=[], warnings=[], tasks=[], active={pane:'native'}, saved={};
  const cx={spawn:f=>tasks.push(f(cx)),notify:()=>{}};
  const system={
    checking:()=>check, appHome:()=>'/example',
    exec: async (_,args)=>{calls.push(args);return {code:0,stdout:JSON.stringify({failed:fail?['sibling']:[]})};},
    notify:n=>warnings.push(n), focused:()=>active, shared:k=>saved[k], setShared:(k,v)=>saved[k]=v,
    find:(tree,id)=>tree[id],run:(name,arg)=>calls.push([name,arg.terminal])
  };
  const manager = new Function(...Object.keys(system),'return new (class { '+methods+' })()')(...Object.values(system));
  manager.started=Date.now();
  return {manager,cx,tasks,calls,warnings,active,saved};
}

test('one startup per manager, no launches while checking, manual restore after completion',async()=>{
  const dry=fixture(true);
  dry.manager.restoreWindows(dry.cx,true);
  assert.equal(dry.tasks.length,0);
  const {manager,cx,tasks,calls}=fixture();
  manager.restoreWindows(cx,true);
  manager.restoreWindows(cx);
  assert.equal(tasks.length,1);
  await tasks[0];
  manager.restoreWindows(cx);
  await tasks[1];
  assert.deepEqual(calls.map(args=>args[1]),['startup','restore-windows']);
});

test('failed profile permits a later retry and never changes the stream',async()=>{
  const {manager,cx,tasks,warnings}=fixture(false,true);
  manager.restoreWindows(cx);
  await tasks[0];
  assert.equal(warnings[0].level,'warning');
  assert.equal(manager.restoringWindows,false);
});

test('restore last conversation only after the new terminal is bound and only once',()=>{
  const {manager,calls}=fixture();
  manager.resumeLane='top';
  const tree={'top-conversation':{content:{terminal:'old'}}};
  const leads={top:{terminal:'new'}};
  manager.rememberConversation(tree,leads);
  assert.equal(calls.length,0);
  tree['top-conversation'].content.terminal='new';
  manager.rememberConversation(tree,leads);
  manager.rememberConversation(tree,leads);
  assert.deepEqual(calls,[['pane.focus','new']]);
});

test('never override a selected stream or a pending move',()=>{
  const {manager,calls,active,saved}=fixture();
  const tree={'top-conversation':{content:{terminal:'a'}},'second-conversation':{content:{terminal:'b'}}};
  const leads={top:{terminal:'a'},second:{terminal:'b'}};
  manager.resumeLane='second';
  Object.assign(active,{pane:null,terminal:'a'});
  manager.rememberConversation(tree,leads);
  assert.equal(saved['repo.portrait.last-conversation'],'top');
  manager.resumeLane='second';
  active.pane='native';
  manager.rememberConversation(tree,leads,{lane:'top'});
  manager.rememberConversation(tree,leads);
  assert.equal(calls.length,0);
});
