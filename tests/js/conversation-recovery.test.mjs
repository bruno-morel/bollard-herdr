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

test('inline messages stay with their lane while the original terminal survives wrapping and recovery',async()=>{
 const {setInlineConversation,makeLane}=await import('../../desktop/shared/stream-tree.js');
 const terminal={id:'top-conversation',type:'block',size:{weight:9},min:240,content:{terminal:'remote/t12'}};
 const info={id:'top-info',size:{weight:3}}, parent={id:'top-body',children:[terminal,info]};
 const tree={id:'top-lane',children:[parent]};
 assert.equal(setInlineConversation(tree,'top','chat1'),true);
 const column=parent.children[0];
 assert.equal(column.size.weight,9);
 assert.equal(column.children[1],terminal);
 assert.deepEqual(terminal.content,{terminal:'remote/t12'});
 assert.equal(setInlineConversation(tree,'top','chat1'),false);
 assert.equal(setInlineConversation(tree,'top','chat2'),true);
 assert.deepEqual(column.children[0].content.props,{kind:'transcript',lane:'top',chat:'chat2'});
 assert.equal(findNode(makeLane(tree,'other'),'other-transcript'),null);
 column.children.pop();const restored=ensureConversation(tree,'top');
 assert.equal(column.children[1],restored);
 column.size.weight=7;
 assert.equal(setInlineConversation(tree,'top',null),true);
 assert.deepEqual(parent.children,[restored,info]);
 assert.equal(restored.size.weight,7);assert.equal(restored.min,240);
});
