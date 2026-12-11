import {div,image} from 'gpui-kit';
import {v_flex,h_flex} from 'gpui-base';
import {exec,checking,openOverlay,theme,props,terminals,shared,setShared} from 'herdr';
import {picture,cachePicture,originalPicture} from './pictures.js';

export function pictureTarget(context,lead) {
  if (!context || !lead || !['codex','claude'].includes(lead.labels?.['repo-tools.agent'])) return null;
  const terminal=lead.address.split('/').pop();
  if (!/^t[0-9a-z]+$/.test(terminal)) return null;
  return {cwd:context.cwd,on:context.on,terminal,address:lead.address,created:lead.created_ms};
}
function same(t,lead) { return lead?.address===t.address && lead?.created_ms===t.created; }
const options=t=>({cwd:t.cwd,on:t.on});
export function openPicture(t,chat,item) {
  openOverlay({mod:'repo-portrait',kind:'dialog',width:920,height:640,props:{kind:'picture',target:t,chat,item}});
}
const inlineKey=lane=>'repo.portrait.inline-pictures.'+lane;
export function inlineChat(lane,context,lead) {
  const t=pictureTarget(context,lead), saved=shared(inlineKey(lane));
  return t && saved?.identity===JSON.stringify(t) && saved.enabled!==false ? saved.chat : null;
}
export const transcriptRevision=lane=>shared(inlineKey(lane))?.revision;
function publish(lane,identity,chat,hasPictures,revision) {
  if(!lane)return;
  const key=inlineKey(lane), old=shared(key);
  const sameChat=old?.identity===identity && old.chat===chat;
  if(sameChat && old.revision===revision)return;
  const value=hasPictures || sameChat ? {identity,chat,revision,enabled:sameChat?old.enabled:true} : null;
  if(old || value)setShared(key,value);
}
export class PictureViewer {
  init(_p,cx) {
    if(checking())return;
    const {target:t,chat,item}=props();
    cx.spawn(async cx=>{
      try {
        if(!terminals().some(row=>same(t,row)))throw Error('This conversation has closed.');
        this.asset=await picture(options(t),['item',t.terminal,chat,item.ref,'large']);
      } catch(e){this.error=String(e);}
      cx.notify();
    });
  }
  render() {
    const t=theme();
    return v_flex().p(10).size_full().gap(6).bg(t.surface).text_color(t.foreground)
      .child(h_flex().items_center().gap(10)
        .child(div().flex_1().truncate().child(props()?.item?.name || 'Conversation image'))
        .child(div().id('open-original').role('button').accessibility_label(this.zoomed?'Fit to window':'Actual size').px(8).py(4).cursor_pointer().text_color(t.accent)
          .on_click((_e,cx)=>{
            if(this.opening)return;
            if(this.original){this.zoomed=!this.zoomed;cx.notify();return;}
            const {target,chat,item}=props();
            this.opening=true;this.originalError=null;cx.notify();
            cx.spawn(async cx=>{
              try{this.original=await originalPicture(options(target),target.terminal,chat,item.ref);this.zoomed=true;}
              catch(e){this.originalError=String(e);}
              finally{this.opening=false;cx.notify();}
            });
          }).child(this.opening?'Opening original…':this.zoomed?'Fit to window':'Actual size')))
      .when(!!this.originalError,e=>e.child(div().child(this.originalError)))
      .child(this.zoomed ? div().id('original-image-scroll').w_full().min_h(0).flex_1().overflow_scrollbar()
        .child(div().w(this.original.width).h(this.original.height).flex_none().child(image(this.original.asset).size_full()))
        : this.asset ? image(this.asset).w_full().min_h(0).flex_1() : div().child(this.error||'Opening image…'));
  }
}

// Reuse agent state changes. No new timer, terminal input, model call, or history-wide search.
export class AttachmentStrip {
  update(context,lead,cx,force=false) {
    const t=pictureTarget(context,lead), identity=t && JSON.stringify(t);
    if(identity!==this.identity){
      this.identity=identity;this.chat=null;this.state=null;this.items=[];this.more=[];this.error=null;this.seq=(this.seq||0)+1;
    }
    if(!t || checking())return;
    const state=lead.status?.state || lead.status || 'unknown';
    if(!force && this.state===state)return;
    this.state=state;
    // Once a turn starts it can attach another image. Refresh again when it settles.
    const seq=++this.seq, lane=props()?.lane;
    cx.spawn(async cx=>{
      try {
        const r=await exec('repo-picture',['list',t.terminal],options(t));
        if(this.seq!==seq)return;
        if(r.code)throw Error(r.stderr.trim()||'Conversation images are unavailable.');
        const {chat,items,revision}=JSON.parse(r.stdout);
        const next=await Promise.all(items.slice(0,3).map(async item=>{
          let asset;try{if(item.preview)asset=await cachePicture(item.preview);}catch{}
          return {ref:item.ref,name:item.name,asset};
        }));
        if(this.seq!==seq)return;
        publish(lane,identity,chat,items.length>0,revision);
        this.items=next;this.chat=chat;this.more=items.slice(3);this.error=null;
      }catch(e){if(this.seq!==seq)return;this.error=String(e);this.items=[];this.more=[];}
      cx.notify();
    });
  }
  render(context,lead,cx) {
    this.update(context,lead,cx);
    const t=pictureTarget(context,lead), palette=theme();
    if(!t || !this.items?.length)return div();
    return h_flex().gap(3).items_center().children(this.items.map((item,i)=>
      div().id('attached-image-'+i).w(40).h(27).rounded(3).overflow_hidden().cursor_pointer()
        .tooltip('Open '+item.name).role('button').accessibility_label('Open '+item.name)
        .on_click(()=>openPicture(t,this.chat,item))
        .child(item.asset?image(item.asset).size_full():div().text_color(palette.accent).child('Image'))));
  }
  menu(context,lead,cx) {
    const t=pictureTarget(context,lead),color=theme();
    this.update(context,lead,cx);
    if(!t)return div();
    const items=[...(this.items||[]),...(this.more||[])];
    return v_flex().gap(2)
      .when(!!this.chat,e=>e.child(
        div().id('toggle-inline-pictures').px(8).py(6).cursor_pointer().on_click(()=>{
          const key=inlineKey(props()?.lane), enabled=!inlineChat(props()?.lane,context,lead);
          setShared(key,{...shared(key),identity:JSON.stringify(t),chat:this.chat,enabled});
        }).child(inlineChat(props()?.lane,context,lead)?'Use full terminal':'Show messages with pictures')))
      .child(div().id('refresh-images').px(8).py(6).cursor_pointer().text_color(color.accent)
        .on_click((_e,cx)=>this.update(context,lead,cx,true)).child('Refresh conversation images'))
      .children(items.map((item,i)=>div().id('open-image-'+i).px(8).py(4).truncate().cursor_pointer()
        .on_click(()=>openPicture(t,this.chat,item)).child(item.name)))
      .when(!items.length,e=>e.child(div().px(8).text_size(11).text_color(color.muted).child(this.error||'No recent images')));
  }
}
