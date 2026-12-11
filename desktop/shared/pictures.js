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

// A fit-to-window thumbnail can lose fine detail. Transfer the verified source
// in bounded chunks for a scrollable 1:1 view, including distant SSH hosts.
export async function originalPicture(options, args, expectedDigest) {
  let data, digest, name, width, height;
  const dir=appHome()+'/'+folder;
  await (setup ||= cacheDir(dir).catch(e=>{setup=null;throw e;}));
  for (let offset=0; ; ) {
    const r=await exec('repo-picture',[...args,String(offset)],options);
    if(r.code)throw Error(r.stderr.trim()||'Could not open the original image');
    const part=JSON.parse(r.stdout);
    if(!/^[a-f0-9]{64}$/.test(part.digest) || !['png','jpeg','gif','webp','heic','heif','tiff','bmp'].includes(part.format)
        || !Number.isInteger(part.size) || part.size<1 || part.size>16*1024*1024)throw Error('Invalid image');
    if(expectedDigest && part.digest!==expectedDigest)throw Error('This picture changed. Reopen it from the conversation.');
    if(!data){
      width=part.width;height=part.height;
      if(!Number.isInteger(width)||!Number.isInteger(height)||Math.min(width,height)<1||width*height>50000000)throw Error('Invalid image dimensions');
      digest=part.digest;
      const existing=(await fs.readdir(dir)).find(f=>/^\d{13}-original-/.test(f) && f.endsWith('-'+digest+'.'+part.format));
      if(existing && (await fs.readFile(dir+'/'+existing)).length===part.size)return {asset:folder+'/'+existing,width,height};
      name=Date.now()+'-original-'+digest+'.'+part.format;
      data=new Uint8Array(part.size);
    }
    const chunk=bytes(part.data);
    if(digest!==part.digest || part.size!==data.length || chunk.length!==Math.min(1024*1024,data.length-offset))
      throw Error('The image changed while opening. Try again.');
    data.set(chunk,offset);
    offset+=chunk.length;
    if(offset===data.length)break;
  }
  const files=(await fs.readdir(dir)).filter(f=>/^\d{13}-original-[a-f0-9]{64}\.[a-z]+$/.test(f)).sort();
  await fs.writeFile(dir+'/'+name,data);
  for(const old of files.slice(0,Math.max(0,files.length-3)))try{await fs.unlink(dir+'/'+old);}catch{}
  return {asset:folder+'/'+name,width,height};
}
