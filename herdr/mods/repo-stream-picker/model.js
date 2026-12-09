export const machineOf=a=>a.includes('/')?a.slice(0,a.lastIndexOf('/')):null;
export const slug=s=>String(s||'').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'');
// Reboot recovery keeps the role labels even when only the original login shell remains.
const loginShellOnly=t=>{
 const args=t.argv||[], fg=t.foreground, shell=args[0]?.split('/').pop();
 if(t.status||t.report?.state||args.length!==2||args[1]!=='-l'||!['zsh','bash','sh'].includes(shell))return false;
 if(fg?.pid && t.pid)return fg.pid===t.pid && fg.name===shell;
 return t.program?.shell===true || t.agent===shell;
};
export const running=(all,target=null)=>all.filter(t=>t.state==='live'&&!loginShellOnly(t)&&(['studio','work'].includes(t.labels?.['repo-tools.role'])||t.address===target)&&(t.labels?.['repo-tools.stream']||t.address===target));
export function sourceForTree(t){return t.stream&&!t.primary?{source:'tree',stream:t.stream,folder:t.folder,checkout:t.path,ref:null}:{source:'new',stream:'',folder:'',ref:t.branch?'refs/heads/'+t.branch:null,checkout:null};}
export function sourceForRef(r){return {source:r.stream?'recover':'new',stream:r.stream||slug(r.branch.split('/').pop()),folder:r.stream||slug(r.branch.split('/').pop()),ref:r.ref,checkout:null};}
export function pairedNames(state,field,value){
 const next={...state,[field]:value,[field+'Edited']:true};
 const other=field==='stream'?'folder':'stream';if(!state[other+'Edited'])next[other]=value;
 return next;
}
export function defaultNames(){return {stream:'',folder:'',streamEdited:false,folderEdited:false};}

// Display metadata is optional for native child agents. Never mutate core labels.
export function conversationDetails(row, context={}) {
 context=context||{};
 const labels=row?.labels||{};
 return {role:labels['repo-tools.role'] || (row?.parent ? 'helper' : context.role) || 'agent',
 stream:labels['repo-tools.stream'] || context.stream || row?.name || row?.title || row?.address || 'Conversation',
 agent:labels['repo-tools.agent'] || row?.status?.app || row?.agent || 'Agent',
 cwd:labels['repo-tools.checkout'] || row?.cwd || context.cwd || ''};
}
