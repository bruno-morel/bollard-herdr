import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {scopedAgents,agentTree,statusKind} from '../../herdr/mods/repo-portrait/agent-cards.js';

const source=readFileSync(new URL('../../herdr/mods/repo-portrait/info.js',import.meta.url),'utf8')
  .replace(/^import .*$/gm,'').replace('export default class Info','class Info').replaceAll('export ','');

// Draw the actual Agents pane against a fake host. No real approvals or terminal access.
function fixture(role='work'){
 const calls=[],tasks=[],ui={tab:'agents',stream:'demo',role,on:'box'};
 function element(id){
  const node={name:id,items:[],child(child){this.items.push(child);return this;},
   children(list){this.items.push(...list);return this;},
   when(condition,fn){return condition?fn(this):this;},
   on_change(fn){this.toggle=fn;return this;},checked(v){this.value=v;return this;}};
  return new Proxy(node,{get(obj,key,proxy){
   return key in obj ? obj[key] : ()=>proxy;
  }});
 }
 const location=()=>({key:JSON.stringify([ui.on,'/'+ui.stream]),cwd:'/'+ui.stream,...ui});
 const agents=()=>['lead','helper'].map((id,i)=>({address:ui.on+'/'+id,state:'live',cwd:'/'+ui.stream,
  parent:i?'lead':null,labels:{'repo-tools.stream':ui.stream,'repo-tools.role':i?'helper':ui.role}}));
 const context={View:class {},scopedLocation:location,props:()=>({lane:'top'}),INFO:'info',
  shared:key=>key==='info'?{top:ui.tab}:{},terminals:agents,leadFor:rows=>rows[0],activity:()=>({}),
  theme:()=>({}),palette:()=>({}),div:element,v_flex:element,h_flex:element,
  badge:element,caption:element,button:element,Switch:{new:element},scopedAgents,agentTree,statusKind,
  exec:async (cmd,args,opts)=>{
   if(cmd==='repo-panel.py')return {code:0,stdout:'{}'};
   assert.equal(cmd,'repo-auto-confirm');
   calls.push([args,opts]);
   return new Promise(resolve=>{ui.reply=(enabled,stream=args[1])=>resolve({code:0,stdout:JSON.stringify({enabled,stream})});});
  }};
 const Info=new Function(...Object.keys(context),source+';return Info;')(...Object.values(context));
 const cx={timer:{every(){}},notify(){},spawn:fn=>tasks.push(fn(cx))};
 const pane=new Info();pane.init({},cx);
 const render=()=>pane.render(cx).items[1].items.flatMap(row=>row.items.filter(y=>y.name==='stream-auto-confirm'));
 return {ui,calls,pane,cx,render,done:()=>Promise.all(tasks)};
}

for(const role of ['work','studio'])test('One switch per '+role+' stream, even with helpers',async()=>{
 const {ui,calls,pane,cx,render,done}=fixture(role);
 assert.deepEqual(render(),[]);
 assert.deepEqual(calls,[[['status','demo'],{cwd:'/demo',on:'box'}]]);
 ui.reply(false);await done();
 const switches=render();
 assert.equal(switches.length,1);
 assert.equal(switches[0].value,false);
 switches[0].toggle(true,cx);switches[0].toggle(true,cx);
 pane.refresh(cx,true);
 assert.equal(calls.length,2);
 assert.deepEqual(calls[1],[['on','demo'],{cwd:'/demo',on:'box'}]);
 ui.reply(true);await done();
 const on=render()[0];
 assert.equal(on.value,true);
 on.toggle(false,cx);assert.equal(calls[2][0][0],'off');
 ui.reply(false);await done();
 assert.equal(render()[0].value,false);
});

test('Old controls and late host replies cannot affect a different checkout',async()=>{
 const {ui,calls,cx,render,done}=fixture();
 render();ui.reply(true);await done();
 const old=render()[0];
 old.toggle(false,cx);
 const oldReply=ui.reply;
 ui.on='other';ui.stream='second';
 assert.deepEqual(render(),[]);
 old.toggle(false,cx);
 assert.equal(calls.length,3);
 ui.reply(true);oldReply(false);await done();
 assert.equal(render()[0].value,true);
 ui.tab=null;render()[0]?.toggle(false,cx);
 assert.equal(calls.length,3);
});

test('Unexpected responses require a status retry, never a blind toggle',async()=>{
 const {ui,calls,pane,cx,render,done}=fixture();
 render();ui.reply(true,'wrong');await done();
 assert.deepEqual(render(),[]);
 assert.match(pane.autoConfirm.error,/Invalid stream/);
 pane.autoConfirmRequest(pane.autoConfirm,'on',cx);
 assert.equal(calls.length,1);
 pane.refresh(cx,true);ui.reply(false);await done();
 assert.equal(render()[0].value,false);
});
