// Pure layout operations. These never start, stop or delete an agent/worktree.
export const clone=x=>JSON.parse(JSON.stringify(x));
export function findNode(n,id){if(n?.id===id)return n;for(const c of n?.children||[]){const found=findNode(c,id);if(found)return found;}return null;}
export function laneIds(tree){const out=[];function walk(n){if(!n)return;const p=n.content?.props;if(n.content?.mod==='repo-portrait'&&p?.kind==='header'&&p.lane)out.push(p.lane);for(const c of n.children||[])walk(c);}walk(tree);return [...new Set(out)];}
export function makeLane(template,id){
 const n=clone(template),old=n.id.slice(0,-5);
 function walk(x){if(!x)return;if(x.id?.startsWith(old+'-'))x.id=id+x.id.slice(old.length);if(x.active?.startsWith(old+'-'))x.active=id+x.active.slice(old.length);if(x.content?.props?.lane===old){x.content.props.lane=id;delete x.content.props.context;}for(const c of x.children||[])walk(c);}
 walk(n);restoreConversation(n,id);setChatView(n,id,null);n.size={weight:1};n.min=200;
 const tools=findNode(n,id+'-views');if(tools){tools.hidden=true;tools.active=id+'-read';tools.size={weight:.48};}
 const body=findNode(n,id+'-conversation');if(body)body.content={mod:'repo-portrait',props:{kind:'empty',lane:id}};
 const info=findNode(n,id+'-info');if(info)info.hidden=true;return n;
}
export function addLane(tree,id,{axis='column',target=null}={}){
 if(!['row','column'].includes(axis))throw Error('Choose below or beside.');
 const copy=clone(tree),ids=laneIds(copy);if(ids.includes(id))throw Error('Stream slot already exists.');
 const root=findNode(copy,'portrait-streams'),template=findNode(copy,ids[0]+'-lane');if(!root||!template)throw Error('Stream layout unavailable.');
 const fresh=makeLane(template,id);
 if(target){
  function split(n){for(let i=0;i<(n.children||[]).length;i++){const c=n.children[i];if(c.id===target+'-lane'){const size=c.size;c.size={weight:1};n.children[i]={id:'split-'+id,type:axis,size,gap:8,divider:{width:1,color:'border'},children:[c,fresh]};return true;}if(split(c))return true;}return false;}
  if(!split(root))throw Error('That stream is no longer displayed.');
 }else if(root.type===axis)root.children.push(fresh);
 else{const children=root.children;root.children=[{id:'group-'+id,type:root.type,children,size:{weight:Math.max(1,ids.length)},gap:8,divider:{width:1,color:'border'}},fresh];root.type=axis;}
 return copy;
}
export function removeLane(tree,id){
 if(!tree || typeof tree!=='object')throw Error('Layout is unavailable. Reopen the stream menu and try again.');
 const copy=clone(tree),ids=laneIds(copy);if(!ids.includes(id))return copy;
 if(ids.length===1){const root=findNode(copy,'portrait-streams');root.children=[makeLane(findNode(copy,id+'-lane'),id)];return copy;}
 function prune(n){if(!n)return null;if(n.id===id+'-lane')return null;if(n.children)n.children=n.children.map(prune).filter(Boolean);
  if((n.id?.startsWith('split-')||n.id?.startsWith('group-'))&&n.children?.length===1){const child=n.children[0];child.size=n.size||{weight:1};return child;}return n;}
 return prune(copy);
}

// Clear only per-view state. Do not stop terminals, remove worktrees, or touch
// operation checkpoints; closing a view must not cancel work in the background.
export function withoutLaneState(value, id, prefixed=false) {
 return Object.fromEntries(Object.entries(value || {}).filter(([key]) =>
   prefixed ? !key.startsWith(id+':') : key !== id));
}

// Herdr may remove a terminal-backed node when its old terminal is deleted.
// Restore the view slot, not the agent: sync binds it to the current live lead.
export function ensureConversation(tree, lane) {
 const existing=findNode(tree,lane+'-conversation');
 if(existing)return existing;
 const parent=findNode(tree,lane+'-body');
 if(!parent)return null;
 // Herdr can rescale the surviving sibling's weight when a terminal disappears.
 // Recover in that same scale instead of mixing a fixed 3 with (say) 31.
 const info=findNode(parent,lane+'-info');
 const siblingWeight=info?.size?.weight;
 const weight=Number.isFinite(siblingWeight)&&siblingWeight>0?siblingWeight*3:3;
 const node={id:lane+'-conversation',type:'block',
  content:{mod:'repo-portrait',props:{kind:'empty',lane}},
  size:{weight},min:240,background:'background',
  border:{width:1,color:'border'},radius:8};
 const column=findNode(parent,lane+'-chat')||findNode(parent,lane+'-chat-view');
 if(column){
  node.size={weight:1};node.min=64;
  column.children.push(node);
 }else parent.children=[node,...(parent.children||[])];
 return node;
}

// Weighted columns must fill their allocation; a max leaves trailing space
// because Herdr does not redistribute the capped portion to their sibling.
export function fillInfoColumn(tree,lane){
 const side=findNode(tree,lane+'-info');
 if(!side?.size?.weight || side.max===undefined)return false;
 delete side.max;return true;
}

// Insert a complete stream view, retaining its tools, dividers and terminal.
export function placeLane(tree, node, {target, position='below'}={}) {
 if(!['above','below','left','right'].includes(position))throw Error('Choose a placement.');
 const copy=clone(tree),root=findNode(copy,'portrait-streams');
 if(!root || !target || !findNode(copy,target+'-lane'))throw Error('Destination stream is no longer open.');
 if(findNode(copy,node.id))throw Error('This stream view is already in that window.');
 const fresh=clone(node),axis=['left','right'].includes(position)?'row':'column';
 function insert(n){for(let i=0;i<(n.children||[]).length;i++){
  const c=n.children[i];if(c.id===target+'-lane'){
   const size=c.size;c.size={weight:1};fresh.size={weight:1};
   n.children[i]={id:'split-'+fresh.id,type:axis,size,gap:8,divider:{width:1,color:'border'},children:['above','left'].includes(position)?[fresh,c]:[c,fresh]};return true;
  }if(insert(c))return true;
 }return false;}
 insert(root);return copy;
}
export function moveLane(tree, source, placement){
 if(source===placement.target)throw Error('Choose another stream to place it beside.');
 const node=findNode(tree,source+'-lane');if(!node)throw Error('Source stream is no longer open.');
 return placeLane(removeLane(tree,source),node,placement);
}
export function renameLane(node, old, id){
 const copy=clone(node);
 function walk(n){if(n.id?.startsWith(old+'-'))n.id=id+n.id.slice(old.length);if(n.active?.startsWith(old+'-'))n.active=id+n.active.slice(old.length);if(n.content?.props?.lane===old)n.content.props.lane=id;for(const c of n.children||[])walk(c);}
 walk(copy);return copy;
}

// Embed the originating agent terminal in Questions, leaving the lead untouched.
export function bindQuestion(tree,lane,terminal){
 const node=findNode(tree,lane+'-questions');if(!node)return false;
 const next={id:node.id,type:'block',content:terminal?{terminal}:{mod:'repo-portrait',props:{kind:'questions',lane}}};
 if(JSON.stringify(node)===JSON.stringify(next))return false;
 for(const key of Object.keys(node))delete node[key];Object.assign(node,next);return true;
}

// Migrate personal layouts saved by the previous picture view. Preserve the live
// terminal and the horizontal space the user allocated to the conversation.
export function restoreConversation(tree,lane) {
 const parent=findNode(tree,lane+'-body');
 const index=parent?.children?.findIndex(child=>child.id===lane+'-chat')??-1;
 if(index<0)return false;
 const column=parent.children[index];
 const terminal=ensureConversation(tree,lane);
 for(const key of ['size','min','max']){
  if(column[key]===undefined)delete terminal[key];else terminal[key]=column[key];
 }
 parent.children[index]=terminal;
 return true;
}

// A stack presents one surface. Keep the original terminal block addressable
// for approvals, recovery, window placement and the user's terminal preference.
export function setChatView(tree,lane,chat,terminalMode=false) {
 const parent=findNode(tree,lane+'-body');
 if(!parent)return false;
 const terminal=ensureConversation(tree,lane);
 let stack=findNode(parent,lane+'-chat-view');
 if(!chat){
  if(!stack)return false;
  for(const key of ['size','min','max']){
   if(stack[key]===undefined)delete terminal[key];else terminal[key]=stack[key];
  }
  parent.children[parent.children.indexOf(stack)]=terminal;
  return true;
 }
 const id=lane+'-rich-chat', active=terminalMode?terminal.id:id;
 const content={mod:'repo-portrait',props:{kind:'rich-chat',lane,chat}};
 if(stack){
  const rich=findNode(stack,id);
  if(rich && rich.content.props.chat===chat && stack.active===active)return false;
  if(rich)rich.content=content;
  else stack.children.unshift({id,type:'block',content});
  stack.active=active;
 }else{
  stack={id:lane+'-chat-view',type:'stack',active,children:[{id,type:'block',content},terminal]};
  for(const key of ['size','min','max']){
   if(terminal[key]!==undefined){stack[key]=terminal[key];delete terminal[key];}
  }
  parent.children[parent.children.indexOf(terminal)]=stack;
 }
 return true;
}
