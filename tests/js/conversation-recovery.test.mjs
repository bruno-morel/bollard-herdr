import test from 'node:test';
import assert from 'node:assert/strict';
import {ensureConversation,findNode} from '../../desktop/shared/stream-tree.js';

test('recreates a removed conversation beside the preserved information pane',()=>{
 const info={id:'top-info',hidden:true};
 const tree={id:'top-body',children:[info]};
 const body=ensureConversation(tree,'top');
 assert.equal(tree.children[0],body);
 assert.equal(tree.children[1],info);
 body.content={terminal:'remote/new-terminal'};
 assert.equal(ensureConversation(tree,'top'),body);
 assert.equal(tree.children.length,2);
 assert.deepEqual(body.content,{terminal:'remote/new-terminal'});
 assert.equal(ensureConversation(tree,'removed-lane'),null);
});

test('recovered chat uses the surviving information pane weight scale',()=>{
 for(const weight of [.24,1,31]){
  const info={id:'top-info',size:{weight},max:430};
  const tree={id:'top-body',children:[info]};
  const body=ensureConversation(tree,'top');
  assert.equal(body.size.weight/info.size.weight,3);
  assert.equal(info.max,430);
  body.size.weight=weight*2;
  assert.equal(ensureConversation(tree,'top').size.weight,weight*2);
 }
});

test('information column fills its weighted split without changing the user divider',async()=>{
 const {fillInfoColumn}=await import('../../desktop/shared/stream-tree.js');
 const info={id:'top-info',size:{weight:.24},min:210,max:430,hidden:true};
 const chat={id:'top-conversation',size:{weight:.76},min:240};
 const tree={id:'top-body',children:[chat,info]};
 assert.equal(fillInfoColumn(tree,'top'),true);
 assert.equal(info.max,undefined);
 assert.equal(info.min,210);assert.equal(info.hidden,true);
 assert.equal(info.size.weight,.24);assert.equal(chat.size.weight,.76);
 assert.equal(fillInfoColumn(tree,'top'),false);
 assert.equal(fillInfoColumn(tree,'absent'),false);
});

test('existing picture splits collapse back to one live conversation with its original width',async()=>{
 const {restoreConversation,makeLane}=await import('../../desktop/shared/stream-tree.js');
 for(const present of [false,true]){
  const terminal={id:'top-conversation',type:'block',content:{terminal:'remote/t12'},size:{weight:1},min:64};
  const transcript={id:'top-transcript',content:{mod:'repo-portrait',props:{kind:'transcript',lane:'top'}}};
  const column={id:'top-chat',type:'column',size:{weight:7},min:240,children:present?[transcript,terminal]:[transcript]};
  const info={id:'top-info',size:{weight:3}};
  const parent={id:'top-body',children:[column,info]}, tree={id:'top-lane',children:[parent]};
  assert.equal(findNode(makeLane(tree,'new'),'new-transcript'),null);
  assert.equal(restoreConversation(tree,'top'),true);
  const restored=parent.children[0];
  if(present)assert.equal(restored,terminal);
  else assert.equal(restored.content.props.kind,'empty');
  assert.equal(restored.id,'top-conversation');
  assert.deepEqual(parent.children,[restored,info]);
  assert.deepEqual(restored.size,{weight:7});assert.equal(restored.min,240);
  assert.equal(restoreConversation(tree,'top'),false);
 }
});

test('one surface for pictures, typing, and native controls across stream changes',async()=>{
 const {setChatView,makeLane}=await import('../../desktop/shared/stream-tree.js');
 const terminal={id:'top-conversation',type:'block',content:{terminal:'server/t9'},size:{weight:8},min:240,max:1200};
 const info={id:'top-info',size:{weight:2}};
 const body={id:'top-body',children:[terminal,info]},tree={id:'top-lane',children:[body]};
 assert.equal(setChatView(tree,'top','chat-a'),true);
 const stack=body.children[0];assert.equal(stack.type,'stack');assert.equal(stack.active,'top-rich-chat');
 assert.equal(findNode(tree,'top-conversation'),terminal);assert.equal(body.children[1],info);
 assert.equal(setChatView(tree,'top','chat-a'),false);
 assert.equal(setChatView(tree,'top','chat-a',true),true);assert.equal(stack.active,terminal.id);
 assert.equal(setChatView(tree,'top','chat-b'),true);
 assert.equal(findNode(tree,'top-rich-chat').content.props.chat,'chat-b');
 const newLane=makeLane(tree,'next');assert.equal(findNode(newLane,'next-chat-view'),null);
 stack.size={weight:3};setChatView(tree,'top',null);
 assert.deepEqual(body.children,[terminal,info]);assert.equal(terminal.size.weight,3);
});
