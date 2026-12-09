import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {findNode,laneIds,removeLane,withoutLaneState} from '../../desktop/shared/stream-tree.js';

function fixture(two=false, overlay="test") {
  let tree=JSON.parse(readFileSync(new URL('../../herdr/layouts/studio-work-portrait.json',import.meta.url)));
  const ids=laneIds(tree),id=ids[0];
  if(!two)tree=removeLane(tree,ids[1]);
  const store={'lanes':{[id]:{cwd:'/gone'}},'repo.open-requests':{old:{lane:id}}};
  const calls=[];
  const source=readFileSync(new URL('../../herdr/mods/repo-portrait/main.js',import.meta.url),'utf8');
  const guard=source.slice(source.indexOf('function sameShutdownView('),source.indexOf('export default class Portrait'));
  const methods=['closeFinishedStreams','removeSlot'].map(name=>{
    const start=source.indexOf('  '+name+'(');
    return source.slice(start,source.indexOf('\n  }',start)+4);
  });
  const live=[];
  const make=new Function('findNode','leadFor','terminals','shared','setShared','layout','run','props','closeOverlay','laneIds','removeLane','withoutLaneState',
    "const KEY='lanes',VIEWS='views',INFO='info'; "+guard+"return ({"+methods.join(',')+'});');
  const view=make(findNode,rows=>rows[0],()=>live,k=>store[k],(k,v)=>store[k]=v,()=>tree,(cmd,args)=>{
    calls.push(cmd);if(cmd==='layout.set')tree=args.layout;
  },()=>({overlay}),()=>calls.push('overlay.close'),laneIds,removeLane,withoutLaneState);
  return {view,id,store,calls,live,tree:()=>tree,ids:()=>laneIds(tree),cx:{notify(){}}};
}
test('last stream asks before changing anything; explicit close targets only this window',()=>{
  const f=fixture();f.view.removeSlot(f.id,f.cx);
  assert.deepEqual(f.calls,[]);
  assert.equal(f.view.confirmLast.id,f.id);
  assert.ok(f.store.lanes[f.id]);
  f.view.removeSlot(f.id,f.cx,false,'close');
  assert.deepEqual(f.calls,['layout.set','overlay.close','app.quit']);
  assert.deepEqual(f.store.lanes,{});
  assert.deepEqual(f.store['repo.open-requests'],{});
});
test('keeping an empty window or removing a non-last stream never closes the app',()=>{
  for(const two of [false,true]) {
    const f=fixture(two);if(two)f.store.lanes[f.ids()[1]]={stream:'open'};f.view.removeSlot(f.id,f.cx,false,'keep');
    assert.deepEqual(f.calls,['layout.set','overlay.close']);
  }
});
test('unsaved edits require discard before last-window confirmation',()=>{
  const f=fixture();f.store['repo.portrait.unsaved']={[f.id+':file']:true};
  f.view.removeSlot(f.id,f.cx);
  assert.equal(f.view.confirmRemove,f.id);assert.equal(f.view.confirmLast,undefined);
  f.view.removeSlot(f.id,f.cx,true);
  assert.equal(f.view.confirmLast.discard,true);assert.deepEqual(f.calls,[]);
});

test('shutdown defaults to all previewed cleanup and honours individual keep choices', () => {
  const source=readFileSync(new URL('../../desktop/shared/operations.js',import.meta.url),'utf8');
  const start=source.indexOf('export function cleanupArguments');
  const fn=new Function('return ('+source.slice(start+7,source.indexOf('async function command',start)).trim()+')')();
  const plan={head:'head', base:'main', linked:true, remote_branch:true, helpers:[{ticket:'t1:1:2'}], volumes:['db','cache']};
  const args=(keep={}, keptVolumes=[], options=plan,target)=>fn('stream',{plan:options,keep,keptVolumes,target});
  const full=args();
  const shellPlan={...plan,shell_target:'t7',helpers:[{ticket:'shell:t7:10:111:4'},{ticket:'shell:t8:12:222:1'}]};
  assert.deepEqual(args({},[],plan,'host/t7').slice(-2),['--target','t7']);
  for(const selected of ['host/t7', undefined]) {
    const fromButton=args({},[],shellPlan,selected);
    assert.ok(!fromButton.includes('--target'));
    for(const h of shellPlan.helpers) assert.ok(fromButton.includes(h.ticket));
  }
  const stale={...plan,remote_branch:false,stale_tracking:true};
  assert.ok(args({},[],stale).includes('--prune-tracking'));
  assert.ok(!args({},[],stale).includes('--remove-remote'));
  assert.ok(!args({remote:true},[],stale).includes('--prune-tracking'));
  for (const arg of ['--remove-checkout','--remove-branch','--remove-remote','db','cache','t1:1:2']) assert.ok(full.includes(arg));
  for (const keep of [{scratch:true},{docker:true},{checkout:true}]) assert.ok(!args(keep).includes('--remove-checkout'));
  assert.ok(!args({docker:true}).includes('--volume'));
  assert.ok(!args({},['db']).includes('db'));
  assert.ok(args({branch:true,remote:true}).includes('--remove-checkout'));
  assert.ok(!args({branch:true,remote:true}).includes('--remove-branch'));
  assert.ok(!args({remote:true}).includes('--remove-remote'));
  assert.ok(!args({},[],{...plan,base:null,volumes:[]}).includes('--remove-checkout'));
});

function closedStream(two=false) {
  const f=fixture(two,null), context={on:'host',cwd:'/gone',stream:'example',role:'work',terminal:'host/t7'};
  f.store.lanes[f.id]=context;
  f.store['repo.open-requests']={};
  const request={id:f.id,context,token:'shutdown-token'};
  const job={token:request.token,target:'t7',state:'closed',close_stream:true};
  f.store['repo.portrait.shutdown']={[f.id]:request};
  f.store['repo.checkpoint-status']={[JSON.stringify([context.on,context.cwd])]:job};
  return {...f,request,job};
}
test('the window consumes the successful shutdown once with the popup dismissed',()=>{
  const f=closedStream(true), other=f.ids()[1];
  f.store.lanes[other]={stream:'still working'};
  f.view.closeFinishedStreams(f.cx);
  f.view.closeFinishedStreams(f.cx);
  assert.deepEqual(f.ids(),[other]);
  assert.equal(f.store.lanes[other].stream,'still working');
  assert.deepEqual(f.calls,['layout.set']);
  assert.deepEqual(f.store['repo.portrait.shutdown'],{});
});
test('final confirmed shutdown closes the instance unless keep-window was selected',()=>{
  for(const keep of [false,true]){
    const f=closedStream();f.request.keepWindow=keep;
    f.view.closeFinishedStreams(f.cx);
    assert.deepEqual(f.calls,keep ? ['layout.set'] : ['layout.set','app.quit']);
    assert.deepEqual(f.store.lanes,{});
  }
});
test('agentless shutdown waits for the last shell update and preserves a replacement lead',()=>{
  for (const address of ['host/t7','host/t8']) {
    const f=closedStream();
    f.job.target=null; f.request.closedShell='t7'; f.live.push({address});
    f.view.closeFinishedStreams(f.cx);
    assert.deepEqual(f.calls,[]);
    f.live.pop(); f.view.closeFinishedStreams(f.cx);
    assert.equal(!!f.store.lanes[f.id],address==='host/t8');
  }
});
test('late receipts cannot close a replaced, dirty, live, or reopening conversation',()=>{
  for(const mutate of [
    f=>{f.job.state='needs-you';}, f=>{f.job.close_stream=false;}, f=>{f.job.token='older';},
    f=>{f.store.lanes[f.id]={...f.request.context,terminal:'host/t2'};},
    f=>{f.store['repo.portrait.unsaved']={[f.id+':doc']:true};},
    f=>{f.store['repo.open-requests']={new:{lane:f.id}};},
    f=>{f.live.push({address:'host/t7'});}, f=>{f.live.push({address:'host/t8'});}
  ]) {
    const f=closedStream();mutate(f);f.view.closeFinishedStreams(f.cx);
    assert.deepEqual(f.calls,[]);assert.ok(f.store.lanes[f.id]);
  }
});

test('an unused placeholder does not keep the last workstream window open',()=>{
  for(const pending of [false,true]) {
    const f=closedStream(true), other=f.ids()[1];
    findNode(f.tree(),other+'-conversation').content={mod:'repo-portrait',props:{kind:'empty',lane:other}};
    if(pending) f.store['repo.open-requests']={opening:{lane:other}};
    f.view.closeFinishedStreams(f.cx);
    assert.deepEqual(f.calls,pending ? ['layout.set'] : ['layout.set','app.quit']);
  }
});
