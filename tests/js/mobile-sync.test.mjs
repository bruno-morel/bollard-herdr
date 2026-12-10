import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const source=readFileSync(new URL('../../herdr/mods/repo-portrait/mobile-sync.js',import.meta.url),'utf8')
  .replace(/^import .*$/gm,'').replaceAll('export ','');
const token='12:52bf3f39-3533-42c7-a110-808826989312';
function fixture(ack) {
  const row={address:'box/t1',state:'live',created_ms:12,labels:{'repo-tools.stream':'demo','repo-tools.role':'studio',
    'repo-tools.checkout':'/repo/demo','bollard.mobile-open':token}};
  const rows=[row], calls=[];
  const system={
    appHome:()=>'/tmp/example', checking:()=>false, layout:()=>({}), terminals:()=>rows,
    exec:async (_cmd,args)=>{calls.push(args[1]);return {code:0,stdout:JSON.stringify({place:ack})};},
    closeOverlay:()=>calls.push('close'), notify:()=>{}, laneIds:()=>['existing'], machineOf:()=>'box',
    showConversation:(...args)=>calls.push(['view',args[3]]),showInWindow:()=>calls.push('window')
  };
  const f=Function(...Object.keys(system),source+';return {mobileRequests,placeMobile}')(...Object.values(system));
  return {...f,calls,rows,row, request:f.mobileRequests(rows)[0]};
}
test('mobile opening stays a desktop request until the chosen view is placed',async()=>{
  for(const choice of ['window','row','column','dismiss']) {
    const f=fixture(true);assert.equal(f.request.name,'demo');assert.deepEqual(f.calls,[]);
    await f.placeMobile(f.request,choice,'existing','overlay');
    if(choice==='dismiss')assert.deepEqual(f.calls,['dismiss-view','close']);
    else if(choice==='window')assert.deepEqual(f.calls,['claim-view','window','close']);
    else assert.deepEqual(f.calls,['claim-view',['view',{exactTerminal:true,placement:{axis:choice,target:'existing'}}],'close']);
  }
});
test('stale and duplicate requests never change the layout',async()=>{
  const f=fixture(false);await f.placeMobile(f.request,'row','existing','overlay');
  assert.deepEqual(f.calls,['claim-view','close']);
  for(const change of [{state:'finished'},{parent:'t2'},{labels:{}},{created_ms:13}]){
    assert.deepEqual(f.mobileRequests([{...f.row,...change}]),[]);
  }
  f.rows.pop();await assert.rejects(f.placeMobile(f.request,'row',null,null));
  assert.deepEqual(f.calls,['claim-view','close']);
});
