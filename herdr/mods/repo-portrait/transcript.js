import {div,image} from 'gpui-kit';
import {v_flex,h_flex,TextView,Textarea,TextareaState,ScrollHandle} from 'gpui-base';
import {props,theme,checking,exec,terminals,layout,window as appWindow} from 'herdr';
import {laneConfig,leadFor,requestFile} from './scope.js';
import {findNode} from './stream-tree.js';
import {pictureTarget,openPicture,richSession,chooseTerminal} from './attachments.js';
import {documentLink,picturePath} from './conversation-links.js';
import {picture} from './pictures.js';

function action(id,label,onClick) {
  return div().id(id).role('button').accessibility_label(label).cursor_pointer()
    .px(9).py(5).text_size(12).text_color(theme().accent).on_click(onClick).child(label);
}
function messageRow(row,assets,open,link) {
  const t=theme();
  return v_flex().id('message-'+row.id).flex_none().w_full().min_w(0).gap(3).px(12).py(4)
    .child(div().text_size(11).font_semibold().text_color(t.muted).child(row.role))
    .children(row.blocks.map((block,i)=>{
      const id='message-'+row.id+'-'+i;
      if(block.text!==undefined)return TextView.markdown(id,block.text).raw_html(false)
        .selectable(true).scrollable(false).on_link_click(link).w_full().text_size(13);
      const asset=assets.get(block.ref);
      return div().id(id).role('button').accessibility_label('Open '+block.name)
        .w_full().max_w(360).h(140).cursor_pointer().tooltip('Open '+block.name)
        .on_click(()=>open(block)).child(asset?image(asset).size_full():div().child(block.name));
    }));
}

export default class RichConversation {
  init() {
    this.rows=[];this.assets=new Map();this.drafts=new Map();this.scroll=ScrollHandle.new();
    this.input=TextareaState.new({placeholder:'Message agent…',rows:1});
    this.input.set_auto_grow(1,5);
    this.input.on('submit',(_event,cx)=>this.send(cx));
  }
  session() {
    const {lane,chat}=props(), context=laneConfig(lane), lead=leadFor(terminals(),context);
    const target=pictureTarget(context,lead), session=richSession(lane,context,lead);
    if(!target || session?.chat!==chat)return null;
    return {target,context,chat,lane,key:JSON.stringify([target,chat]),revision:session.revision,session};
  }
  active(s) {
    return !this.closed && this.key===s.key && this.session()?.key===s.key;
  }
  visible(s) {
    return !!appWindow()?.visible && findNode(layout(),s.lane+'-chat-view')?.active===s.lane+'-rich-chat';
  }
  load(s,cx,before=null) {
    if(this.loading){if(!before)this.needsRefresh=true;return;}
    this.loading=true;this.error=null;
    const options={cwd:s.target.cwd,on:s.target.on};
    cx.spawn(async cx=>{
      try{
        const args=['messages',s.target.terminal,s.chat];
        if(before)args.push(before);
        const r=await exec('repo-picture',args,options);
        if(!this.active(s))return;
        if(r.code)throw Error(r.stderr.trim()||'Could not read the conversation.');
        const page=JSON.parse(r.stdout);
        if(before){
          this.rows=[...page.rows,...this.rows];this.before=page.before;
          this.scroll.scroll_to_item(page.rows.length+(this.before?1:0));
        }else{
          const follow=!this.rows.length || this.scroll.offset().y+this.scroll.viewport_size().height>=this.scroll.content_size().height-6;
          const start=this.rows.findIndex(row=>row.id===page.rows[0]?.id);
          if(start<0){this.rows=page.rows;this.before=page.before;}
          else this.rows=[...this.rows.slice(0,start),...page.rows];
          this.revision=page.revision;
          if(follow)this.scroll.scroll_to_item(this.rows.length+(this.before?1:0));
        }
        cx.notify();
        for(const row of page.rows){
          for(const block of row.blocks){
            if(!block.ref || this.assets.has(block.ref))continue;
            if(!this.active(s))return;
            try{
              const asset=await picture(options,['item',s.target.terminal,s.chat,block.ref,'inline']);
              if(!this.active(s))return;
              this.assets.set(block.ref,asset);cx.notify();
            }catch{/* A missing image keeps its clickable filename. */}
          }
        }
      }catch(error){if(this.active(s))this.error=String(error);}
      finally{
        if(this.active(s)){
          this.loading=false;
          if(this.needsRefresh){this.needsRefresh=false;this.load(s,cx);}
          cx.notify();
        }
      }
    });
  }
  watch(s,cx) {
    if(this.watching || this.watchUnavailable || this.loading || this.error || !this.revision || !this.visible(s))return;
    this.watching=true;
    cx.spawn(async cx=>{
      try{
        const r=await exec('repo-picture',['watch',s.target.terminal,s.chat,this.revision],
          {cwd:s.target.cwd,on:s.target.on,timeout:55000});
        if(!this.active(s))return;
        if(r.code)throw Error();
        const result=JSON.parse(r.stdout);
        this.watchUnavailable=!result.watch;
        if(result.changed && this.visible(s))this.load(s,cx);
      }catch{if(this.active(s))this.watchUnavailable=true;}
      finally{if(this.active(s)){this.watching=false;cx.notify();}}
    });
  }
  send(cx) {
    const s=this.session(),text=this.input.value();
    if(!s || !this.active(s) || this.sending || !text.trim())return;
    this.sending=true;this.sendError=null;cx.notify();
    cx.spawn(async cx=>{
      try{
        const r=await exec('repo-chat',[s.target.terminal,String(s.target.created),s.chat,text],
          {cwd:s.target.cwd,on:s.target.on});
        if(r.code)throw Error(r.stderr.trim()||'Check the conversation before sending again.');
        if(this.active(s)){
          if(this.input.value()===text)this.input.set_value('');
          this.load(s,cx);
        }else if(this.drafts.get(s.key)===text)this.drafts.delete(s.key);
      }catch(error){if(this.active(s))this.sendError=String(error);}
      finally{if(this.active(s)){this.sending=false;cx.notify();}}
    });
  }
  render(cx) {
    const s=this.session(), t=theme();
    if(!s || checking())return div();
    if(this.key!==s.key){
      if(this.key)this.drafts.set(this.key,this.input.value());
      this.input.set_value(this.drafts.get(s.key)||'');
      this.key=s.key;this.rows=[];this.assets=new Map();this.before=null;this.revision=null;
      this.loading=false;this.needsRefresh=false;this.watching=false;this.watchUnavailable=false;
      this.sending=false;this.sendError=null;this.visibleLast=false;this.seen=null;
    }
    const visible=this.visible(s);
    if(visible && (!this.visibleLast || this.seen!==s.revision)){
      this.seen=s.revision;this.watchUnavailable=false;this.load(s,cx);
    }
    this.visibleLast=visible;
    this.watch(s,cx);
    const open=block=>openPicture(s.target,s.chat,block);
    const link=(url,cx)=>{
      const target=documentLink(url,s.context.cwd,'');
      if(target.url)cx.open_url(target.url);
      else if(picturePath(target.path))open({name:target.path.split('/').pop(),path:target.path});
      else if(target.path)requestFile(s.context,target.path,s.lane);
    };
    return v_flex().size_full().min_h(0).min_w(0).bg(t.background).text_color(t.foreground)
      .child(v_flex().id('message-history').flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.scroll)
        .when(!!this.before,e=>e.child(action('older','Earlier messages',(_event,cx)=>this.load(s,cx,this.before))))
        .children(this.rows.map(row=>messageRow(row,this.assets,open,link)))
        .child(div().h(1).flex_none()))
      .when(!!this.error,e=>e.child(action('retry',this.error+' · Retry',(_event,cx)=>this.load(s,cx))))
      .when(!!this.sendError,e=>e.child(div().px(10).text_size(12).text_color(t.blocked).child(this.sendError)))
      .child(h_flex().flex_none().items_center().gap(4).p(5).border_t(1).border_color(t.border)
        .child(Textarea.new(this.input).flex_1().min_w(0).px(8).bg(t.surface).rounded(5))
        .child(action('send',this.sending?'Sending…':'Send',(_event,cx)=>this.send(cx)))
        .child(action('terminal','Terminal controls',()=>chooseTerminal(s.lane,s.session,true))));
  }
  close(){this.closed=true;this.input.release();this.scroll.release();}
}
