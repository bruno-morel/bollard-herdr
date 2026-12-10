import { props, shared, setShared, terminals } from 'herdr';
export const KEY='repo.portrait.lanes';
export const VIEWS='repo.portrait.views';
export function laneConfig(lane=props()?.lane){return (shared(KEY)||{})[lane]||props()?.context||null;}
export function machineOf(address){return address.includes('/')?address.slice(0,address.lastIndexOf('/')):null;}
export function matching(all,c){return c?all.filter(t=>t.state==='live'&&machineOf(t.address)===c.on&&(t.labels?.['repo-tools.checkout']||t.cwd)===c.cwd):[];}
export function leadFor(all,c){if(c?.exactTerminal)return matching(all,c).find(t=>t.address===c.terminal)||null;const rows=matching(all,c).filter(t=>t.labels?.['repo-tools.role']===c.role);return rows.find(t=>t.address===c.terminal)||rows[0]||null;}
export function scopedLocation(){const c=laneConfig();return c?{...c,key:JSON.stringify([c.on,c.cwd])}:null;}
const FILE_REQUESTS='repo.portrait.file-requests';
export function requestFile(context,path,lane=props()?.lane){
 if(!lane||!context?.cwd)throw new Error('Select a stream before opening a file.');
 if(typeof path!=='string'||!path||path.startsWith('/')||path.split('/').includes('..')||path.includes('\0'))throw new Error('Use a repository-relative file path.');
 const time=Date.now(),id=time.toString(36)+'-'+Math.random().toString(36).slice(2);
 const request={local:true,on:context.on,root:context.cwd,path,time,key:'ui:'+id};
 setShared(FILE_REQUESTS,{...(shared(FILE_REQUESTS)||{}),[lane]:request});
 setShared(VIEWS,{...(shared(VIEWS)||{}),[lane]:/\.(md|markdown|mdown|mkd|txt|docx|odt|pdf)$/i.test(path)?'read':'files'});
 return request;
}
export function scopedRequest(){
 const c=laneConfig();if(!c)return null;
 const local=(shared(FILE_REQUESTS)||{})[props()?.lane];
 const all=terminals(),lead=leadFor(all,c);
 const requests=(lead?[lead]:[]).map(t=>{try{
  const r=JSON.parse(t.labels?.['repo-read.request']||'{}');
  if(r.v!==1||!/^[a-f0-9]{24}$/.test(r.id)||r.root!==c.cwd||typeof r.path!=='string'||r.path.startsWith('/')||r.path.split('/').includes('..')||r.path.includes('\0')||!Number.isFinite(r.time))return null;
  return {...r,address:t.address,key:t.address+':'+r.id};
 }catch{return null;}}).filter(Boolean);
 if(local?.local&&local.root===c.cwd&&local.on===c.on)requests.push(local);
 return requests.sort((a,b)=>b.time-a.time)[0]||null;
}
