import {layout, terminals, shared, notify, exec, openOverlay} from 'herdr';
import {findNode, laneIds} from './stream-tree.js';
import {KEY, machineOf, requestFile} from './scope.js';
import {terminalPath,picturePath} from './conversation-links.js';

export async function handleLink({link,source}) {
  if (link.kind !== 'file') return 'pass';
  const tree = layout(), pins = shared(KEY) || {};
  const ids = laneIds(tree).filter(id => ['-conversation','-questions'].some(s =>
    findNode(tree,id+s)?.content?.terminal === source.terminal));
  if (!ids.length) return 'pass';
  const row = terminals().find(t => t.address === source.terminal && t.state === 'live');
  const context = pins[ids[0]] || findNode(tree,ids[0]+'-header')?.content?.props?.context;
  const path = context && terminalPath(link, context.cwd, source.cwd || row?.cwd || context.cwd);
  const owned = ids.length === 1 && row && context?.on === machineOf(row.address) &&
    (row.labels?.['repo-tools.checkout'] || row.cwd) === context.cwd;
  if (owned && path && picturePath(path)) {
    openOverlay({mod:'repo-portrait',kind:'dialog',width:920,height:640,props:{
      kind:'picture',target:{cwd:context.cwd,on:context.on,address:row.address,created:row.created_ms},
      item:{name:path.split('/').pop(),path}
    }});
  } else if (owned && path) {
    requestFile(context,path,ids[0]);
  } else if (owned && /\/heeler\.[a-z0-9]{8}\/stage-[a-f0-9-]+\/image\.(png|jpe?g|heic|webp)$/i.test(link.path || link.raw)) {
    try {
      const terminal=row.address.split('/').pop(), target={...context,terminal,address:row.address,created:row.created_ms};
      const r=await exec('repo-picture',['attached-path',terminal,link.path||link.raw],{cwd:context.cwd,on:context.on});
      if(r.code)throw Error(r.stderr.trim() || 'Attachment unavailable');
      const {chat,item}=JSON.parse(r.stdout);
      openOverlay({mod:'repo-portrait',kind:'dialog',width:920,height:640,props:{kind:'picture',target,chat,item}});
    } catch(e) { notify({title:'Cannot open attachment',body:String(e),level:'warning'}); }
  } else {
    notify({title:'Cannot open this file in the stream',body:'Select a file inside the worktree of the clicked terminal.',level:'warning'});
  }
  return 'handled';
}
