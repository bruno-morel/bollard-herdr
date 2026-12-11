import {div,image} from 'gpui-kit';
import {v_flex,ScrollHandle} from 'gpui-base';
import {props,theme,checking,exec,terminals} from 'herdr';
import {laneConfig,leadFor} from './scope.js';
import {pictureTarget,openPicture,inlineChat,transcriptRevision} from './attachments.js';
import {picture} from './pictures.js';

export function messageRow(row,assets,onOpen) {
  const t=theme();
  return v_flex().id('message-'+row.id).flex_none().w_full().gap(3).px(10).py(5)
    .child(div().text_size(11).font_semibold().text_color(t.muted).child(row.role))
    .children(row.blocks.map((block,i)=>{
      if(block.text!==undefined)return div().w_full().text_size(13).child(block.text);
      const asset=assets.get(block.ref);
      return div().id('message-picture-'+row.id+'-'+i).w_full().max_w(300).h(136)
        .cursor_pointer().role('button').accessibility_label('Open '+block.name).tooltip('Open '+block.name)
        .on_click(()=>onOpen(block)).child(asset?image(asset).size_full():div().child(block.name));
    }));
}

export default class Transcript {
  init() {
    this.rows=[];this.assets=new Map();this.scroll=ScrollHandle.new();
    this.generation=0;this.key=null;
  }
  session(){
    const {lane,chat}=props(), context=laneConfig(lane), lead=leadFor(terminals(),context);
    const target=pictureTarget(context,lead);
    if(!target || chat!==inlineChat(lane,context,lead))return null;
    return {target,chat,key:JSON.stringify([target,chat]),revision:transcriptRevision(lane)};
  }
  load(session,cx,before=null) {
    const {target,chat,key}=session, seq=++this.generation;
    const current=()=>this.generation===seq && this.session()?.key===key;
    const options={cwd:target.cwd,on:target.on};
    this.error=null;this.loading=true;
    cx.spawn(async cx=>{
      try{
        const args=['messages',target.terminal,chat];
        if(before)args.push(before);
        const r=await exec('repo-picture',args,options);
        if(!current())return;
        if(r.code)throw Error(r.stderr.trim()||'Could not read this conversation.');
        const page=JSON.parse(r.stdout);
        const follow=!this.rows.length || this.scroll.offset().y+this.scroll.viewport_size().height>=this.scroll.content_size().height-6;
        if(before){
          this.rows=[...page.rows,...this.rows];this.before=page.before;
          this.scroll.scroll_to_item(page.rows.length+(this.before?1:0));
        }else{
          const start=this.rows.findIndex(row=>row.id===page.rows[0]?.id);
          if(start<0){this.rows=page.rows;this.before=page.before;}
          else this.rows=[...this.rows.slice(0,start),...page.rows];
          if(follow)this.scroll.scroll_to_item(this.rows.length+(this.before?1:0));
        }
        this.loading=false;cx.notify();
        for(const row of page.rows){
          for(const block of row.blocks){
            if(!block.ref || this.assets.has(block.ref))continue;
            if(!current())return;
            try{
              const asset=await picture(options,['item',target.terminal,chat,block.ref,'inline']);
              if(!current())return;
              this.assets.set(block.ref,asset);cx.notify();
            }catch{/* The filename remains a clickable fallback. */}
          }
        }
      }catch(e){
        if(!current())return;
        this.error=String(e);this.loading=false;cx.notify();
      }
    });
  }
  render(cx) {
    const t=theme(), session=this.session();
    if(!session || checking())return div();
    if(this.key!==session.key){
      this.key=session.key;this.rows=[];this.assets=new Map();this.revision=null;this.before=null;
    }
    if(this.revision!==session.revision || this.initialKey!==session.key){
      this.initialKey=session.key;this.revision=session.revision;this.load(session,cx);
    }
    const action=(id,label,fn)=>div().id(id).px(10).py(4).text_size(12).text_color(t.accent)
      .cursor_pointer().on_click((_e,cx)=>fn(cx)).child(label);
    return v_flex().size_full().min_h(0).bg(t.background).text_color(t.foreground)
      .when(!!this.error,e=>e.child(action('retry-transcript',this.error+' · Retry',cx=>this.load(session,cx))))
      .when(this.loading&&!this.rows.length,e=>e.child(div().px(10).child('Reading conversation…')))
      .child(v_flex().id('message-history').flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.scroll)
        .when(!!this.before,e=>e.child(action('older-messages','Earlier messages',cx=>{
          if(!this.loading)this.load(session,cx,this.before);
        })))
        .children(this.rows.map(row=>messageRow(row,this.assets,block=>openPicture(session.target,session.chat,block))))
        .child(div().h(1).flex_none()));
  }
}
