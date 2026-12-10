import {appHome,checking,exec,layout,terminals,closeOverlay,notify} from 'herdr';
import {laneIds} from './stream-tree.js';
import {machineOf} from './scope.js';
import {showConversation,showInWindow} from './navigation.js';

export const mobileRequests = rows => rows.flatMap(row => {
  const l = row.labels || {}, token = l['bollard.mobile-open'];
  if (row.state !== 'live' || row.parent || (row.created_ms != null && String(row.created_ms) !== token?.split(':')[0]) || !l['repo-tools.checkout'] || !l['repo-tools.stream'] ||
      !['studio','work'].includes(l['repo-tools.role']) || !/^\d+:[\da-f-]{36}$/i.test(token || '')) return [];
  return [{address:row.address, token, name:l['repo-tools.stream'], role:l['repo-tools.role']}];
});

async function bridge(action, request={}) {
  const r=await exec('python3',[appHome()+'/helpers/window.py',action,'--source',appHome(),'--context',JSON.stringify(request)]);
  if(r.code) throw Error(r.stderr || 'Desktop stream sync is unavailable.');
  return JSON.parse(r.stdout);
}
export async function publishViews(manager, displayed) {
  if(checking() || manager.publishing) return;
  const key=JSON.stringify(displayed);
  if(manager.lastPublishKey===key && Date.now()<manager.nextPublish){if(manager.publishError)throw manager.publishError;return;}
  manager.lastPublishKey=key;
  manager.publishing=true;
  try {
    await bridge('publish-views');
    manager.publishError=null;
  } catch(error) {
    manager.publishError=error;throw error;
  } finally {
    manager.nextPublish=Date.now()+60000;
    manager.publishing=false;
  }
}
export async function placeMobile(request, choice, target, overlay) {
  const current=()=>terminals().find(r=>r.address===request.address && mobileRequests([r])[0]?.token===request.token);
  if(!current()) throw Error('This request has already been handled.');
  if(choice==='dismiss'){await bridge('dismiss-view',request);closeOverlay(overlay);return;}
  const ack=await bridge('claim-view',request);
  if(ack.place){
    const row=current();
    if(!row)throw Error('The requested conversation is no longer available.');
    const on=machineOf(row.address), lane=laneIds(layout())[0];
    if(choice==='window') await showInWindow(row,on,lane,{exactTerminal:true});
    else showConversation(row,on,lane,{exactTerminal:true,placement:{axis:choice,target}});
    // The publisher clears the request when it observes the placed lane.
  } else notify({title:'Stream already open',body:request.name,level:'info'});
  closeOverlay(overlay);
}
