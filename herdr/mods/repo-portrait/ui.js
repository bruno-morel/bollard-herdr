import {div,svg} from 'gpui-kit';
import {h_flex} from 'gpui-base';
import {theme,shared,setShared,props,run,settings} from 'herdr';
export const INFO='repo.portrait.info';
function buttonColors(tone) {
 if (tone === 'ready') return {ink:settings().dark ? '#5cdbb0' : '#176b51', fill:'#16836625', border:'#16836670'};
 if (tone === 'attention') return {ink:'#9b6610', fill:'#bd851525', border:'#bd851555'};
 if (tone === 'error') return {ink:'#be4148', fill:'#be414825', border:'#be414870'};
 return null;
}
export function button(id,label,fn,{icon,selected=false,strong=false,compact=false,dropdown=false,tone=null}={}){const t=theme(), colors=buttonColors(tone);
 return h_flex().id(id).gap(5).px(compact?6:8).py(strong?9:6).flex_none().items_center().rounded(6).bg(strong?t.solid:selected?t.selected:t.chrome).text_color(strong?t.solid_foreground:selected?t.foreground:t.muted).text_size(strong?13:12).cursor_pointer().hover(s=>s.bg(strong?t.solid:t.hover).opacity(.9)).tooltip(label).accessibility_label(label).on_click(fn)
 .when(dropdown,e=>e.border_1().border_color(t.border).bg(t.background)).when(!!icon,e=>e.child(svg('mods/repo-portrait/icons/'+icon+'.svg').size(15))).when(!compact,e=>e.child(label)).when(dropdown,e=>e.child(div().text_size(10).child('▾')))
 .when(!!colors,e=>e.bg(colors.fill).text_color(colors.ink).border_1().border_color(colors.border))
 .when(tone==='attention',e=>e.child(div().size(6).rounded(3).bg('#d8a116').loop('opacity',{from:.3,to:1,period:1500})));
}
export function view(lane,name){setShared('repo.portrait.views',{...(shared('repo.portrait.views')||{}),[lane]:name});run(name?'layout.show':'layout.hide',{id:lane+'-views'});if(name)run('layout.select',{stack:lane+'-views',child:lane+'-'+name});}
export function info(lane,name){setShared(INFO,{...(shared(INFO)||{}),[lane]:name});run(name?'layout.show':'layout.hide',{id:lane+'-info'});}
export function caption(s){return div().text_size(11).text_color(theme().muted).child(s);}

export function toolColors(){return settings().dark?{background:'#2c2a30',border:'#47424b'}:{background:'#f3f1f3',border:'#ddd8df'};}
