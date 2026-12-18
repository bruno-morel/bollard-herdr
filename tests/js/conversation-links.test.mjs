import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {checkoutPath,terminalPath,documentLink,picturePath} from '../../desktop/shared/conversation-links.js';
import {laneIds,findNode} from '../../desktop/shared/stream-tree.js';
const root='/work/project';
test('remote file and line links resolve against the clicked terminal, encoded file URLs decode once',()=>{
  assert.equal(terminalPath({kind:'file',raw:'../docs/demo.md#L4-L9',line:4},root,root+'/src'),'docs/demo.md');
  assert.equal(terminalPath({kind:'file',raw:'file:///work/project/pic%20one.png'},root,root),'pic one.png');
  assert.equal(terminalPath({kind:'file',raw:'./x:2',path:root+'/x:2'},root,root),'x:2');
  for(const raw of ['file://other/work/project/x','file:///work/project/%2e%2e/a','/work/project2/x','//evil/x','../../x','file:///work/project/%00x','.git/config']){
    assert.equal(terminalPath({kind:'file',raw},root,root),null,raw);
  }
  assert.equal(checkoutPath('~/file',root,root),null);
});
test('document links preserve web targets and stay relative to the open file',()=>{
  assert.deepEqual(documentLink('../shot%201.png',root,'docs/a.md'),{path:'shot 1.png'});
  assert.deepEqual(documentLink('https://example.org/a#b',root,'docs/a.md'),{url:'https://example.org/a#b'});
  for(const path of ['javascript:alert(1)','../../secret','%00','file://other/path'])assert.ok(!documentLink(path,root,'a.md').path);
  assert.equal(picturePath('proof.JPEG'),true);
});
test('a click targets only the owning window lane and web links pass through', async()=>{
  const source=readFileSync(new URL('../../herdr/mods/repo-portrait/link.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'').replace('export async function','async function');
  const nodes=['a','b'].flatMap((lane,i)=>[{id:lane+'-header',content:{mod:'repo-portrait',props:{kind:'header',lane}}},{id:lane+'-conversation',content:{terminal:'box/t'+i}}]);
  const opened=[],notices=[];
  const click=new Function('layout','terminals','shared','notify','findNode','laneIds','KEY','machineOf','requestFile','terminalPath','picturePath','openOverlay',source+';return handleLink')(
    ()=>({children:nodes}),()=>[{address:'box/t1',cwd:'/work/Project',labels:{'repo-tools.checkout':root},state:'live',created_ms:17}],()=>({a:{cwd:'/other',on:'box'},b:{cwd:root,on:'box'}}),v=>notices.push(v),findNode,laneIds,'lanes',()=> 'box',(...a)=>opened.push(a),terminalPath,picturePath,spec=>opened.push(spec));
  const from={terminal:'box/t1',machine:'box',cwd:root+'/src'};
  assert.equal(await click({source:from,link:{kind:'file',raw:'./one.md'}}),'handled');
  assert.deepEqual(opened[0],[{cwd:root,on:'box'},'src/one.md','b']);
  assert.equal(await click({source:from,link:{kind:'file',raw:'./proof.png'}}),'handled');
  assert.deepEqual(opened.pop().props,{kind:'picture',target:{cwd:root,on:'box',address:'box/t1',created:17},item:{name:'proof.png',path:'src/proof.png'}});
  const link={kind:'conversation-image',created:17,chat:'sample',name:'proof.png',ref:'102-0',digest:'a'.repeat(64)};
  assert.equal(await click({source:from,link}),'handled');
  assert.deepEqual(opened.pop().props,{kind:'picture',actual:true,chat:'sample',
    target:{cwd:root,on:'box',address:'box/t1',created:17,terminal:'t1'},
    item:{name:link.name,ref:link.ref,digest:link.digest}});
  const before=opened.length;
  for(const invalid of [{created:16},{digest:'bad'},{ref:'../other.png'}]){
    await click({source:from,link:{...link,...invalid}});
  }
  assert.equal(opened.length,before);
  assert.equal(await click({source:from,link:{kind:'url',raw:'https://example.org'}}),'pass');
  await click({source:from,link:{kind:'file',raw:'/other/file'}});assert.equal(notices.length,1);
});
