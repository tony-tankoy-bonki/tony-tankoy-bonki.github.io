'use strict';
const $ = id => document.getElementById(id);
const art = {
  globe:'<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
  diagonal:'<path d="M5 19 19 5M6 5h13v13"/>',
  send:'<path d="M21 3 3 10l8 3 3 8 7-18Zm0 0L11 13"/>',
  sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
  feed:'<path d="M3 10 12 3l9 7v9a2 2 0 0 1-2 2h-4v-7H9v7H5a2 2 0 0 1-2-2Z"/>',
  back:'<path d="m15 5-7 7 7 7"/>',
  arrow:'<path d="m9 5 7 7-7 7"/>',
  close:'<path d="M6 6l12 12M6 18 18 6"/>',
  up:'<path d="M12 19V5m-6 6 6-6 6 6"/>',
  heart:'<path d="M20 5c-2-2-6-2-8 1-2-3-6-3-8-1-3 3-2 7 1 10l7 6 7-6c3-3 4-7 1-10Z"/>',
  save:'<path d="M5 21V4a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v17l-7-5Z"/>',
  reset:'<path d="M4 10a8 8 0 1 1 1 7M4 4v6h6"/>',
  link:'<path d="m10 13 4-4M7 11 5 13a4 4 0 1 0 6 6l2-2m4-4 2-2a4 4 0 1 0-6-6l-2 2"/>',
  list:'<path d="M4 5h16M4 12h16M4 19h16"/>',
  search:'<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>',
  signal:'<path d="M2 14v2m4-5v5m4-8v8m4-11v11M20 9q6-6 12 0m-10 3q4-4 8 0m-5 3q1-1 2 0" stroke-width="2.6"/><rect x="38" y="6" width="18" height="10" rx="3"/><rect x="40" y="8" width="14" height="6" rx="1" fill="currentColor" stroke="none"/><path d="M58 10v2"/>'
};
function icon(name) {
  return '<svg aria-hidden="true" viewBox="0 0 '+(name==='signal'?60:24)+' 24">'+art[name]+'</svg>';
}
document.querySelectorAll('[data-icon]').forEach(el => {el.innerHTML = icon(el.dataset.icon);});
const people = [
  {name:'Priya Lake', photo:'hills', start:'walk', intro:'yes', last:'gate', caption:'sunday', choices:['ten','biscuit']},
  {name:'Theo Marsh', photo:'beach', start:'light', intro:'sea', last:'early', caption:'sea', choices:['tide']},
  {name:'Sami Cove', photo:'dog', start:'biscuit', intro:'leash', last:'came', caption:'came', choices:['paws']}
];
const sections = [['messages','send','meet'],['feed','feed','browse'],['Supporter','heart','extras']];
const styles = ['classic','indigo','night'];
const requested = new URLSearchParams(location.search).get('lang');
const preferred = navigator.language.toLowerCase().split('-')[0];
let lang = languages.includes(requested) ? requested : languages.find(l=>l.startsWith(preferred)) || 'en';
const t = key => phrases[key]?.split('|')[languages.indexOf(lang)] || key;
let dark = matchMedia('(prefers-color-scheme: dark)').matches;
let page, who, chat, saved, likes, choice, drafts, feedTop, noticeTimer, opener;
function reset() {
  page='chat'; who=0; choice=0; feedTop=0;
  chat=people.map(()=>[]); drafts=people.map(()=>'');
  saved=new Set(); likes=new Set();
}
function avatar(i) {return '<span aria-hidden="true" class="avatar person'+i+'"></span>';}
function photo(i) {
  return '<span role="img" aria-label="'+t(people[i].photo)+'" class="photo '+people[i].photo+'"></span>';
}
function button(action, label, content, cls='') {
  return '<button type="button" class="'+cls+'" data-do="'+action+'" aria-label="'+label+'">'+content+'</button>';
}
function tell(text) {
  clearTimeout(noticeTimer);
  $('notice').textContent=text;
  noticeTimer=setTimeout(()=>{$('notice').textContent='';},2500);
}
function palette() {
  document.documentElement.dataset.mode=dark?'dark':'light';
  $('theme').setAttribute('aria-label',t('dark'));
  $('theme').setAttribute('aria-pressed',String(dark));
  $('theme').innerHTML=dark?icon('sun'):'<img src="../brand/moon.png" alt="">';
}
function localize() {
  document.documentElement.lang=lang;
  $('lang').value=lang;
  $('lang').setAttribute('aria-label',t('language'));
  document.querySelectorAll('[data-copy]').forEach(el=>{el.textContent=t(el.dataset.copy);});
  document.querySelector('.brand').href=lang==='en'?'../':'../'+lang+'/';
  document.title=t('pageTitle');
  palette();
}
function navigation() {
  const section=page==='chat' || page==='inbox' ? 'messages' : page;
  for (const id of ['tour','tabs']) {
    $(id).innerHTML=sections.map(([key,symbol,hint])=>{
      const active=key===section;
      const title=t(key);
      const content=id==='tour'
        ? '<span class="tile">'+icon(symbol)+'</span><span><b>'+title+'</b><small>'+t(hint)+'</small></span>'+icon('arrow')
        : icon(symbol)+'<span>'+title+'</span>';
      const dest=key==='messages'?(id==='tabs'?'inbox':'chat'):key;
      return '<button data-do="'+dest+'"'+(active?' aria-current="page"':'')+'>'+content+'</button>';
    }).join('');
  }
}
function inbox() {
  $('screen').innerHTML='<div class="scroll"><h2>'+t('messages')+'</h2>'+
    '<label class="find">'+icon('search')+'<input type="search" autocomplete="off" aria-label="'+t('search')+'" placeholder="'+t('search')+'"></label>'+
    '<div id="rows"></div><p id="empty" hidden>'+t('empty')+'</p></div>';
  people.forEach((p,i)=>{
    const row=document.createElement('button');
    row.className='row';row.dataset.do='chat-'+i;
    row.innerHTML=avatar(i)+'<span><b>'+p.name+'</b><small></small></span>'+icon('arrow');
    const last=chat[i].at(-1);
    row.querySelector('small').textContent=last?(last.text || t(last.key)):t(p.last);
    $('rows').append(row);
  });
  document.querySelector('.find input').oninput=e=>{
    const term=e.target.value.toLowerCase().trim();
    [...$('rows').children].forEach((el,i)=>{el.hidden=!people[i].name.toLowerCase().includes(term);});
    $('empty').hidden=!!$('rows').querySelector('button:not([hidden])');
  };
}
function conversation() {
  const p=people[who];
  $('screen').innerHTML='<div class="thread">'+button('inbox',t('messages'),icon('back'))+
    avatar(who)+'<div><b>'+p.name+'</b><small>'+t('sample')+'</small></div></div>'+
    '<div class="scroll bubbles" id="log" role="log" aria-label="'+t('sample')+'"><small>'+t('today')+'</small></div>'+
    '<div class="reply"><div id="choices"></div><div class="compose"><input id="draft" type="text" maxlength="280" autocomplete="off" spellcheck="false" aria-label="'+t('reply')+'" placeholder="'+t('reply')+'">'+
    button('add',t('add'),icon('up'))+'</div></div>';
  function bubble(m) {
    const el=document.createElement('div');
    el.className='bubble'+(m.mine?' mine':'');
    el.textContent=m.text || t(m.key);
    $('log').append(el);
  }
  bubble({key:p.start,mine:true});bubble({key:p.intro});
  $('log').insertAdjacentHTML('beforeend',button('photo-'+who,t('photo'),photo(who),'snapshot'));
  if(who===0) bubble({key:'light',mine:true});
  bubble({key:p.last});
  chat[who].forEach(bubble);
  const draft=$('draft'),add=document.querySelector('[data-do="add"]');
  draft.value=drafts[who];
  draft.oninput=()=>{drafts[who]=draft.value;add.disabled=!draft.value.trim();};
  draft.oninput();
  draft.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();add.click();}};
  function choices(){
    $('choices').innerHTML=p.choices.filter(key=>!chat[who].some(m=>m.key===key)).map(key=>button('say-'+key,t(key),t(key))).join('');
  }
  choices();
  const bottom=()=>{$('log').scrollTop=$('log').scrollHeight;};
  function send(key) {
    const m=key?{key,mine:true}:{text:draft.value.trim(),mine:true};
    if(!m.key&&!m.text)return;
    chat[who].push(m);bubble(m);
    if(key) {
      const answer={key:({ten:'coffee',biscuit:'leash',tide:'later',paws:'wet'})[key]};
      chat[who].push(answer);bubble(answer);choices();
    } else {draft.value='';draft.oninput();draft.focus();}
    bottom();
  }
  add.onclick=()=>send();
  $('choices').onclick=e=>{
    const b=e.target.closest('button');
    if(b){const keyboard=e.detail===0;send(b.dataset.do.slice(4));if(keyboard)draft.focus();}
  };
  if(chat[who].length || $('log').scrollHeight>$('log').clientHeight)bottom();
}
function feed() {
  const order=[1,0,2];
  $('screen').innerHTML='<div class="scroll posts" id="posts"><h2>'+t('following')+'</h2><p>'+t('calm')+'</p>'+
    '<div class="stories">'+order.map(i=>button('story-'+i,t('story')+' · '+people[i].name,avatar(i)+'<small>'+people[i].name.split(' ')[0]+'</small>')).join('')+'</div>'+
    order.map(i=>'<article><div class="by">'+avatar(i)+'<b>'+people[i].name+'</b></div>'+
    button('photo-'+i,t('photo')+' · '+people[i].name,photo(i),'postpic')+
    '<div class="actions">'+button('like-'+i,t('like'),icon('heart'))+button('chat-'+i,t('messages')+' · '+people[i].name,icon('send'))+button('save-'+i,t('save'),icon('save'))+'</div>'+
    '<p>'+t(people[i].caption)+'</p></article>').join('')+'</div>';
  for(const i of order)for(const [action,set] of [['like',likes],['save',saved]]) {
    const b=document.querySelector('[data-do="'+action+'-'+i+'"]');
    b.setAttribute('aria-pressed',String(set.has(i)));
    b.onclick=()=>{if(set.has(i))set.delete(i);else set.add(i);b.setAttribute('aria-pressed',String(set.has(i)));};
  }
  $('posts').scrollTop=feedTop;
}
function supporter() {
  $('screen').innerHTML='<div class="scroll perks"><h2>Hush Supporter</h2><p>'+t('paid')+'</p>'+
    '<p class="hint">'+t('preview')+'</p>'+
    '<div class="wall"><img id="iconPreview" alt="Hush"><b>Hush</b></div><h3>'+t('icon')+'</h3>'+
    '<div id="icons">'+styles.map((style,i)=>button('icon-'+i,i===1?'Indigo':t(style),
    '<img src="../img/icons/'+style+'.png" alt=""><b>'+(i===1?'Indigo':t(style))+'</b><small>'+(i?'Supporter':t('standard'))+'</small>')).join('')+
    '</div></div>';
  setIcon(choice);
}
function setIcon(i){
  choice=i;$('iconPreview').src='../img/icons/'+styles[i]+'.png';
  [...$('icons').children].forEach((el,n)=>el.setAttribute('aria-pressed',String(n===choice)));
}
function render() {
  navigation();
  ({inbox,chat:conversation,feed,Supporter:supporter})[page]();
  $('screen').className=page;
  $('device').setAttribute('aria-label','Hush · Demo');
}
function closePhoto(){
  $('viewer')?.remove();
  $('screen').inert=false;$('tabs').inert=false;
  if(opener?.isConnected) opener.focus({preventScroll:true});
  opener=null;
}
function view(i,story){
  let panel=$('viewer');
  if(!panel){
    panel=document.createElement('div');panel.id='viewer';
    panel.setAttribute('role','group');
    $('screen').inert=true;$('tabs').inert=true;
    document.querySelector('.phone').append(panel);
  }
  const next=({1:0,0:2})[i];
  panel.innerHTML='<div class="by">'+avatar(i)+'<b>'+people[i].name+'</b>'+button('close',t('close'),icon('close'))+'</div>'+
    photo(i)+'<p>'+t(people[i].caption)+'</p>'+(story && next!==undefined?button('story-'+next,t('next'),t('next')+icon('arrow')):'');
  panel.scrollTop=0;
  panel.querySelector('button').focus({preventScroll:true});
}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&$('viewer'))closePhoto();});
document.addEventListener('click',e=>{
  const b=e.target.closest('button[data-do]');
  if(!b)return;
  const [action,index]=b.dataset.do.split('-'),i=Number(index);
  if(action==='close'){closePhoto();return;}
  if(action==='photo'||action==='story'){if(!$('viewer'))opener=b;view(i,action==='story');return;}
  if(action==='icon'){setIcon(i);return;}
  if(!['feed','inbox','chat','Supporter'].includes(action))return;
  if($('viewer'))closePhoto();
  if($('posts'))feedTop=$('posts').scrollTop;
  if(action==='feed'&&page==='feed')feedTop=0;
  const focusReply=action==='chat'&&b.closest('#tour');
  page=action;
  if(index!==undefined)who=i;
  render();
  if(focusReply){
    $('draft').focus({preventScroll:true});
  }else if(e.detail===0){
    const target=$('screen').querySelector('h2,.thread b');
    target.tabIndex=-1;target.focus({preventScroll:true});
  }
});
$('theme').onclick=()=>{dark=!dark;palette();};
$('reset').onclick=()=>{closePhoto();reset();render();tell(t('resetDone'));};
$('lang').onchange=e=>{
  closePhoto();lang=e.target.value;localize();render();
};
$('share').onclick=async()=>{
  const url='https://tony-tankoy-bonki.github.io/Hush/demo/?lang='+lang;
  try {await navigator.clipboard.writeText(url);tell(t('copied'));}
  catch {window.prompt(t('copy'),url);}
};
reset();
if(new URLSearchParams(location.search).get('view')==='feed')page='feed';
localize();render();
