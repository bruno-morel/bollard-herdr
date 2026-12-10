// GPUI draws local assets. Keep bounded, private, content-addressed previews per app home.
import * as fs from 'fs/promises';
import {appHome,exec} from 'herdr';
const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
function bytes(data) {
  if (!data || data.length>4194304 || data.length%4 || !/^[A-Za-z0-9+/]+={0,2}$/.test(data)) throw Error('Invalid image preview');
  const n = data.length*3/4-(data.endsWith('==')?2:data.endsWith('=')?1:0), out = new Uint8Array(n);
  let bits=0, count=0, index=0;
  for(let i=0;i<data.length&&data[i]!=='=';i++){bits=(bits<<6)|alphabet.indexOf(data[i]);count+=6;if(count>=8){count-=8;out[index++]=(bits>>count)&255;}}
  return out;
}
const folder = 'data/bollard-previews';
let setup;
async function cacheDir(dir) {
  await fs.mkdir(dir,{recursive:true});
  const result = await exec('/bin/chmod',['700',dir]);
  if(result.code)throw Error('Cannot secure the image preview folder');
}
export async function picture(options,args) {
  const r=await exec('repo-picture',args,options);
  if(r.code)throw Error(r.stderr.trim()||'Could not open image');
  return cachePicture(JSON.parse(r.stdout));
}
export async function cachePicture({digest,data}) {
  if(!/^[a-f0-9]{64}$/.test(digest))throw Error('Invalid image identity');
  const dir=appHome()+'/'+folder;
  await (setup ||= cacheDir(dir).catch(e=>{setup=null;throw e;}));
  const files=(await fs.readdir(dir)).filter(f=>/^\d{13}-[a-f0-9]{64}\.jpg$/.test(f)).sort();
  let name=files.find(f=>f.endsWith(digest+'.jpg'));
  if(!name){
    name=Date.now()+'-'+digest+'.jpg';
    await fs.writeFile(dir+'/'+name,bytes(data));
    for(const old of files.slice(0,Math.max(0,files.length-31)))try{await fs.unlink(dir+'/'+old);}catch{}
  }
  return folder+'/'+name;
}
