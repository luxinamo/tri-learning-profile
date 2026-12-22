'use strict';
const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
const main=$('#main'),nav=$('#nav'),acct=$('#acct'),live=$('#live'),staff=location.pathname.endsWith('/teacher/');
const esc=x=>String(x??'').replace(/[&"<>']/g,c=>({'&':'&amp;','"':'&quot;',"'":'&#39;','<':'&lt;','>':'&gt;'}[c]));
const cleanPhone=s=>String(s??'').normalize('NFKC').replace(/[\s-]/g,'').replace(/^\+86/,'');
const dt=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
function fmtDuration(sec){
  const s=Math.max(0,Math.floor(Number(sec)||0));
  if(!s)return '—';
  if(s<60)return `${s} 秒`;
  if(s<3600){
    const m=Math.floor(s/60),r=s%60;
    return r?`${m} 分 ${r} 秒`:`${m} 分钟`;
  }
  const h=Math.floor(s/3600),m=Math.floor((s%3600)/60);
  return m?`${h} 小时 ${m} 分`:`${h} 小时`;
}
function fmtVisits(n){
  const v=Math.max(0,Math.floor(Number(n)||0));
  return v?`${v} 次`:'—';
}
let groups=[], roleNames={};
const dual=t=>roleNames[t]||t;
const twiceText=tp=>tp&&typeof tp==='object'?(tp.label||(tp.strong&&tp.weak?`${tp.strong}强 / ${tp.weak}弱`:'')):(typeof tp==='string'?tp:'');
const typeLabel=(t,tp)=>{
  const base=dual(t),sub=t==='2E'?twiceText(tp):'';
  return sub?`${base} · ${sub}`:base;
};
const PARENT_TIP_DEFAULT='针对此类孩子特点的高收益学习方法，已为您整理好，请找班主任获取。';
let parentCtaText=PARENT_TIP_DEFAULT;
function storyParagraphsHtml(story,practice=''){
  const blocks=String(story||'').split(/\n\s*\n+/).map(s=>s.trim()).filter(Boolean);
  if(practice&&String(practice).trim())blocks.push(String(practice).trim());
  return blocks.map(p=>`<p>${esc(p)}</p>`).join('');
}
function portraits(roles,empty=false,{parentTip=false,teacherMarks=false,ctaText=''}={}){
  if(!roles?.length)return empty?'<p class="muted">已保存答卷，本次暂未匹配到学习分型。</p>':'';
  const multi=roles.length>1;
  const resolvedCta=ctaText||parentCtaText||PARENT_TIP_DEFAULT;
  return `<div class="portraits" aria-label="学习特征分型">${roles.map((r,idx)=>{
    const markHtml=teacherMarks
      ?(idx===0
        ?`<div class="portraitBadgeRow"><span class="parentVisBadge isShown">家长端展示</span></div>`
        :`<div class="portraitBadgeRow"><span class="parentVisBadge isStaffOnly">仅教师可见</span></div>`)
      :'';
    const heading=parentTip
      ?`<h2><span class="portraitPrefix">最大学习阻力：</span>${esc(r.name)}</h2>`
      :`<h2>${esc(r.name)}</h2>`;
    const tipHtml=parentTip?`<p class="portraitCta">${esc(resolvedCta)}</p>`:'';
    return `<article class="portrait${teacherMarks&&multi&&idx===0?' isParentPrimary':''}" data-role="${esc(r.scene)}">
    <div class="stage"><div class="art" aria-hidden="true" data-scene="${esc(r.scene)}"></div></div>
    <div class="portraitText">${markHtml}${heading}<strong>${esc(r.theme)}</strong><div class="portraitCopy">${storyParagraphsHtml(r.story,r.practice)}</div>${tipHtml}</div>
    </article>`;
  }).join('')}</div>`
}
let stopMotion,onLeave;
const initParams=new URLSearchParams(location.search);
const embedMode=initParams.get('embed')==='1';
let ssoTicket=(initParams.get('ticket')||'').trim();
const embedConfig={
  view:(initParams.get('view')||'').trim(),
  recordId:(initParams.get('recordId')||'').trim(),
  externalChildId:(initParams.get('externalChildId')||'').trim(),
  tab:(initParams.get('tab')||'').trim(),
};
if(ssoTicket){
  initParams.delete('ticket');
  const cleanQs=initParams.toString();
  history.replaceState({},'',location.pathname+(cleanQs?'?'+cleanQs:'')+location.hash);
}
if(embedMode)document.body.classList.add('isEmbed');
const baseHref=()=>location.pathname+location.search;
let openAfterLogin=staff&&['#guide','#speeches','#catalog'].includes(location.hash)?location.hash:'';
if(['#qna','#guide','#speeches','#catalog','#record','#family','#chat'].includes(location.hash)||/^#step-\d+$/.test(location.hash))history.replaceState({},'',baseHref());
let contextToken='',isAdmin=false,externalOnly=false,staffPermissions=null,activeRecordScope=null,embedActiveView=embedConfig.view;
const canUseChat=()=>Boolean(staff&&user&&(!staffPermissions||staffPermissions.includes('chat:use')));
const embedParentOrigin=(()=>{
  try{if(document.referrer)return new URL(document.referrer).origin}catch{}
  return location.origin;
})();
function embedNotify(type,detail={}){
  if(!embedMode||!window.parent||window.parent===window)return;
  try{window.parent.postMessage({source:'tri-learning-profile',type,...detail},embedParentOrigin)}catch{}
}
let embedResizeRaf=0;
function scheduleEmbedResize(){
  if(!embedMode||embedResizeRaf)return;
  embedResizeRaf=requestAnimationFrame(()=>{
    embedResizeRaf=0;
    const h=Math.max(main.scrollHeight,Math.ceil(main.getBoundingClientRect().height));
    embedNotify('resize',{height:Math.ceil(h)});
  });
}
if(embedMode&&typeof ResizeObserver==='function'){
  new ResizeObserver(()=>scheduleEmbedResize()).observe(main);
}
let navPop=false,navKey='',lastGuardPop=0;
let form,opts,items,catalogData=null,user='',phone='',answers,files=[],verified=new Set(),step=0,requestId,historyRows=[],familyChildren=[],activeChildName='',surveyNickname='',surveyMode='current',busy=false,returnPage,started=false,scriptJob=null;
let actTimer=null,actAccum=0,actDraftSec=0,actLastInput=0,actLastTick=0,actBound=false;
const actVisitSentAt=new Map();
const voteState=new Map(),votingSet=new Set(),paraMeta=new Map();
const speechFilter={type:'全部',kind:'全部',sort:'default',tags:new Set(),query:''};
const BACK_ICON='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M19 12H5"/><path d="m12 5-7 7 7 7"/></svg>';
const COPY_ICON='<svg aria-hidden="true" viewBox="0 0 24 24"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
const EDIT_ICON='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>';
const THUMB_DOWN='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M17 13V4h3v9Zm-3-9H6.7a2 2 0 0 0-1.9 1.5L3.5 10.7A2 2 0 0 0 5.4 13H10l-.8 3.8a1.6 1.6 0 0 0 1.6 2h.3L14 13Z"/></svg>';
const SEARCH_ICON='<svg class="searchIcon" aria-hidden="true" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/></svg>';
const CHAT_ICON='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M21 12a8.5 8.5 0 0 1-8.5 8.5c-1.4 0-2.8-.3-4-.9L3 21l1.4-5.1A8.5 8.5 0 1 1 21 12Z"/><path d="M9 11h6m-6 3h4"/></svg>';
const IMG_ICON='<svg aria-hidden="true" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 16-5-5-4 4-2-2-7 7"/></svg>';
const SEND_ICON='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M22 2 11 13"/><path d="m22 2-7 20-4-9-9-4Z"/></svg>';
const QUICK_GENERAL=[
  '这 6 种学习分型怎么区分？用大白话分别举个例子',
  '家长说孩子不是笨、就是粗心坐不住，该怎么回？',
  '我想发一张医院评估/韦氏报告或家长聊天截图，你能怎么帮我解读？',
];
const QUICK_STUDENT=[
  '用大白话讲讲这个孩子的核心卡点是什么，为什么学校里学着吃力？',
  '跟这位家长沟通时，推荐怎么说？有哪些容易踩的坑？',
  '结合他的原始答卷和评估记录，接下来最应该先抓哪一两件事？',
];
const chatState={
  open:false,
  origin:null,
  contextKey:'',
  student:null,
  messages:[],
  pendingImages:[],
  sending:false,
  lastUserPrompt:'',
  abortCtrl:null,
  reqSeq:0,
  standaloneEmbed:false,
  faqs:{general:[...QUICK_GENERAL],student:[...QUICK_STUDENT],loaded:false},
};
const isDesktopPointer=()=>typeof window.matchMedia==='function'&&window.matchMedia('(hover: hover) and (pointer: fine)').matches;
function activeChatFaqs(){
  return chatState.student?chatState.faqs.student:chatState.faqs.general;
}
let chatFaqInFlight=false;
async function loadChatFaqs(){
  if(!staff||!user||chatFaqInFlight)return;
  chatFaqInFlight=true;
  try{
    const res=await api('chat-faqs',{});
    if(!staff||!user)return;
    if(Array.isArray(res?.general)&&res.general.length===3)chatState.faqs.general=res.general;
    if(Array.isArray(res?.student)&&res.student.length===3)chatState.faqs.student=res.student;
    chatState.faqs.loaded=true;
    if(chatState.open&&!chatState.messages.length&&!chatState.sending&&$('.chatWelcome')){
      paintChatStream();
    }
  }catch{}finally{
    chatFaqInFlight=false;
  }
}
function abortChatRequest(){
  chatState.reqSeq+=1;
  if(chatState.abortCtrl){try{chatState.abortCtrl.abort()}catch{}chatState.abortCtrl=null}
  chatState.sending=false;
}
function resetChatState(){
  abortChatRequest();
  chatState.open=false;
  chatState.origin=null;
  chatState.contextKey='';
  chatState.student=null;
  chatState.messages=[];
  chatState.pendingImages=[];
  chatState.lastUserPrompt='';
  chatState.faqs={general:[...QUICK_GENERAL],student:[...QUICK_STUDENT],loaded:false};
}
const backIconBtn=(act,label,cls='heroBackIcon',value='')=>`<button type="button" class="${cls}" data-action="${act}"${value?` data-value="${esc(value)}"`:''} aria-label="${esc(label)}" title="${esc(label)}">${BACK_ICON}</button>`;
function navStateUrl(st){
  const b=baseHref();
  if(!st||st.guard||st.view==='home')return b;
  if(st.view==='guide')return b+'#guide';
  if(st.view==='speeches')return b+'#speeches';
  if(st.view==='record')return b+'#record';
  if(st.view==='familyView')return b+'#family';
  if(st.view==='chat')return b+'#chat';
  if(st.view==='survey')return b+'#step-'+(Number(st.step||0)+1);
  return b;
}
function navStateKey(st){
  return JSON.stringify([st.role,st.view,st.id||'',st.tab||'',st.child||'',st.step??'',st.phone||'']);
}
function initNavGuard(initialState){
  if(embedMode)return;
  const role=staff?'teacher':'parent';
  const guard={lpNav:true,guard:true,role};
  history.replaceState(guard,'',baseHref());
  const state={lpNav:true,role,...initialState};
  navKey=navStateKey(state);
  history.pushState(state,'',navStateUrl(state));
}
function navSync(nextState,{replace=false,forcePush=false}={}){
  if(!user||embedMode)return;
  const state={lpNav:true,role:staff?'teacher':'parent',...nextState};
  const key=navStateKey(state);
  if(navPop){navKey=key;return}
  const url=navStateUrl(state);
  if(replace||(!forcePush&&key===navKey)){
    navKey=key;
    history.replaceState(state,'',url);
    return;
  }
  navKey=key;
  history.pushState(state,'',url);
}
function closeActiveDialog(){
  const dlg=$('dialog.modalDialog[open]');
  if(dlg)dlg.close();
}
async function copyParagraphText(text){
  try{
    await navigator.clipboard.writeText(text);
    return true;
  }catch{
    const field=document.createElement('textarea');
    field.value=text;
    field.className='copyField';
    const previous=document.activeElement;
    let ok=false;
    document.body.append(field);
    try{
      field.focus();field.select();field.setSelectionRange(0,field.value.length);
      ok=document.execCommand('copy');
    }catch{}finally{
      field.remove();previous?.focus({preventScroll:true});
    }
    return ok;
  }
}
const CAT_LABELS={trait:'孩子特征',goal:'教学目标',advice:'沟通与教法',stage:'学段与背景'};
const POSITIVE_ITEMS=new Set(['absorb','repeat','logic','talk']);
const button=(title,act,cls='plain',value='')=>`<button type="button" class="${cls}" data-action="${act}" data-value="${esc(value)}">${esc(title)}</button>`;
const box=(name,title,checked=false)=>`<label class="check"><input type="checkbox" name="${name}" ${checked?'checked':''}><span>${title}</span></label>`;
const chips=(types,tp)=>types.map((t,idx)=>{
  const sub=t==='2E'?twiceText(tp):'';
  const showParent=types.length>1&&idx===0;
  const titleParts=[];
  if(showParent)titleParts.push('家长端展示此分型');
  if(t==='2E'&&tp?.detail)titleParts.push(tp.detail);
  const title=titleParts.length?` title="${esc(titleParts.join(' · '))}"`:'';
  return `<span class="chip${sub?' hasTwice':''}${showParent?' isParentShown':''}" data-type="${esc(t)}"${title}><span>${esc(dual(t))}</span>${showParent?'<em class="chipParent">家长端</em>':''}${sub?`<em class="chipSub">${esc(sub)}</em>`:''}</span>`;
}).join(' ')||'待补充观察';
const titles=['基本信息与学习情况','学习与日常表现','家庭期望','评估与材料','核对并提交'];
const familyURL=new URL('/learning-profile/',location.origin).href;
async function copyFamilyURL(){
  try{
    await navigator.clipboard.writeText(familyURL)
  }catch{
    const field=document.createElement('textarea');
    field.value=familyURL;
    field.className='copyField';
    const previous=document.activeElement;
    let ok=false;
    document.body.append(field);
    try{
      field.focus();field.select();field.setSelectionRange(0,field.value.length);
      ok=document.execCommand('copy')
    }catch{}finally{
      field.remove();previous?.focus({preventScroll:true})
    }
    if(!ok){window.prompt('请复制家长页面链接',familyURL);return}
  }
  message('已复制家长页面链接');
  clearTimeout(window.liveTimer);
  live.className='shareNotice';
  window.liveTimer=setTimeout(()=>{if(live.textContent==='已复制家长页面链接')message('')},2000)
}
function isDraftOtherChild(){
  return Boolean(started&&(surveyNickname.trim().toLowerCase()!==user.toLowerCase()));
}
function currentActivityTarget(){
  if(!staff&&user&&!started&&familyChildren.length&&activeChildName)return activeChildName;
  return user;
}
function sendActivity(payload,keepalive=false){
  if(staff||!user||!contextToken)return Promise.resolve();
  return fetch('api/activity',{
    method:'POST',keepalive,
    headers:{'X-Profile':'1','X-Profile-View':'roles-v1','X-Profile-Context':contextToken,'Content-Type':'application/json'},
    body:JSON.stringify(payload),
  }).catch(()=>{});
}
function tickActivity(){
  if(staff||!user||!actLastTick)return;
  const now=Date.now(),delta=Math.round((now-actLastTick)/1000);
  actLastTick=now;
  if(document.visibilityState==='visible'&&(now-actLastInput)<=120000&&delta>0&&delta<=15){
    if(isDraftOtherChild())actDraftSec+=delta;
    else actAccum+=delta;
  }
}
function flushActivity(keepalive=false,childOverride=null){
  tickActivity();
  if(staff||!user||!contextToken||actAccum<=0)return Promise.resolve();
  const delta=Math.min(120,actAccum);
  actAccum=0;
  const target=childOverride||currentActivityTarget();
  return sendActivity({delta,...(target?{childName:target}:{})},keepalive);
}
function recordResultVisit(childName){
  if(staff||!user||!contextToken||!childName)return;
  const key=childName.toLowerCase(),now=Date.now();
  if(actVisitSentAt.has(key)&&now-actVisitSentAt.get(key)<30000)return;
  actVisitSentAt.set(key,now);
  void sendActivity({resultVisit:true,childName});
}
function startActivity(){
  if(staff||!user)return;
  const mark=()=>{actLastInput=Date.now()};
  actLastInput=Date.now();actLastTick=Date.now();
  if(!actBound){
    actBound=true;
    for(const ev of ['pointerdown','keydown','scroll','input','touchstart'])
      window.addEventListener(ev,mark,{passive:true});
    document.addEventListener('visibilitychange',()=>{
      if(document.visibilityState==='hidden')void flushActivity(true);
      else{actLastInput=Date.now();actLastTick=Date.now()}
    });
    window.addEventListener('pagehide',()=>{void flushActivity(true)});
  }
  if(!actTimer){
    actTimer=setInterval(()=>{
      tickActivity();
      if(actAccum>=15)void flushActivity(false);
    },5000);
  }
}
function stopActivity(){
  if(actTimer){clearInterval(actTimer);actTimer=null}
  actAccum=0;actDraftSec=0;actLastTick=0;actVisitSentAt.clear();
}
function syncChatFab(){
  if(!staff)return;
  let fab=$('#aiChatFab');
  const show=Boolean(canUseChat()&&!chatState.open);
  if(!user||!canUseChat()){if(fab)fab.remove();return}
  if(!fab){
    fab=document.createElement('button');
    fab.type='button';
    fab.id='aiChatFab';
    fab.className='aiChatFab';
    fab.dataset.action='openChat';
    fab.hidden=true;
    document.body.append(fab);
  }
  fab.hidden=!show;
  if(!show)return;
  const onStudent=Boolean(current&&($('.teacherRecord')||$('[data-family-preview="1"]')));
  fab.classList.toggle('hasStudent',onStudent);
  const label=onStudent?`问分型助手（针对${current.name}）`:'打开分型沟通助手';
  fab.setAttribute('aria-label',label);
  fab.title=label;
  fab.innerHTML=`${CHAT_ICON}<span class="fabLabel">分型助手</span>${onStudent?'<i class="fabDot" aria-hidden="true"></i>':''}`;
}
function draw(html){
  onLeave?.();onLeave=null;
  stopMotion?.();stopMotion=null;
  const isChat=html.includes('class="chatPage"');
  const isFamilyPreview=html.includes('data-family-preview="1"');
  chatState.open=isChat;
  $('header').hidden=!user||isChat||embedMode;
  main.classList.toggle('landing',!user);
  main.classList.toggle('teacherShell',Boolean(staff&&user&&!isChat));
  if(staff&&user&&isFamilyPreview&&!isChat){
    nav.innerHTML=button('← 返回列表','closeFamily');
    acct.innerHTML=button('退出','exit','signout');
  }else if(user&&!isChat){
    nav.innerHTML=staff?button('查记录','home')+button('分型说明','guide')+button('话术清单','speeches')+`<a href="${familyURL}" data-action="share">分享家长页面</a>`:'';
    const acctLabel=!staff?(started?(surveyNickname.trim()||'新孩子评测'):(activeChildName||user)):user;
    acct.innerHTML=`<span class="name">${esc(acctLabel)}</span>`+button('退出','exit','signout');
  }else{
    nav.innerHTML='';acct.innerHTML='';
  }
  main.innerHTML=html;
  const scenes=$$('.portrait .art').map(el=>{
    const name=el.dataset.scene;
    if(window.startProfileMotion)return window.startProfileMotion(el,name);
    el.innerHTML=`<img alt="" src="assets/${esc(name)}.webp">`;
  });
  if(scenes.length)stopMotion=()=>scenes.forEach(stop=>stop?.());
  syncChatFab();
  scheduleEmbedResize();
  window.scrollTo(0,0);message('');
}
function message(s,error=false){
  clearTimeout(window.liveTimer);
  live.textContent=s;live.className=error?'error':'';
  if(s&&!s.endsWith('…'))window.liveTimer=setTimeout(()=>{if(live.textContent===s)live.textContent=''},error?5200:3800)
}
async function api(url,data={},blob=false,signal){
  const fd=data instanceof FormData,resuming=url==='session';
  const authenticating=resuming||url==='enter'||url==='teacher'||url==='sso/exchange';
  const headers={'X-Profile':'1','X-Profile-View':'roles-v1'};
  if(contextToken)headers['X-Profile-Context']=contextToken;
  if(!fd&&!resuming)headers['Content-Type']='application/json';
  const r=resuming
    ?await fetch('api/session?role='+(staff?'teacher':'parent'),{headers,signal})
    :await fetch('api/'+url,{signal,method:'POST',headers,body:fd?data:JSON.stringify(data)});
  if(!r.ok){
    const err=await r.json().catch(()=>({}));
    if(r.headers.get('X-Profile-Auth-Mode')==='external'||err.externalOnly)externalOnly=true;
    const error=new Error(err.detail|| (r.status===413?'文件过大，请缩小后重试。':'请求未完成，请稍后重试。'));
    error.status=r.status;
    if(err.externalOnly||r.headers.get('X-Profile-Auth-Mode')==='external')error.externalOnly=true;
    if(err.needPassword)error.needPassword=true;
    if(err.badPassword)error.badPassword=true;
    const isScopedRbac403=staff&&r.status===403&&['chat','chat-faqs','speech-edit','script'].includes(url);
    if(!authenticating&&!isScopedRbac403&&(r.status===401||(staff&&[403,409].includes(r.status)))){
      closeActiveDialog();stopScriptJob();stopActivity();resetChatState();
      user='';isAdmin=false;staffPermissions=null;activeRecordScope=null;contextToken='';current=null;previewOrigin=null;started=false;answers=null;files=[];phone='';historyRows=[];familyChildren=[];activeChildName='';surveyNickname='';surveyMode='current';catalogData=null;parentCtaText=PARENT_TIP_DEFAULT;voteState.clear();paraMeta.clear();speechFilter.tags.clear();returnPage=null;navKey='';
      login(externalOnly||embedMode?error.message:'');
      if(staff&&!(externalOnly||embedMode))showLoginError(error);
      error._authHandled=true;
      embedNotify('auth_expired',{detail:error.message});
    }
    throw error;
  }
  const nextCtx=r.headers.get('X-Profile-Context');
  if(authenticating)contextToken=nextCtx||'';
  else if(nextCtx)contextToken=nextCtx;
  return blob?r.blob():r.json();
}
function login(ssoNotice=''){
  previewOrigin=null;
  activeRecordScope=null;
  navKey='';
  if(location.hash)history.replaceState({},'',baseHref());
  document.title=(staff?'教师查询 · ':'')+'学习问题分型评测';
  if(externalOnly||embedMode){
    draw(`<div class="pageBody"><div class="wrap"><section class="welcome externalNotice">
      <h1>${ssoNotice?'登录凭据已失效':'请从所属平台进入'}</h1>
      ${ssoNotice
        ?`<p id="loginError" role="alert" tabindex="-1">${esc(ssoNotice)}</p>`
        :'<p class="muted">当前系统由所属平台统一管理登录权限，请返回原系统重新打开本页面。</p><p id="loginError" role="alert" tabindex="-1"></p>'}
    </section></div></div>`);
    return;
  }
  draw(`<section class="entry">
    <div class="story"><div class="storyInner"><div class="storyHead"><img class="brandMark" src="assets/map.svg" alt="" width="40" height="40"><h1>学习问题分型评测</h1></div>
    <p>${staff?'教师工作台 · 查阅评测档案、六步判断与全库沟通话术':'从日常学习与生活表现中，精准定位孩子卡住的地方'}</p>
    <div class="art" aria-hidden="true"></div></div>
    </div>
    <div class="entrySide"><form id="login" class="entryForm" novalidate>
    <h2>${staff?'教师登录':'家长登录'}</h2>
    <p class="formSub">${staff?'使用登记的教师姓名或邮箱进入后台':'输入手机号与任一孩子昵称，随时查看结果或评测其他孩子'}</p>
    ${staff?`<label>教师姓名或邮箱<input name="login" required maxlength="254" autocomplete="username" autocapitalize="none" spellcheck="false" placeholder="请输入登记姓名或邮箱" aria-describedby="loginError"></label>
    <p id="loginError" role="alert" tabindex="-1"></p>`:`<label>家长手机号<input type="tel" name="phone" inputmode="tel" autocomplete="tel-national" maxlength="24" required placeholder="11 位手机号"></label>
    <label>孩子昵称<input name="nickname" required maxlength="28" placeholder="请输入孩子昵称" autocomplete="off"></label><p id="loginError" role="alert" tabindex="-1"></p>`}
    <button class="primary full" type="submit">${staff?'登录教师后台':'进入评测页'}</button>
    </form></div></section>`);
  if(window.startProfileMotion)stopMotion=window.startProfileMotion($('.art'));
  else $('.art').innerHTML='<img alt="" src="assets/orbit.webp">';
  $('#login').addEventListener('input',e=>{
    $('#loginError').textContent='';e.target.removeAttribute('aria-invalid')
  })
}
function showLoginError(error){
  const field=$('#loginError');
  const sel=error.field?`#login input[name="${error.field}"]`:(staff?'#login input[name=login]':'#login input[name=phone]');
  const input=$(sel);
  if(!field)return;
  field.textContent=error.message;
  if(input&&[409,422].includes(error.status)){
    input.setAttribute('aria-invalid','true');
    input.focus();input.select()
  }else field.focus()
}
function promptAdminPassword(loginName){
  return new Promise(resolve=>{
    closeActiveDialog();
    const dlg=document.createElement('dialog');
    dlg.className='modalDialog adminLoginDialog';
    dlg.innerHTML=`<form class="modalBox" novalidate>
      <div class="modalHead">
        <div><h3>管理员密码验证</h3><p class="modalSub">账号：${esc(loginName)}</p></div>
        <button type="button" class="modalClose" aria-label="关闭">×</button>
      </div>
      <div class="modalBody">
        <label class="modalField">管理员密码<input type="password" name="password" autocomplete="current-password" required placeholder="请输入管理员密码"></label>
        <p class="modalError" role="alert"></p>
      </div>
      <div class="modalFoot">
        <button type="button" class="outline" data-role="cancel">取消</button>
        <button type="submit" class="primary">确认登录</button>
      </div>
    </form>`;
    document.body.append(dlg);
    const formEl=dlg.querySelector('form'),inp=dlg.querySelector('input[name="password"]'),errEl=dlg.querySelector('.modalError'),submitBtn=dlg.querySelector('button[type="submit"]');
    let done=false,submitting=false;
    const finish=val=>{if(done)return;done=true;dlg.close();dlg.remove();resolve(val)};
    dlg.querySelector('.modalClose').onclick=()=>finish(null);
    dlg.querySelector('[data-role="cancel"]').onclick=()=>finish(null);
    dlg.addEventListener('cancel',e=>{e.preventDefault();if(!submitting)finish(null)});
    dlg.addEventListener('click',e=>{if(e.target===dlg&&!submitting)finish(null)});
    inp.addEventListener('input',()=>{errEl.textContent='';inp.removeAttribute('aria-invalid')});
    formEl.addEventListener('submit',async e=>{
      e.preventDefault();
      if(submitting)return;
      const pwd=inp.value;
      if(!pwd){errEl.textContent='请输入管理员密码。';inp.setAttribute('aria-invalid','true');inp.focus();return}
      submitting=true;submitBtn.disabled=true;submitBtn.textContent='验证中…';errEl.textContent='';
      try{
        const res=await api('teacher',{login:loginName,password:pwd});
        finish(res);
      }catch(error){
        errEl.textContent=error.message||'验证失败，请稍后重试。';
        inp.value='';inp.setAttribute('aria-invalid','true');inp.focus();
      }finally{
        submitting=false;if(submitBtn.isConnected){submitBtn.disabled=false;submitBtn.textContent='确认登录'}
      }
    });
    dlg.showModal();
    inp.focus();
  });
}
async function teacherLogin(f,d){
  const submit=f.querySelector('button[type=submit]'),label=submit.firstChild;
  const text=label.textContent;
  f.setAttribute('aria-busy','true');label.textContent='正在登录…';
  $('#loginError').textContent='';
  try{
    const login=d.login.trim();
    if(!login)throw Object.assign(new Error('请输入教师姓名或邮箱。'),{status:422});
    try{return await api('teacher',{login})}
    catch(error){
      if(error.needPassword){
        const res=await promptAdminPassword(login);
        if(!res)return null;
        return res;
      }
      // The first request only set the browser cookie. Never retry a denial.
      if(error.status!==428)throw error;
      return await api('teacher',{login})
    }
  }finally{
    f.removeAttribute('aria-busy');label.textContent=text
  }
}
function queryScope(value){
  if(!value)return {recent:true,grouped:true};
  return {query:value,grouped:true}
}
function renderFamilyHome({replace=false}={}){
  const hasCurrent=familyChildren.some(c=>c.current);
  const showWelcomeForNew=!familyChildren.length||(!hasCurrent&&activeChildName==='');
  if(showWelcomeForNew){
    const start=button('开始评测','start','primary');
    const siblingTabs=familyChildren.length
      ?`<div class="childTabs" role="tablist" aria-label="切换孩子">${`<button type="button" class="childTab" role="tab" data-action="pickChild" data-value="-1" aria-selected="true"><span class="childTabDot" aria-hidden="true"></span><span>${esc(user)}（待评测）</span></button>`+familyChildren.map((c,i)=>`<button type="button" class="childTab" role="tab" data-action="pickChild" data-value="${i}" aria-selected="false"><span class="childTabDot" aria-hidden="true"></span><span>${esc(c.name)}</span></button>`).join('')}</div>`
      :'';
    draw(`<div class="pageBody"><div class="wrap">${siblingTabs}<section class="welcome"><h1>为${esc(user)}填写评测</h1>
    <p>请回想孩子近三个月的表现。成绩参考最近一学期。</p>
    <ol>${titles.map(t=>`<li>${t}</li>`).join('')}</ol>
    <p class="muted">可以准备一份评估报告或孩子最近的作品，在第 4 步上传。没有材料也可以填写。</p>
    ${start}</section></div></div>`);
    navSync({view:'home',child:''},{replace});
    return;
  }
  const active=familyChildren.find(c=>c.name===activeChildName)||familyChildren.find(c=>c.current)||familyChildren[0];
  activeChildName=active.name;
  const retestLabel=active.name.length<=5?`为${active.name}重测`:'重新评测';
  const switcher=(familyChildren.length>1||!hasCurrent)
    ?`<div class="childTabs" role="tablist" aria-label="切换已评测的孩子">${!hasCurrent?`<button type="button" class="childTab" role="tab" data-action="pickChild" data-value="-1" aria-selected="false"><span class="childTabDot" aria-hidden="true"></span><span>${esc(user)}（待评测）</span></button>`:''}${familyChildren.map((c,i)=>`<button type="button" class="childTab" role="tab" data-action="pickChild" data-value="${i}" aria-selected="${c.name===active.name}"><span class="childTabDot" aria-hidden="true"></span><span>${esc(c.name)}</span></button>`).join('')}</div>`
    :'';
  draw(`<section class="family">
    <div class="heroBand familyStage"><div class="wrap">
      <div class="line heroHead">
        <h1>${esc(active.name)}</h1>
        <div class="heroActions">
          ${button(retestLabel,'start','heroBtnGhost')}
          ${button('为其他孩子评测','startOther','heroBtn')}
        </div>
      </div>
      ${switcher}
      ${portraits(active.roles,true,{parentTip:true,ctaText:parentCtaText})}
    </div></div></section>`);
  navSync({view:'home',child:active.name},{replace});
  recordResultVisit(active.name);
}
async function home(restoreId,{replace=false}={}){
  current=null;
  activeRecordScope=null;
  if(staff){
    draw(`<section class="lookup">
      <div class="cmdBand"><div class="wrap cmdInner">
        <div class="cmdTitle"><h1>评测记录</h1><span id="rosterCount" class="statPill">正在读取…</span></div>
        <form id="search" class="search" novalidate>
          <div class="numberBox">${SEARCH_ICON}
            <input aria-label="手机号或昵称" type="search" name="phone" autocomplete="off" placeholder="输入手机号或昵称" maxlength="64" title="请输入手机号或孩子昵称" value="${esc(phone)}">
            <button type="button" id="clearPhone" aria-label="清空查询并返回最近评测" ${phone?'':'hidden'}><span aria-hidden="true">×</span></button>
          </div>
          <button type="submit" class="primary">查找记录</button>
        </form>
      </div></div>
      <div class="pageBody"><div class="wrap"><div id="rows" aria-live="polite"></div></div></div>
    </section>`);
    $('#nav [data-action="home"]')?.setAttribute('aria-current','page');
    navSync({view:'home',phone},{replace});
    const field=$('#search input'),clear=$('#clearPhone');
    const reset=()=>{field.value='';clear.hidden=true;field.focus();search('')};
    clear.addEventListener('click',reset);
    field.addEventListener('keydown',e=>{if(e.key==='Escape'&&field.value){e.preventDefault();reset()}});
    field.addEventListener('input',()=>{
      clear.hidden=!field.value;
      if(!field.value){search('');return}
      if(phone && field.value.trim()!==phone){
        ++searchRun; phone=''; historyRows=[];
        const badge=$('#rosterCount');
        if(badge){badge.classList.remove('daily');badge.textContent='待查找'}
        $('#rows').innerHTML='<p class="muted emptyState">输入完成后按回车或点击「查找记录」查看结果。</p>'
      }
    });
    const refresh=()=>{
      if(!field.isConnected||document.hidden||field.value)return;
      search('')
    };
    document.addEventListener('visibilitychange',refresh);
    onLeave=()=>document.removeEventListener('visibilitychange',refresh);
    await search(phone,restoreId);
    return
  }
  const result=await api('history');
  user=result.name;historyRows=result.rows;
  if(typeof result.parentCta==='string'&&result.parentCta.trim())parentCtaText=result.parentCta.trim();
  familyChildren=Array.isArray(result.children)?result.children:(historyRows.length?[{name:user,current:true,roles:result.latest||[]}]:[]);
  if(!familyChildren.some(c=>c.name===activeChildName))activeChildName=familyChildren.find(c=>c.current)?.name||'';
  renderFamilyHome({replace});
}
function birthText(dob,at){
  if(!dob)return '';
  const when=new Date(at*1000+28800000).toISOString().slice(0,10);
  const age=Number(when.slice(0,4))-Number(dob.slice(0,4))-Number(when.slice(5)<dob.slice(5));
  return age<form.identity.minAge||age>form.identity.maxAge?dob+'（待核）':dob
}
function rows(){
  if(!historyRows.length)return '<p>未找到对应记录，请核对手机号或昵称。</p>';
  if(!staff)return '';
  const columns=['昵称','手机号','出生日期','年级','学校类型','诊断','评测时间','家长使用','教学方向'];
  function cell(title,value,cls=''){
    return `<span class="datum${cls?' '+cls:''}"><small>${title}</small><span>${value||'—'}</span></span>`
  }
  function engagementCell(r){
    const sec=Number(r.onlineSeconds)||0,vis=Number(r.resultVisits)||0;
    if(!sec&&!vis)return '';
    return `<span class="engageCell"><span class="engageTime">${esc(fmtDuration(sec))}</span><span class="engageVisits">结果 ${vis} 次</span></span>`
  }
  function diagnoses(r){
    const labels=(r.diagnoses||[]).map(x=>`<span>${esc(x)}</span>`).join('、<wbr>');
    const key=r.diagnosis==='有原件'?'dx':r.iq==='有原件'?'iq':'';
    if(!r.hasReports&&!key)return labels?`<span class="diagnoses">${labels}</span>`:'';
    return `<button type="button" class="present diagnoses" data-action="openPaper" data-field="${key}" data-value="${esc(r.id)}" aria-label="${esc((r.diagnoses||[]).join('、'))} 查看${esc(r.name)}的报告">${labels||'查看报告'}</button>`
  }
  return `<div class="rows roster"><div class="row muted">${columns.map(n=>`<span>${n}</span>`).join('')}<span></span></div>
    ${historyRows.map(r=>`<div class="row"><div class="studentCell"><span class="avatar" aria-hidden="true">${esc(Array.from(r.name||'?')[0])}</span><span class="studentNameWrap"><b>${esc(r.name)}</b>${r.count>1?`<span class="visitBadge" title="共提交 ${r.count} 次评测">共 ${r.count} 次</span>`:''}</span></div>
      ${cell(columns[1],esc(r.phone),'isPhone')}${cell(columns[2],esc(birthText(r.dob,r.at)),'isMuted')}
      ${cell(columns[3],esc(r.grade))}${cell(columns[4],esc(r.schoolType))}
      ${cell(columns[5],diagnoses(r),'isWide')}${cell(columns[6],dt(r.at),'isMuted')}
      ${cell(columns[7],engagementCell(r),'isEngage')}${cell(columns[8],chips(r.types,r.twicePair),'isTypes')}
      <div class="rowActions">${button('查看记录','read','outline',r.id)}
      <button type="button" class="ghostBtn" data-action="familyView" data-value="${esc(r.id)}" aria-label="查看${esc(r.name)}的家长视图">家长视图</button></div></div>`).join('')}</div>`
}
function rememberVote(p){
  if(!p||!p.id)return {up:0,down:0,mine:0};
  const stats={up:Number(p.up||0),down:Number(p.down||0),mine:Number(p.mine||0)};
  voteState.set(p.id,stats);
  paraMeta.set(p.id,{
    text:String(p.text||''),
    edited:Boolean(p.edited),
    title:String(p.ownerEntryTitle||p.entryTitle||paraMeta.get(p.id)?.title||''),
  });
  return stats;
}
function liveVote(p){
  return voteState.get(p.id)||rememberVote(p);
}
function syncSpeechTextAcrossData(pid,text,edited){
  const prev=paraMeta.get(pid)||{};
  paraMeta.set(pid,{...prev,text,edited:Boolean(edited)});
  const patch=list=>{
    for(const p of list||[])if(p.id===pid){p.text=text;p.edited=Boolean(edited)}
  };
  if(catalogData){
    for(const e of catalogData.entries)patch(e.paragraphs);
  }
  if(current?.typeScripts){
    for(const ts of current.typeScripts)for(const s of ts.sections)patch(s.paragraphs);
  }
  if(current?.studentScript?.items){
    for(const item of current.studentScript.items)patch(item.paragraphs);
  }
  if(pid==='ROLE:CTA'){
    parentCtaText=text;
    if(current&&typeof current.parentCta==='string')current.parentCta=text;
    return;
  }
  if(pid.startsWith('ROLE:')&&current?.roles?.length){
    const rKind=pid.slice(5);
    const rName=roleNames[rKind]||rKind;
    const parts=String(text||'').split(/\n\s*\n+/).map(s=>s.trim()).filter(Boolean);
    const story=parts.length>1?parts.slice(0,-1).join('\n\n'):(parts[0]||'');
    const practice=parts.length>1?parts.at(-1):'';
    for(const role of current.roles){
      if(role.name===rName){role.story=story;role.practice=practice}
    }
  }
}
function syncSpeechTextDom(pid,text,edited){
  syncSpeechTextAcrossData(pid,text,edited);
  if(pid==='ROLE:CTA'){
    for(const card of $$('.guideCtaCard')){
      if(card.dataset.ctaEdit!==pid)continue;
      const body=card.querySelector('.guideCtaText');
      if(body)body.textContent=text;
      const head=card.querySelector('.guideCtaTitle');
      let badge=card.querySelector('.editedTag');
      if(edited&&!badge&&head){
        badge=document.createElement('span');
        badge.className='editedTag';
        badge.textContent='已修改';
        head.append(badge);
      }else if(!edited&&badge){
        badge.remove();
      }
    }
    for(const el of $$('.portraitCta'))el.textContent=text;
    return;
  }
  if(pid.startsWith('ROLE:')){
    const parts=String(text||'').split(/\n\s*\n+/).map(s=>s.trim()).filter(Boolean);
    const story=parts.length>1?parts.slice(0,-1).join('\n\n'):(parts[0]||'');
    const practice=parts.length>1?parts.at(-1):'';
    for(const box of $$('.storyText')){
      if(box.dataset.roleEdit!==pid)continue;
      const body=box.querySelector('.storyTextBody');
      if(body)body.innerHTML=storyParagraphsHtml(story,practice);
      const head=box.querySelector('.storyTextTitle');
      let badge=box.querySelector('.editedTag');
      if(edited&&!badge&&head){
        badge=document.createElement('span');
        badge.className='editedTag';
        badge.textContent='已修改';
        head.append(badge);
      }else if(!edited&&badge){
        badge.remove();
      }
    }
    return;
  }
  for(const box of $$('.speechPara')){
    if(box.dataset.paraId!==pid)continue;
    box.classList.toggle('isEdited',Boolean(edited));
    const body=box.querySelector('.paraBody');
    if(body)body.textContent=text;
    const foot=box.querySelector('.paraFoot');
    let badge=box.querySelector('.editedTag');
    if(edited&&!badge&&foot){
      badge=document.createElement('span');
      badge.className='editedTag';
      badge.textContent='已修改';
      foot.prepend(badge);
    }else if(!edited&&badge){
      badge.remove();
    }
  }
}
function openSpeechEditModal(pid){
  if(!staff||!user||!isAdmin||!pid)return;
  closeActiveDialog();
  const isCta=pid==='ROLE:CTA';
  const isRole=pid.startsWith('ROLE:')&&!isCta;
  const isRoleLike=isRole||isCta;
  const boxEl=isRoleLike?null:$$('.speechPara').find(el=>el.dataset.paraId===pid);
  const meta=paraMeta.get(pid)||{text:boxEl?.querySelector('.paraBody')?.textContent||'',edited:Boolean(boxEl?.classList.contains('isEdited')),title:''};
  const currentText=(isRoleLike?meta.text:boxEl?.querySelector('.paraBody')?.textContent)||meta.text||'';
  const editTitle=isCta?'修改家长端引导文案':(isRole?'修改分型说明':'修改话术');
  const editHint=isCta
    ?'显示在家长端分型结果卡片底部；保存后家长端立即同步更新，第一版永久保留'
    :(isRole?'空行分段；保存后家长端与分型说明同步更新，第一版永久保留':'原始第一版永久保留，随时可一键回退');
  const dlg=document.createElement('dialog');
  dlg.className='modalDialog speechEditDialog';
  dlg.innerHTML=`<div class="modalBox">
    <div class="modalHead">
      <div class="modalTitleGroup">
        <h3>${editTitle}</h3>
        <div class="modalMetaRow"><span class="entryCode">${esc(pid)}</span>${meta.edited?'<span class="editedTag">当前已修改</span>':'<span class="v1Tag">第一版</span>'}</div>
      </div>
      <button type="button" class="modalClose" aria-label="关闭">×</button>
    </div>
    <div class="modalBody">
      ${meta.title?`<p class="modalSub">${esc(meta.title)}</p>`:''}
      <textarea class="speechEditArea" rows="${isCta?4:(isRole?11:7)}" maxlength="4000" aria-label="话术正文">${esc(currentText)}</textarea>
      <div class="editCountRow"><span class="editCharCount">共 ${currentText.length} 字</span><span class="muted">${editHint}</span></div>
      <p class="modalError" role="alert"></p>
    </div>
    <div class="modalFoot speechEditFoot">
      <button type="button" class="outline" data-role="cancel">取消</button>
      <button type="button" class="outline warnBtn" data-role="revert">回退到第一版</button>
      <button type="button" class="primary" data-role="save">保存</button>
    </div>
  </div>`;
  document.body.append(dlg);
  const ta=dlg.querySelector('.speechEditArea'),countEl=dlg.querySelector('.editCharCount'),errEl=dlg.querySelector('.modalError');
  const btnCancel=dlg.querySelector('[data-role="cancel"]'),btnRevert=dlg.querySelector('[data-role="revert"]'),btnSave=dlg.querySelector('[data-role="save"]');
  let saving=false;
  const setBusy=on=>{
    saving=on;
    btnCancel.disabled=on;btnRevert.disabled=on;btnSave.disabled=on;ta.readOnly=on;
  };
  const close=()=>{dlg.close();dlg.remove()};
  dlg.querySelector('.modalClose').onclick=()=>{if(!saving)close()};
  btnCancel.onclick=()=>{if(!saving)close()};
  dlg.addEventListener('cancel',e=>{e.preventDefault();if(!saving)close()});
  dlg.addEventListener('click',e=>{if(e.target===dlg&&!saving)close()});
  ta.addEventListener('input',()=>{
    errEl.textContent='';
    countEl.textContent=`共 ${ta.value.trim().length} 字`;
  });
  btnRevert.onclick=async()=>{
    if(saving)return;
    setBusy(true);errEl.textContent='';
    try{
      const res=await api('speech-edit',{paraId:pid,action:'revert'});
      syncSpeechTextDom(pid,res.text,res.edited);
      close();
      message('已回退到第一版');
    }catch(e){
      errEl.textContent=e.message||'回退失败，请稍后重试。';
      setBusy(false);
    }
  };
  btnSave.onclick=async()=>{
    if(saving)return;
    const text=ta.value.trim();
    if(!text){errEl.textContent='话术内容不能为空。';ta.focus();return}
    setBusy(true);errEl.textContent='';
    try{
      const res=await api('speech-edit',{paraId:pid,action:'save',text});
      syncSpeechTextDom(pid,res.text,res.edited);
      close();
      message(res.edited?(isCta?'已保存引导文案修改':'已保存话术修改'):'已恢复与第一版一致');
    }catch(e){
      errEl.textContent=e.message||'保存失败，请稍后重试。';
      setBusy(false);
    }
  };
  dlg.showModal();
  if(embedMode)dlg.scrollIntoView?.({block:'center'});
  ta.focus();
  ta.setSelectionRange(ta.value.length,ta.value.length);
}
function syncVoteAcrossData(pid,stats){
  voteState.set(pid,stats);
  const patch=list=>{
    for(const p of list||[])if(p.id===pid){p.up=stats.up;p.down=stats.down;p.mine=stats.mine}
  };
  if(catalogData){
    for(const e of catalogData.entries)patch(e.paragraphs);
  }
  if(current?.typeScripts){
    for(const ts of current.typeScripts)for(const s of ts.sections)patch(s.paragraphs);
  }
  if(current?.studentScript?.items){
    for(const item of current.studentScript.items)patch(item.paragraphs);
  }
}
function syncVoteDom(pid,stats){
  syncVoteAcrossData(pid,stats);
  for(const box of $$('.speechPara')){
    if(box.dataset.paraId!==pid)continue;
    const upBtn=box.querySelector('[data-vote="1"]');
    const downBtn=box.querySelector('[data-vote="-1"]');
    if(upBtn){
      upBtn.setAttribute('aria-pressed',String(stats.mine===1));
      upBtn.querySelector('.voteNum').textContent=stats.up;
    }
    if(downBtn){
      downBtn.setAttribute('aria-pressed',String(stats.mine===-1));
      downBtn.querySelector('.voteNum').textContent=stats.down;
    }
  }
  if($('.speechCatalog'))updateCatalogSummary();
}
async function handleVote(btn){
  if(!staff||!user)return;
  const pid=btn.dataset.para,clicked=Number(btn.dataset.vote);
  if(!pid||![1,-1].includes(clicked)||votingSet.has(pid))return;
  if(clicked===1){
    const text=btn.closest('.speechPara')?.querySelector('.paraBody')?.textContent||paraMeta.get(pid)?.text||'';
    const copied=await copyParagraphText(text);
    const lbl=btn.querySelector('.voteLabel');
    clearTimeout(btn._copyTimer);
    btn.classList.add('isCopied');
    if(lbl)lbl.textContent='已拷贝';
    btn._copyTimer=setTimeout(()=>{
      if(!btn.isConnected)return;
      btn.classList.remove('isCopied');
      if(lbl)lbl.textContent='拷贝';
    },1600);
    if(copied)message('已拷贝话术');
    votingSet.add(pid);
    btn.disabled=true;
    try{
      const res=await api('speech-vote',{paraId:pid,vote:1,copy:true});
      syncVoteDom(pid,{up:res.up,down:res.down,mine:res.mine});
    }catch(e){
      if(user)message(e.status?e.message:'统计保存失败，请稍后重试。',true);
    }finally{
      votingSet.delete(pid);
      if(btn.isConnected)btn.disabled=false;
    }
    return;
  }
  const prev=voteState.get(pid)||{up:0,down:0,mine:0};
  const nextVote=prev.mine===clicked?0:clicked;
  votingSet.add(pid);
  btn.disabled=true;
  try{
    const res=await api('speech-vote',{paraId:pid,vote:nextVote});
    syncVoteDom(pid,{up:res.up,down:res.down,mine:res.mine});
  }catch(e){
    if(user)message(e.status?e.message:'评价保存失败，请稍后重试。',true);
  }finally{
    votingSet.delete(pid);
    if(btn.isConnected)btn.disabled=false;
  }
}
function speechPara(p){
  const v=liveVote(p);
  const meta=paraMeta.get(p.id);
  const text=meta?meta.text:p.text;
  const edited=meta?meta.edited:Boolean(p.edited);
  return `<div class="speechPara${edited?' isEdited':''}" data-para-id="${esc(p.id)}">
    <p class="paraBody">${esc(text)}</p>
    <div class="paraFoot">
      ${edited?'<span class="editedTag">已修改</span>':''}
      <div class="voteBar" role="group" aria-label="本段话术操作">
        ${isAdmin?`<button type="button" class="voteBtn voteEdit" data-action="editSpeech" data-para="${esc(p.id)}">${EDIT_ICON}<span>修改</span></button>`:''}
        <button type="button" class="voteBtn voteUp" data-action="vote" data-para="${esc(p.id)}" data-vote="1" aria-pressed="${v.mine===1}">${COPY_ICON}<span class="voteLabel">拷贝</span><b class="voteNum">${v.up}</b></button>
        <button type="button" class="voteBtn voteDown" data-action="vote" data-para="${esc(p.id)}" data-vote="-1" aria-pressed="${v.mine===-1}">${THUMB_DOWN}<span class="voteLabel">没用</span><b class="voteNum">${v.down}</b></button>
      </div>
    </div>
  </div>`;
}
function renderTypeScriptBlock(ts,{showTitle=false}={}){
  if(!ts?.sections?.length)return '';
  for(const sec of ts.sections)for(const p of sec.paragraphs)rememberVote(p);
  return `<div class="typeScriptBlock" data-type="${esc(ts.type)}">
    ${showTitle?`<h3 class="typeScriptHeading" data-type="${esc(ts.type)}">${esc(dual(ts.type))}</h3>`:''}
    ${ts.sections.map(sec=>`<section class="speechSection">
      <h4>${esc(sec.title)}</h4>
      <div class="paraList">${sec.paragraphs.map(p=>speechPara(p)).join('')}</div>
    </section>`).join('')}
  </div>`;
}
async function openGuide(){
  current=null;previewOrigin=null;
  const list=await api('guide');
  if(!staff||!user)return;
  const ctaText=(typeof list[0]?.parentCta==='string'&&list[0].parentCta.trim())?list[0].parentCta.trim():(parentCtaText||PARENT_TIP_DEFAULT);
  const ctaEditId=list[0]?.parentCtaEditId||'ROLE:CTA';
  const ctaEdited=Boolean(list[0]?.parentCtaEdited);
  parentCtaText=ctaText;
  paraMeta.set(ctaEditId,{text:ctaText,edited:ctaEdited,title:'家长端结果页底部引导文案（全部分型共用）'});
  for(const r of list){
    if(r.roleEditId){
      const full=r.practice?`${r.story}\n\n${r.practice}`:(r.story||'');
      paraMeta.set(r.roleEditId,{text:full,edited:Boolean(r.roleEdited),title:`${dual(r.type)} · 家长端分型说明`});
    }
  }
  draw(`<section class="guide">
    <div class="heroBand guideSticky"><div class="wrap guideBar">
      <div class="guideBarHead">${backIconBtn('back','返回','heroBackIcon compactBack')}<h1>分型说明</h1></div>
      <div class="filters heroFilters" role="navigation" aria-label="分型快捷导航">${list.map((r,i)=>`<button type="button" class="heroChip roleJump${i===0?' isActive':''}" data-action="jumpRole" data-value="${i}" data-type="${esc(r.type)}" aria-pressed="${i===0}">${esc(dual(r.type))}</button>`).join('')}</div>
    </div></div>
    <div class="pageBody"><div class="wrap">
      <section class="guideCtaCard" data-cta-edit="${esc(ctaEditId)}" aria-label="家长端底部引导文案">
        <div class="guideCtaHead">
          <div class="guideCtaTitle">
            <h2>家长端底部引导文案</h2>
            <span class="guideCtaScope">全部分型共用</span>
            ${ctaEdited?'<span class="editedTag">已修改</span>':''}
          </div>
          ${isAdmin?`<button type="button" class="voteBtn voteEdit" data-action="editSpeech" data-para="${esc(ctaEditId)}">${EDIT_ICON}<span>修改</span></button>`:''}
        </div>
        <p class="guideCtaText">${esc(ctaText)}</p>
      </section>
      ${list.map((r,i)=>`<article class="guideRole" id="guide-${i}" data-role="${esc(r.scene)}" data-type="${esc(r.type)}" tabindex="-1">
        <div class="portrait" data-role="${esc(r.scene)}"><div class="stage"><div class="art" aria-hidden="true" data-scene="${esc(r.scene)}"></div></div>
        <div class="portraitText"><h2>${esc(dual(r.type))}</h2><strong>${esc(r.theme)}</strong></div></div>
        <div class="storyText" data-role-edit="${esc(r.roleEditId||'')}">
          <div class="storyTextHead">
            <div class="storyTextTitle"><h3>家长端分型说明</h3>${r.roleEdited?'<span class="editedTag">已修改</span>':''}</div>
            ${isAdmin&&r.roleEditId?`<button type="button" class="voteBtn voteEdit" data-action="editSpeech" data-para="${esc(r.roleEditId)}">${EDIT_ICON}<span>修改</span></button>`:''}
          </div>
          <div class="storyTextBody">${storyParagraphsHtml(r.story,r.practice)}</div>
        </div>
        <div class="criteria"><h3>分型依据</h3><ul>${r.criteria.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></div>
        ${r.script?`<div class="guideScript"><h3>分型沟通话术</h3>${renderTypeScriptBlock(r.script)}</div>`:''}
      </article>`).join('')}
      <section class="criteria"><h2>多个方向同时符合时</h2>
      <p>2E（双重特殊）和迁移性障碍互斥，同时符合时保留迁移性障碍。规则依赖与能力方向（迁移性障碍、2E（双重特殊））均优先于语言性学习障碍，其中一项与语言性学习障碍同时符合时，先列规则依赖或能力方向，再列语言性学习障碍。</p>
      <p>其余组合中，规则依赖排在 2E（双重特殊）、迁移性障碍或语言性学习障碍之前；只有 2E（双重特殊）和注意力障碍时，2E（双重特殊）在前。早慧不再要求智商或高分，仅在其余五类方向均未命中时单列，不覆盖任何已命中的方向。</p>
      <p><strong>家长端单结果展示：</strong>当孩子同时命中两个分型时，家长端只展示其中一个——若两者置信度有明显高低（例如明确诊断/已核韦氏原件高于一般问卷推断），展示置信度更高的那个；若置信度相当，按「注意力障碍 → 迁移性障碍 → 早慧 → 2E（双重特殊） → 规则依赖 → 语言性学习障碍」顺序展示第一个。教师端仍完整保留两个分型，并把家长端展示的那项排在首位标注。</p></section>
    </div></div></section>`);
  $('#nav [data-action="guide"]').setAttribute('aria-current','page');
  navSync({view:'guide'});
  const setActive=idx=>{
    for(const b of $$('.guideSticky .roleJump')){
      const on=Number(b.dataset.value)===idx;
      b.classList.toggle('isActive',on);
      b.setAttribute('aria-pressed',String(on));
    }
  };
  const cards=$$('.guideRole');
  const obs=new IntersectionObserver(entries=>{
    const hit=entries.filter(e=>e.isIntersecting).sort((a,b)=>a.boundingClientRect.top-b.boundingClientRect.top)[0];
    if(hit){
      const idx=Number(hit.target.id.replace('guide-',''));
      if(!Number.isNaN(idx))setActive(idx);
    }
  },{rootMargin:'-120px 0px -65% 0px',threshold:0});
  cards.forEach(el=>obs.observe(el));
  onLeave=()=>obs.disconnect();
}
function filteredCatalog(){
  if(!catalogData)return {entries:[],paragraphs:[]};
  const tagById=Object.fromEntries(catalogData.tags.map(t=>[t.id,t]));
  const tokens=speechFilter.query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const reqTags=[...speechFilter.tags];
  const matchEntry=e=>{
    if(speechFilter.type!=='全部'&&!e.profileTypes.includes(speechFilter.type)&&!e.coreTypes.includes(speechFilter.type))return false;
    if(speechFilter.kind==='core'&&!e.coreTypes.length)return false;
    if(speechFilter.kind==='standalone'&&e.kind!=='standalone')return false;
    if(speechFilter.kind==='cross'&&e.kind!=='cross')return false;
    if(reqTags.length&&!reqTags.every(tid=>e.tagIds.includes(tid)))return false;
    if(tokens.length){
      const hay=[
        e.id,e.title,...e.profileTypes,...e.profileTypes.map(dual),
        ...e.tagIds.map(tid=>tagById[tid]?.label||''),
        ...e.paragraphs.map(p=>p.id+' '+p.text)
      ].join(' ').toLowerCase();
      if(!tokens.every(w=>hay.includes(w)))return false;
    }
    return true;
  };
  const entries=catalogData.entries.filter(matchEntry);
  // Build deduplicated canonical paragraph list for ranked views and exact vote totals
  const paraMap=new Map();
  for(const e of entries){
    for(const p of e.paragraphs){
      const v=liveVote(p);
      const existing=paraMap.get(p.id);
      if(!existing){
        paraMap.set(p.id,{
          id:p.id,text:p.text,edited:Boolean(p.edited),ownerEntryId:p.ownerEntryId,ownerEntryTitle:p.ownerEntryTitle,
          ownerParaIndex:p.ownerParaIndex,coreRefs:p.coreRefs||[],
          profileTypes:[...e.profileTypes],tagIds:[...e.tagIds],
          up:v.up,down:v.down,mine:v.mine
        });
      }else{
        for(const pt of e.profileTypes)if(!existing.profileTypes.includes(pt))existing.profileTypes.push(pt);
        for(const tid of e.tagIds)if(!existing.tagIds.includes(tid))existing.tagIds.push(tid);
      }
    }
  }
  const paragraphs=[...paraMap.values()];
  if(speechFilter.sort==='up'){
    paragraphs.sort((a,b)=>(b.up-a.up)||(a.down-b.down)||a.id.localeCompare(b.id));
  }else if(speechFilter.sort==='down'){
    paragraphs.sort((a,b)=>(b.down-a.down)||(a.up-b.up)||a.id.localeCompare(b.id));
  }else if(speechFilter.sort==='total'){
    paragraphs.sort((a,b)=>((b.up+b.down)-(a.up+a.down))||(b.up-a.up)||a.id.localeCompare(b.id));
  }
  return {entries,paragraphs,tagById};
}
function updateCatalogSummary(){
  const box=$('#catalogSummary');
  if(!box||!catalogData)return;
  const {entries,paragraphs}=filteredCatalog();
  let totalUp=0,totalDown=0;
  for(const p of paragraphs){
    const v=liveVote(p);
    totalUp+=v.up;totalDown+=v.down;
  }
  box.innerHTML=`<span>共 <b>${entries.length}</b> 条话术</span><span>共 <b>${paragraphs.length}</b> 段话术</span><span class="sumUp">拷贝(有用) <b>${totalUp}</b></span><span class="sumDown">没用 <b>${totalDown}</b></span>`;
}
function renderSpeechList(){
  const listEl=$('#speechList'),activeEl=$('#activeTagBar');
  if(!listEl||!catalogData)return;
  const {entries,paragraphs,tagById}=filteredCatalog();
  updateCatalogSummary();
  // Active tag filter bar
  const hasFilter=speechFilter.type!=='全部'||speechFilter.kind!=='全部'||speechFilter.tags.size>0||!!speechFilter.query.trim();
  if(activeEl){
    activeEl.hidden=!hasFilter;
    const pills=[];
    if(speechFilter.type!=='全部')pills.push(`<span class="activePill">分型：${esc(dual(speechFilter.type))}</span>`);
    if(speechFilter.kind!=='全部'){
      const kmap={core:'分型核心话术',standalone:'独立话术',cross:'交叉话术'};
      pills.push(`<span class="activePill">类型：${kmap[speechFilter.kind]}</span>`);
    }
    for(const tid of speechFilter.tags){
      pills.push(`<button type="button" class="activePill removable" data-action="spTag" data-value="${esc(tid)}">${esc(tagById[tid]?.label||tid)} ×</button>`);
    }
    if(speechFilter.query.trim())pills.push(`<span class="activePill">关键词：${esc(speechFilter.query.trim())}</span>`);
    activeEl.innerHTML=`<div class="activePills">${pills.join('')}</div>${button('清空筛选','spClear','plain')}`;
  }
  // Update cross-tag pill counts against current filtered entries
  const tagCounts=new Map();
  for(const e of entries)for(const tid of e.tagIds)tagCounts.set(tid,(tagCounts.get(tid)||0)+1);
  for(const pill of $$('.crossTagBtn')){
    const tid=pill.dataset.value,n=tagCounts.get(tid)||0,on=speechFilter.tags.has(tid);
    pill.setAttribute('aria-pressed',String(on));
    pill.querySelector('em').textContent=n;
    pill.classList.toggle('zero',!on&&n===0);
  }
  if(!paragraphs.length){
    listEl.innerHTML='<p class="muted emptyCatalog">当前筛选条件下没有匹配的话术段落，请调整分型、标签或关键词。</p>';
    return;
  }
  if(speechFilter.sort==='default'){
    listEl.innerHTML=entries.map(e=>`<article class="speechCard" data-entry-id="${esc(e.id)}">
      <div class="speechCardHead">
        <div class="speechCardMeta">
          <span class="entryCode">${esc(e.id)}</span>
          <span class="kindTag ${e.kind}">${e.kind==='cross'?'交叉话术':'独立话术'}</span>
          ${e.coreTypes.length?`<span class="kindTag core">分型核心 · ${esc(e.coreTypes.map(dual).join(' / '))}</span>`:''}
        </div>
        <h3>${esc(e.title)}</h3>
        <div class="tagRow">
          ${e.profileTypes.map(t=>`<button type="button" class="miniTag typeTag" data-action="spType" data-value="${esc(t)}">${esc(dual(t))}</button>`).join('')}
          ${e.tagIds.filter(tid=>!tid.startsWith('type:')).map(tid=>`<button type="button" class="miniTag ${speechFilter.tags.has(tid)?'on':''}" data-action="spTag" data-value="${esc(tid)}">${esc(tagById[tid]?.label||tid)}</button>`).join('')}
        </div>
      </div>
      <div class="paraList">${e.paragraphs.map(p=>speechPara(p)).join('')}</div>
    </article>`).join('');
  }else{
    const sortHint=speechFilter.sort==='up'?'按拷贝（有用）次数从高到低':speechFilter.sort==='down'?'按没用次数从高到低':'按总点击次数从高到低';
    listEl.innerHTML=`<p class="muted rankHint">${sortHint}</p>`+
      paragraphs.map((p,idx)=>`<article class="paraRankCard">
        <div class="rankHead">
          <span class="rankNum">#${idx+1}</span>
          <div class="rankInfo">
            <strong>${esc(p.ownerEntryTitle)}</strong>
            <div class="tagRow">
              ${p.profileTypes.map(t=>`<button type="button" class="miniTag typeTag" data-action="spType" data-value="${esc(t)}">${esc(dual(t))}</button>`).join('')}
              ${p.coreRefs.length?`<span class="kindTag core">分型核心</span>`:''}
              ${p.tagIds.filter(tid=>!tid.startsWith('type:')).slice(0,5).map(tid=>`<button type="button" class="miniTag ${speechFilter.tags.has(tid)?'on':''}" data-action="spTag" data-value="${esc(tid)}">${esc(tagById[tid]?.label||tid)}</button>`).join('')}
            </div>
          </div>
        </div>
        ${speechPara(p)}
      </article>`).join('');
  }
}
async function openSpeeches(){
  if(!staff||!user)return;
  current=null;previewOrigin=null;
  catalogData=await api('speeches');
  if(!staff||!user)return;
  for(const e of catalogData.entries)for(const p of e.paragraphs)rememberVote(p);
  const typeBtns=['全部',...catalogData.types].map(t=>`<button type="button" class="${t===speechFilter.type?'primary':'outline'}${t==='全部'?'':' roleJump'}" data-action="spType" data-value="${esc(t)}"${t==='全部'?'':` data-type="${esc(t)}"`} aria-pressed="${t===speechFilter.type}">${esc(t==='全部'?'全部分型':dual(t))}</button>`).join('');
  const kindBtns=[['全部','全部条目'],['core','分型核心话术'],['standalone','独立话术'],['cross','交叉话术']].map(([k,lbl])=>`<button type="button" class="${k===speechFilter.kind?'primary':'outline'}" data-action="spKind" data-value="${k}" aria-pressed="${k===speechFilter.kind}">${lbl}</button>`).join('');
  const sortBtns=[['default','默认顺序'],['up','按拷贝(有用)'],['down','按没用次数'],['total','按总点击']].map(([k,lbl])=>`<button type="button" class="${k===speechFilter.sort?'primary':'outline'}" data-action="spSort" data-value="${k}" aria-pressed="${k===speechFilter.sort}">${lbl}</button>`).join('');
  const catGroups=['trait','goal','advice','stage'].map(cat=>{
    const list=catalogData.tags.filter(t=>t.category===cat);
    if(!list.length)return '';
    return `<div class="crossCatGroup"><small>${CAT_LABELS[cat]}</small><div class="crossTagRow">${list.map(t=>`<button type="button" class="crossTagBtn" data-action="spTag" data-value="${esc(t.id)}" aria-pressed="${speechFilter.tags.has(t.id)}" title="${esc(t.desc)}">${esc(t.label)} <em>0</em></button>`).join('')}</div></div>`;
  }).join('');
  draw(`<section class="speechCatalog">
    <div class="cmdBand"><div class="wrap">
      <div class="line catalogTop"><div class="cmdTitle">${backIconBtn('back','返回','cmdBackIcon')}<h1>话术清单</h1></div><div id="catalogSummary" class="catalogSummary"></div></div>
    </div></div>
    <div class="pageBody"><div class="wrap catalogLayout">
      <aside class="catalogRail" aria-label="话术筛选条件">
        <div class="railBlock"><div class="numberBox">${SEARCH_ICON}<input id="speechSearch" type="search" aria-label="搜索话术清单" placeholder="搜索正文、标签或编号" autocomplete="off" value="${esc(speechFilter.query)}"></div></div>
        <div class="railBlock"><span class="controlLabel">排序方式</span><div class="segGroup" role="group" aria-label="排序方式">${sortBtns}</div></div>
        <div class="railBlock"><span class="controlLabel">分型方向</span><div class="segGroup" role="group" aria-label="按分型筛选">${typeBtns}</div></div>
        <div class="railBlock"><span class="controlLabel">条目类型</span><div class="segGroup" role="group" aria-label="按条目类型筛选">${kindBtns}</div></div>
        <details class="crossDrawer" ${speechFilter.tags.size?'open':''}><summary>交叉标签筛选（多选交集）</summary><div class="crossGrid">${catGroups}</div></details>
      </aside>
      <div class="catalogMain">
        <div id="activeTagBar" class="activeTagBar" hidden></div>
        <div id="speechList" class="speechList"></div>
      </div>
    </div></div>
  </section>`);
  $('#nav [data-action="speeches"]').setAttribute('aria-current','page');
  navSync({view:'speeches'});
  const searchEl=$('#speechSearch');
  searchEl.addEventListener('input',()=>{speechFilter.query=searchEl.value;renderSpeechList()});
  renderSpeechList();
}
function newForm(mode='current'){
  if(!staff&&user)void flushActivity(false,activeChildName);
  answers={scale:'four-v2',scores:{},detail:{},goals:[],diagnoses:[]};
  surveyMode=mode;
  surveyNickname=mode==='other'?'':(activeChildName||user||'');
  actDraftSec=0;
  started=true;files=[];verified.clear();requestId=crypto.randomUUID();step=0;edit()
}
const input=(key,title,type='text',props='')=>`<label>${title}<input name="${key}" type="${type}" value="${esc(answers[key])}" ${props}></label>`;
const symbols={
 child:'M15.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0M4.5 21v-2a7.5 6 0 0 1 15 0v2Z',
 school:'M2 9l10-6 10 6H2m3 3v6m7-6v6m7-6v6M2 21h20',
 grades:'M4 19h16M5 15v-4m7 4V5m7 10V8',
 report:'M6 3h8l4 4v14H6ZM14 3v5h4M9 12h6m-6 4h4',
 art:'M3 4h18v16H3ZM3 16l5-5 4 4 3-3 6 6M16 8a1 1 0 1 1-2 0 1 1 0 1 1 2 0'
}
const chapter=(title,body,icon='')=>`<section class="chapter"><h2>${icon?`<span class="iconWell" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="${symbols[icon]}"/></svg></span>`:''}${title}</h2>${body}</section>`;
function choice(key,title,options=opts[key],multi=false){
  const v=answers[key];
  return `<fieldset class="question q-${key}"><legend>${title}</legend><div class="options n${options.length}${multi?' multi':' seg'}">${options.map(t=>`<label><input type="${multi?'checkbox':'radio'}" name="${key}" value="${esc(t)}" ${(multi?v?.includes(t):v===t)?'checked':''}><span>${esc(t)}</span></label>`).join('')}</div></fieldset>`
}
function pick(list,selected,placeholder,suffix=''){
  return '<option value="">'+placeholder+'</option>'+list.map(v=>'<option value="'+esc(v)+'"'+
    (String(v)===String(selected)?' selected':'')+'>'+esc(v)+suffix+'</option>').join('')
}
function birthdayLimits(){
  const now=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'numeric',day:'numeric'});
  const parts=Object.fromEntries(now.formatToParts(new Date()).map(p=>[p.type,Number(p.value)]));
  const cutoff=years=>{
    const year=parts.year-years,month=parts.month;
    return Date.UTC(year,month-1,Math.min(parts.day,new Date(Date.UTC(year,month,0)).getUTCDate()))
  };
  return [cutoff(form.identity.maxAge+1)+86400000,cutoff(form.identity.minAge)]
}
function identityFields(){
  const f=form.identity;
  const grades=Object.entries(f.grade).map(([group,values])=>'<optgroup label="'+esc(group)+'">'+
    values.map(v=>'<option'+(v===answers.grade?' selected':'')+'>'+esc(v)+'</option>').join('')+'</optgroup>').join('');
  return '<div class="grid identity"><fieldset class="birth"><legend>出生日期</legend><div>'+
    ['年','月','日'].map((v,i)=>'<select aria-label="出生'+v+'" data-birth="'+i+'"></select>').join('')+
    '</div></fieldset><label>性别<select name="sex">'+pick(f.sex,answers.sex,'请选择')+'</select></label>'+
    '<label>年级或幼儿园班级<select name="grade"><option value="">请选择</option>'+grades+'</select></label></div>'
}
function syncBirthday(){
  const [year,month,day]=$$('[data-birth]');
  const [lo,hi]=birthdayLimits();
  const first=new Date(lo),last=new Date(hi);
  const range=(x,y)=>Array.from({length:y-x+1},(_,i)=>i+x);
  const parts=answers.dob?.split('-').map(Number)||[];
  if(!year.options.length){
    year.innerHTML=pick(range(first.getUTCFullYear(),last.getUTCFullYear()).reverse(),parts[0],'年',' 年')
  }
  const y=+year.value;
  const m0=y===first.getUTCFullYear()?first.getUTCMonth()+1:1;
  const m1=y===last.getUTCFullYear()?last.getUTCMonth()+1:12;
  month.innerHTML=pick(y?range(m0,m1):[],month.options.length?month.value:parts[1],'月',' 月');
  month.disabled=!y;
  const m=+month.value;
  const d0=Math.max(1,1+(lo-Date.UTC(y,m-1,1))/86400000);
  const d1=Math.min(new Date(Date.UTC(y,m,0)).getUTCDate(),1+(hi-Date.UTC(y,m-1,1))/86400000);
  const current=day.options.length?day.value:parts[2];
  if(document.activeElement!==day||!day.options.length)
    day.innerHTML=pick(m?range(d0,d1):[],current,'日',' 日');
  day.disabled=!m;
  if(y&&m&&day.value)answers.dob=[y,String(m).padStart(2,'0'),day.value.padStart(2,'0')].join('-');
  else delete answers.dob
}
function studyTime(){
  return '<fieldset class="studyTime"><legend>工作日课后学习时长</legend><div class="options seg n6">'+
    form.identity.afterHours.map(h=>'<label><input name="minutes" type="radio" value="'+(h*60)+'"'+
      (answers.minutes===h*60?' checked':'')+'><span>'+h+' 小时</span></label>').join('')+'</div></fieldset>'
}
function basics(){
  const nickField=`<div class="nickRow"><label>孩子昵称<input name="childNickname" type="text" maxlength="28" value="${esc(surveyNickname)}" placeholder="${surveyMode==='other'?'请输入另一位孩子的昵称':'请输入孩子昵称'}" autocomplete="off"></label><small class="fieldHint">${surveyMode==='other'?'请填写另一位孩子的昵称，提交后将独立保存，不影响原有孩子的记录。':'如需给其他孩子评测，可直接修改为该孩子昵称。'}</small></div>`;
  const subjects=[['math','数学'],['chinese','语文']].map(([k,t])=>choice(k,t,opts.grades)+
    `<div id="${k}Points" class="grid" ${answers[k]===opts.grades[5]?'':'hidden'}>${input(k+'Score',t+'常见得分','number','step="any" min="0"')}${input(k+'Full',t+'满分','number','step="any" min="1"')}</div>`).join('');
  return chapter('孩子的基本信息',nickField+identityFields()+choice('hand','惯用手'),'child')
   +chapter('学校与学习时间',choice('schoolType','学校类型')+choice('schoolLevel','学校水平')+studyTime(),'school')
   +chapter('最近一学期的成绩','<p class="muted">每科选最常见的分数段。非百分制或成绩波动大时，可填写得分和满分。</p>'+subjects+choice('quiz','数学课堂小测'),'grades')
}
function currentItems(){
  const {tasks,remove,contexts}=form.revision;
  return form.items.filter(({id})=>!remove.includes(id)&&!Object.keys(tasks).some(k=>id===k+'Life'))
    .map(x=>tasks[x.id]?{...x,text:tasks[x.id],choices:contexts,task:true}:
      x.id==='logic'?{...x,text:'孩子有多喜欢找规律、靠逻辑推理过关的游戏？'}:x)
}
function grouped(render,list=items){
  const sections={calc:'数学学习',read:'读写、理解与记忆',mood:'情绪与日常规则',start:'开始、专注与完成',absorb:'兴趣与投入',talk:'同伴互动'};
  const groups=[];
  list.forEach((x,i)=>{
    if(sections[x.id])groups.push({title:sections[x.id],rows:[]});
    groups.at(-1).rows.push(render(x,i))
  });
  return groups.map(g=>chapter(g.title,g.rows.join(''))).join('')
}
const four=d=>['four-v1','four-v2'].includes(d.scale);
function ratingLabel(d,n,id){
  if(n==null)return '不清楚';
  if(!four(d))return n+' 分';
  const {labels,frequency}=form.revision;
  return labels[id==='logic'?'logic':frequency.includes(id)?'frequency':'difficulty'][n-1]
}
function displayReason(t){
  const keys={'兴趣专注':'absorb','反复做':'repeat','逻辑兴趣':'logic','对话回应':'talk','话题转换':'topic','协商玩法':'negotiate','不参与游戏':'refuse'};
  return t.replace(/(兴趣专注|反复做|逻辑兴趣|对话回应|话题转换|协商玩法|不参与游戏)(选了“| )(没有|偶尔|经常|严重)/g,
    (_,title,sep,label)=>title+sep+ratingLabel({scale:'four-v1'},form.revision.labels.difficulty.indexOf(label)+1,keys[title]))
}
function ratings(){
  return `<p class="muted">按近三个月的表现选择，拿不准时选“不清楚”。专注时间不计手机、电视或音频。</p>
  <div id="count" aria-live="polite"></div>${grouped((x,i)=>{
    const n=answers.scores[x.id],pos=POSITIVE_ITEMS.has(x.id)?1:0;
    return `<fieldset class="rating" id="r${i}" data-pos="${pos}"><legend><span>${i+1}.</span> ${esc(x.text)}</legend>
      <div class="scale">${[1,2,3,4,null].map(k=>`<label${k===null?' class="unknown"':` data-lv="${k}"`}><input type="radio" name="rate_${x.id}" value="${k}" ${n===k?'checked':''}><span>${ratingLabel(answers,k,x.id)}</span></label>`).join('')}</div>
      ${x.choices.length?`<div class="parts" ${n>=3?'':'hidden'}><small>${x.task?'哪些任务会这样？':'符合的表现'}（可多选）</small>${x.choices.map(z=>`<label><input type="checkbox" name="opt_${x.id}" value="${esc(z)}" ${answers.detail[x.id]?.includes(z)?'checked':''}>${esc(z)}</label>`).join('')}</div>`:''}
      </fieldset>`
  })}`
}
function counter(){if($('#count'))$('#count').textContent='已答 '+Object.keys(answers.scores).length+' / '+items.length}
function drop(k,title){return `<label class="drop" data-kind="${k}"><b>${title}</b><span>点击选择或拖入文件</span><input aria-label="${title}" type="file" data-kind="${k}" accept="image/*,.pdf,.doc,.docx,.zip" ${k==='report'?'multiple':''}></label><div id="${k}List"></div>`}
function attachments(){
  return `${chapter('已有评估',`${choice('attention','是否进行过注意缺陷多动障碍（ADHD）评估')}
  ${choice('diagnoses','是否进行过其他诊断或评估（可多选）',opts.diagnoses,true)}
  ${input('med','用药名称或固定干预项目（选填）','text','maxlength="200"')}
  `,'report')}
  ${chapter('评估报告与韦氏分数页（选填）',`
  <p>材料均可选。支持 JPG、PNG、HEIC、WebP、PDF、Word 和 ZIP，单份最多 32 MB，合计最多 8 份、64 MB。PDF 最多 24 页。压缩包请勿加密或嵌套。</p>
  ${drop('report','上传评估报告或韦氏分数页')}
  <details ${answers.age||answers.low||answers.high||answers.iq||answers.lowName||answers.highName?'open':''}><summary>做过韦氏测评但没有报告，可手填</summary>
  <div class="grid">${input('age','测评时年龄（岁）','number','min="2" max="30" step="any"')}${input('iq','总智商','number','min="30" max="200"')}</div>
  ${[['low','最低'],['high','最高']].map(([k,n])=>`<div class="grid">${input(k+'Name',n+'项名称','text','placeholder="例如 工作记忆" maxlength="30"')}${input(k,n+'项指数分','number','min="30" max="170"')}</div>`).join('')}</details>
  `,'grades')}
  ${chapter('近期作品（选填）',`
  ${drop('art','上传一件绘画、模型等作品')}`,'art')}
  ${box('accept','同意教学团队保存和查阅答卷及材料，由第三方评测服务处理答卷选项、已确认的指标和作品图片。',answers.accept)}`
}
function reportLocation(part){
  return [part.member?'文件 '+part.member:'',part.page?'第 '+part.page+' 页':part.location].filter(Boolean).join(' · ')
}
function fileList(){
  for(const k of ['report','art']){
    if(!$('#'+k+'List'))return;
    $('#'+k+'List').innerHTML=files.filter(f=>f.kind===k).map(f=>`<div class="uploaded"><div class="line"><b>${esc(f.name)}</b>${button('移除','discard','plain',f.id)}</div>
      ${k==='art'?'':f.parts.map((p,i)=>{
        const desc=[...Object.entries(p.indices).map(([key,v])=>key+' '+v),...p.flags,...(p.observations||[])].join('，');
        const location=reportLocation(p)||(f.parts.length>1?'文件 '+(i+1):'');
        return `<p>${location?esc(location)+' · ':''}${esc(desc)||'没有可自动采用的项目，原件已保留给老师。'}</p>${desc?box('proof_'+f.id+':'+i,'与这份报告一致，纳入分析',verified.has(f.id+':'+i)):''}`
      }).join('')}</div>`).join('')
  }
}
function severityLevel(d,n){
  if(n==null)return 0;
  if(four(d))return Math.min(4,Math.max(1,Number(n)));
  return n<=2?1:n<=5?2:n<=7?3:4;
}
function renderDiagCard(a,x,i,teacherMode){
  const n=a.scores[x.id],lv=severityLevel(a,n),pos=POSITIVE_ITEMS.has(x.id)?1:0;
  const v=a.detail?.[x.id]||[],label=ratingLabel(a,n,x.id);
  const detail=v.length
    ?`<div class="detailTags">${v.map(t=>`<span class="detailTag">${esc(t)}</span>`).join('')}</div>`
    :'<span class="detailDash" aria-hidden="true">—</span>';
  return `<div class="scoreline diagRow" data-lv="${lv}" data-pos="${pos}">
    <span class="diagNo">${String(i+1).padStart(2,'0')}</span>
    <span class="sevBadge" data-lv="${lv}" data-pos="${pos}">
      <i class="sevMeter" aria-hidden="true"><span></span><span></span><span></span><span></span></i>
      <strong>${esc(label)}</strong>
    </span>
    <span class="diagQ">${esc(x.text)}</span>
    <div class="diagDetail">${detail}</div>
  </div>`;
}
function summary(d){
  const nick=surveyNickname.trim()||user;
  const fields={dob:'出生日期',sex:'性别',grade:'年级',hand:'惯用手',schoolType:'学校类型',schoolLevel:'学校水平',minutes:'课后时长',math:'数学',chinese:'语文',quiz:'数学小测',goals:'家庭期望',attention:'ADHD 评估',diagnoses:'其他诊断',med:'用药或干预',age:'测评年龄',iq:'总智商',lowName:'最低项',low:'最低分',highName:'最高项',high:'最高分'};
  const cells=[`<div class="specCell"><dt>孩子昵称</dt><dd>${esc(nick)}</dd></div>`,...Object.entries(fields).map(([k,t])=>{
    let val=k==='minutes'&&d[k]?d[k]/60+' 小时':d[k];
    if(!val&&val!==0||Array.isArray(val)&&!val.length)return '';
    if(val===opts.grades[5])val=d[k+'Score']+' / '+d[k+'Full'];
    return `<div class="specCell"><dt>${t}</dt><dd>${esc(Array.isArray(val)?val.join('、'):val)}</dd></div>`;
  }).filter(Boolean)].join('');
  return `<div class="specBoard"><dl class="specBoardGrid">${cells}</dl></div><details class="summaryDetails"><summary>查看 ${items.length} 项选择与细节</summary><div class="diagTable">${items.map((x,i)=>renderDiagCard(d,x,i,false)).join('')}</div></details>`
}
function review(){
  const nick=surveyNickname.trim()||user;
  const exists=familyChildren.some(c=>c.name.toLowerCase()===nick.toLowerCase());
  let noticeText='';
  if(exists){
    noticeText=familyChildren.length>1
      ?`本次评测将作为「${nick}」的新一次记录保存，不影响其他孩子的记录。`
      :`本次评测将作为「${nick}」的新一次记录保存。`;
  }else if(familyChildren.length>0){
    noticeText=`本次评测将为「${nick}」新建独立档案，不会覆盖已有孩子的记录。`;
  }else if(nick.toLowerCase()!==user.toLowerCase()){
    noticeText=`本次评测将保存至「${nick}」名下。`;
  }
  const notice=noticeText?`<p class="submitNotice">${esc(noticeText)}</p>`:'';
  return `${notice}${chapter('已填信息',summary(answers),'child')}`
  +chapter(`附带材料（${files.length}）`,files.map(f=>`<p>${esc(f.name)} · ${f.kind==='report'?'确认 '+f.parts.filter((_,i)=>verified.has(f.id+':'+i)).length+' 份提取结果':'作品'}</p>`).join('')||'<p class="muted">未上传材料</p>','report')

}
function edit(){
  const body=[basics,ratings,()=>choice('goals','您最希望孩子有哪些进步？（选 1～2 项）',opts.goals,true),attachments,review];
  const labels=['基本信息','日常表现','家庭期望','评估材料','核对提交'];
  draw(`<div class="workspace">
    <div class="stepBand"><div class="wrap narrow">
      <nav class="progress" aria-label="填写进度">${labels.map((x,i)=>`<button type="button" aria-label="第 ${i+1} 步 ${x}" data-action="goto" data-value="${i}" ${i>step?'disabled':''} ${i===step?'aria-current="step"':''}><span>${i<step?'✓':i+1}</span><b>${x}</b></button>`).join('')}</nav>
    </div><div class="progressRail" data-step="${step+1}" aria-hidden="true"><i></i></div></div>
    <div class="pageBody"><div class="wrap narrow"><form id="survey" class="surveySheet" novalidate><div class="surveyHead"><h1>${titles[step]}</h1></div>${body[step]()}
    <div class="actions">${button(step?'上一步':'返回','prev','outline')}<button type="submit" class="primary">${step===4?'提交评测':'下一步'}</button></div></form></div></div>
  </div>`);
  if(step===0){syncBirthday();if(surveyMode==='other'&&!surveyNickname)$('[name="childNickname"]')?.focus({preventScroll:true})}
  if(step===2)limitGoals();
  fileList();counter();
  navSync({view:'survey',step});
}
function limitGoals(){
  const full=answers.goals.length>=2;
  for(const el of $$('[name="goals"]'))el.disabled=full&&!el.checked
}
function missing(name,msg){
 const el=$('[name="'+name+'"]');
 const det=el?.closest('details');if(det)det.open=true;
 const target=el?.closest('fieldset,.check')||el;
 target?.classList.add('invalid');target?.scrollIntoView({block:'center'});el?.focus({preventScroll:true});throw Error(msg)
}
function missingBirth(){
  const target=$('[data-birth]').closest('fieldset');
  target.classList.add('invalid');
  target.scrollIntoView({block:'center'});
  throw Error('请选完整的出生日期。')
}
function next(){
 if(step===0){
  const nick=surveyNickname.trim();
  if(!nick||nick.length>28)missing('childNickname','请填写孩子昵称（1～28 字）。');
  if(!answers.dob)missingBirth();
  for(const k of ['sex','grade','hand','schoolType','schoolLevel','minutes','math','chinese','quiz']){
    if(!answers[k])missing(k,'请完成此项选择。');
    if(answers[k]===opts.grades[5]){
      if(!(Number.isFinite(answers[k+'Score'])&&answers[k+'Score']>=0))missing(k+'Score','请填写有效得分。');
      if(!(Number.isFinite(answers[k+'Full'])&&answers[k+'Full']>=1&&answers[k+'Full']<=10000))missing(k+'Full','满分应在 1～10000 之间。');
      if(answers[k+'Score']>answers[k+'Full'])missing(k+'Score','得分不能高于满分。')
    }
  }
 }
 if(step===1)for(const x of items){
   if(!(x.id in answers.scores))missing('rate_'+x.id,'请选一项，拿不准时选“不清楚”。');
   if(answers.scores[x.id]>=3&&x.choices.length&&!answers.detail[x.id]?.length)
     missing('opt_'+x.id,x.task?'请选择学习任务、生活任务或两项都选。':'请至少勾选一项符合的表现。')
 }
 if(step===2&&!(answers.goals.length>=1&&answers.goals.length<=2))missing('goals','请选择 1～2 项家庭期望。');
 if(step===3){
   if(!answers.attention)missing('attention','请按最近一次评估选择，未评估可以选“不清楚”。');
   const numCheck=(k,lo,hi,label,intOnly=false)=>{
     const el=$('[name="'+k+'"]');
     if(el&&el.value!==''&&!Number.isFinite(answers[k]))missing(k,`请填写有效的${label}。`);
     if(answers[k]!=null){
       if(!Number.isFinite(answers[k])||answers[k]<lo||answers[k]>hi)missing(k,`${label}应在 ${lo}～${hi} 之间。`);
       if(intOnly&&!Number.isInteger(answers[k]))missing(k,`${label}请填写整数。`);
     }
   };
   numCheck('age',2,30,'测评年龄');
   numCheck('iq',30,200,'总智商',true);
   numCheck('low',30,170,'最低项指数分',true);
   numCheck('high',30,170,'最高项指数分',true);
   if(answers.high!=null&&answers.low!=null&&answers.high<answers.low)
     missing('high','最高项指数分不能低于最低项指数分。');
   if(!answers.accept)missing('accept','请确认是否同意保存答卷和材料。');
 }
 if(step<4){step++;edit();return}
 return submit()
}
async function submit(){
  message('正在核对评分和材料，请稍候…');
  tickActivity();
  const nick=surveyNickname.trim();
  const otherTarget=nick&&nick.toLowerCase()!==user.toLowerCase();
  const savedAccum=actAccum,savedDraft=actDraftSec;
  const activeSeconds=Math.min(7200,otherTarget?actDraftSec:actAccum);
  if(otherTarget)actDraftSec=0;else actAccum=0;
  let saved;
  try{
    saved=await api('submit',{answers,nickname:nick,files:files.map(f=>f.id),verified:[...verified],requestId,activeSeconds});
  }catch(e){
    actAccum=savedAccum;actDraftSec=savedDraft;throw e
  }
  if(saved.name)user=saved.name;
  activeChildName=saved.name||nick||user;
  actVisitSentAt.delete(activeChildName.toLowerCase());
  started=false;answers=null;files=[];actDraftSec=0;
  embedNotify('submitted',{recordId:saved.id,name:activeChildName});
  await home(null,{replace:true});message('评测已提交。');
}
async function upload(kind,list){
 if(!answers.accept)missing('accept','请先勾选下方材料使用授权，再上传文件。');
 const a=Array.from(list);
 if(kind==='art'&&(a.length>1||files.some(f=>f.kind==='art')))throw Error('一次请选一件作品，替换前请移除旧文件。');
 if(files.length+a.length>8||[...a,...files].reduce((n,x)=>n+x.size,0)>64*1024*1024)throw Error('最多 8 份，合计不超过 64 MB。');
 for(const f of a){
   if(f.size===0)throw Error('文件为空，请重新选择有效文件。');
   if(f.size>32*1024*1024)throw Error('单份文件不能超过 32 MB。');
   const fd=new FormData();fd.append('file',f);fd.append('kind',kind);fd.append('scale',answers.scale);fd.append('guardian',answers.accept);
   message('正在处理 '+f.name+'…');
   files.push(await api('file',fd));fileList();
 }
 message('')
}
main.addEventListener('input',e=>{
 const el=e.target;if(!el.closest('#survey')||el.type==='file')return;
 if(live.classList.contains("error")){clearTimeout(window.liveTimer);message("")}
 el.closest('.invalid')?.classList.remove('invalid');
 if(el.hasAttribute('data-birth')){syncBirthday();return}
 const k=el.name;
 if(k==='childNickname'){
  surveyNickname=el.value;
  const badge=$('#acct .name');
  if(badge&&!staff&&started)badge.textContent=surveyNickname.trim()||'新孩子评测';
  return
 }
 if(k==='minutes'){answers.minutes=Number(el.value);return}
 if(k.startsWith('rate_')){
  const id=k.slice(5),v=JSON.parse(el.value);answers.scores[id]=v;
  const p=el.closest('fieldset').querySelector('.parts');
  if(p){p.hidden=!(v>=3);if(p.hidden){p.querySelectorAll('input').forEach(c=>c.checked=false);delete answers.detail[id]}}
  counter()
 }else if(k.startsWith('proof_')){
  if(el.checked)verified.add(k.slice(6));else verified.delete(k.slice(6))
 }else if(k.startsWith('opt_')||['goals','diagnoses'].includes(k)){
  const list=$$('input[name="'+k+'"]:checked').map(x=>x.value)
  if(k.startsWith('opt_'))answers.detail[k.slice(4)]=list;else answers[k]=list;
  if(k==='goals')limitGoals()
 }else{
  if(el.type==='number'&&el.value==='')delete answers[k];
  else answers[k]=el.type==='checkbox'?el.checked:el.type==='number'?el.valueAsNumber:el.value;
  if(k==='math'||k==='chinese'){
   const hide=el.value!==opts.grades[5];$('#'+k+'Points').hidden=hide;
   if(hide)for(const n of ['Score','Full']){delete answers[k+n];const inp=$('[name="'+k+n+'"]');if(inp){inp.value='';inp.classList.remove('invalid')}}
  }
 }
})

let current,recordTab='answers',answerFilter='all';
const readPayload=(id,scopeOverride=null)=>{
  const scope=scopeOverride||activeRecordScope||(staff?queryScope(phone):{});
  return {...(id?{id}:{}),teacher:staff,...scope};
};
const filePayload=c=>({...readPayload(c.id),...(c.familyPreview?{familyPreview:true}:{})});
let previewOrigin;
async function openFamilyView(id,scopeOverride=null,{standalone=false}={}){
  stopScriptJob();
  const origin=previewOrigin||{id,top:window.scrollY};
  const c=await api('read',{...readPayload(id,scopeOverride),familyPreview:true});
  if(!c.familyPreview)throw Error('请刷新后重新打开家长视图。');
  if(scopeOverride)activeRecordScope=scopeOverride;
  previewOrigin=origin;
  current=c;
  if(typeof c.parentCta==='string'&&c.parentCta.trim())parentCtaText=c.parentCta.trim();
  const hideBack=embedMode&&standalone;
  draw(`<section class="family" data-family-preview="1">
    <div class="heroBand familyStage"><div class="wrap">
      <div class="line heroHead"><div class="recordNameGroup">${hideBack?'':backIconBtn('closeFamily','返回列表','heroBackIcon')}<h1>${esc(c.name)}</h1></div><span class="heroTag">家长视图预览</span></div>
      ${portraits(c.roles,true,{parentTip:true,ctaText:c.parentCta||parentCtaText})}
    </div></div></section>`);
  navSync({view:'familyView',id:c.id});
  $('#nav [data-action=closeFamily]')?.focus({preventScroll:true})
}
async function closeFamilyView(){
  const origin=previewOrigin;
  previewOrigin=null;
  await home();
  if(!origin||!user)return;
  const target=$$('.roster [data-action=familyView]').find(b=>b.dataset.value===origin.id);
  if(target){
    window.scrollTo(0,origin.top);target.focus({preventScroll:true});
    if(target.getBoundingClientRect().top<0||target.getBoundingClientRect().bottom>innerHeight)
      target.scrollIntoView({block:'center'})
  }
}
async function readRecord(id,section,documentType,scopeOverride=null){
  stopScriptJob(id);
  const next=await api('read',readPayload(id,scopeOverride));
  if(scopeOverride)activeRecordScope=scopeOverride;
  else if(staff&&!activeRecordScope)activeRecordScope=null;
  current=next;
  recordTab=staff?(section||'result'):'answers';
  answerFilter='all';
  await displayRecord(documentType)
}
function stopScriptJob(keepId){
  if(scriptJob&&scriptJob.id!==keepId){scriptJob.ctrl.abort();scriptJob=null}
}
function renderStudentScriptInner(script){
  if(!script||!script.supported)return '';
  const items=script.items||[];
  for(const item of items)for(const p of item.paragraphs||[])rememberVote(p);
  const paraTotal=items.reduce((sum,it)=>sum+(it.paragraphs?.length||0),0);
  const tags=script.matchedTags||[];
  const body=items.length
    ?items.map(item=>`<article class="scriptItem">
      <div class="scriptItemHead">
        <h4>${esc(item.shortTitle)}</h4>
        <div class="scriptBadges">
          <span class="confBadge conf-${esc(item.highGrade||'medium')}">${esc(item.gradeLabel||'高·中')}</span>
          <span class="miniTag static">${esc(item.tagLabel)}</span>
        </div>
      </div>
      ${item.evidence?.length?`<div class="evidenceBox"><small>家长量表依据</small><ul>${item.evidence.map(ev=>`<li>${esc(ev)}</li>`).join('')}</ul>${item.reason?`<p class="muted">${esc(item.reason)}</p>`:''}</div>`:''}
      <div class="paraList">${(item.paragraphs||[]).map(p=>speechPara(p)).join('')}</div>
    </article>`).join('')
    :'<p class="muted">暂无专项解读话术。</p>';
  return `<div class="line scriptHeader">
    <div><h3>专项解读</h3><small>共 ${items.length} 组 / ${paraTotal} 段${script.partial?' · 少量标签暂未返回，可点右侧重新生成补全':''}</small></div>
    ${canUseChat()?button('重新生成','regenScript','outline'):''}
  </div>
  ${tags.length?`<details class="matchedTagsDrawer"><summary>本次参与评估的标签（${tags.length} 项）</summary><div class="tagRow">${tags.map(t=>`<span class="miniTag static ${t.highlighted?'hi':''}" title="${esc((t.signals||[]).join('；'))}">${esc(t.label)}</span>`).join('')}</div></details>`:''}
  <div class="scriptItems">${body}</div>`;
}
function renderScriptLoading(regen){
  const label=regen?'正在重新生成本生专项解读，请稍候…':'正在结合家长量表匹配本生专属话术，请稍候…';
  return `<div class="scriptLoading" role="status" aria-live="polite">
    <div class="scriptScanBar" aria-hidden="true"><i></i></div>
    <div class="scriptLoadRow">
      <div class="specOrb" aria-hidden="true">
        <span class="specRing specRingA"></span>
        <span class="specRing specRingB"></span>
        <span class="specCore"></span>
      </div>
      <div class="scriptLoadMeta">
        <div class="scriptLoadTitle">
          <h3>专项解读</h3>
          <span class="liveStatePill"><i></i>${regen?'更新中':'分析中'}</span>
        </div>
        <p>${label}</p>
      </div>
    </div>
    <div class="scriptSkeleton" aria-hidden="true">
      <span class="skLine skShort"></span>
      <span class="skLine skFull"></span>
      <span class="skLine skMid"></span>
    </div>
  </div>`;
}
function syncScriptTabIndicator(c){
  const btn=$('.recordNav [data-action="section"][data-value="script"]');
  if(!btn)return;
  const busyNow=Boolean(c&&scriptJob?.id===c.id);
  btn.classList.toggle('isBusy',busyNow);
  btn.setAttribute('aria-busy',String(busyNow));
}
function scriptBody(c){
  if(!staff||c.familyPreview)return '';
  let inner='';
  if(c.studentScriptError){
    inner=`<div class="scriptError"><h3>专项解读</h3><p>${esc(c.studentScriptError)}</p>${button('点击重试','retryScript','outline')}</div>`;
  }else if(c.studentScript?.supported&&scriptJob?.id!==c.id){
    inner=renderStudentScriptInner(c.studentScript);
  }else{
    inner=renderScriptLoading(scriptJob?.id===c.id&&scriptJob.regen);
  }
  return `<section id="studentScriptSlot" class="studentScriptSection scriptTabPane">${inner}</section>`;
}
async function loadStudentScript(c,regenerate=false){
  if(!staff||!user||c.familyPreview)return;
  if(!regenerate&&scriptJob?.id===c.id)return;
  stopScriptJob();
  const ctrl=new AbortController();
  scriptJob={id:c.id,ctrl,regen:regenerate};
  c.studentScriptError='';
  c.studentScriptPending=true;
  c.studentScriptRetryRegen=regenerate;
  const paint=()=>{
    if(current?.id!==c.id)return;
    syncScriptTabIndicator(c);
    if(recordTab!=='script')return;
    const slot=$('#studentScriptSlot');
    if(!slot)return;
    if(c.studentScriptError){
      slot.innerHTML=`<div class="scriptError"><h3>专项解读</h3><p>${esc(c.studentScriptError)}</p>${button('点击重试','retryScript','outline')}</div>`;
    }else if(c.studentScript?.supported&&scriptJob?.id!==c.id){
      slot.innerHTML=renderStudentScriptInner(c.studentScript);
    }else{
      slot.innerHTML=renderScriptLoading(regenerate);
    }
  };
  paint();
  try{
    const res=await api('script',{...readPayload(c.id),...(regenerate?{regenerate:true}:{})},false,ctrl.signal);
    if(scriptJob?.ctrl===ctrl)scriptJob=null;
    if(current?.id!==c.id)return;
    c.studentScript=res;
    c.studentScriptPending=false;
    c.studentScriptError='';
    if(!res.supported){
      syncScriptTabIndicator(c);
      if(!$('.report'))return;
      if(recordTab==='script'){recordTab='result';await displayRecord()}
      else $('[data-action="section"][data-value="script"]')?.remove();
      return;
    }
    paint();
  }catch(e){
    if(scriptJob?.ctrl===ctrl)scriptJob=null;
    if(e.name==='AbortError'||current?.id!==c.id)return;
    c.studentScriptPending=false;
    c.studentScriptError=e.status?e.message:'话术暂时无法生成，请稍后重试。';
    paint();
  }
}
function externalContextCard(ext){
  if(!ext)return '';
  const tags=Array.isArray(ext.tags)?ext.tags.filter(Boolean):[];
  const fields=ext.displayFields&&typeof ext.displayFields==='object'?Object.entries(ext.displayFields):[];
  if(!tags.length&&!fields.length)return '';
  return `<section class="insightCard extContextCard" aria-label="外部档案补充">
    <div class="extContextHead"><h3>外部档案补充</h3>${tags.length?`<div class="extTagRow">${tags.map(t=>`<span class="miniTag static">${esc(t)}</span>`).join('')}</div>`:''}</div>
    ${fields.length?`<dl class="extFieldGrid">${fields.map(([k,v])=>`<div class="extField"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`:''}
  </section>`;
}
function resultBody(c){
  if(!staff)return '';
  const r=c.result;
  const roleCards=`<section class="resultPortraits" aria-label="分型结果">${portraits(c.roles,true,{teacherMarks:true})}</section>`;
  const extCard=externalContextCard(c.externalContext);
  const part1=c.typeScripts?.length
    ?`<section class="resultSpeeches"><h2>分型沟通话术</h2>${c.typeScripts.map(ts=>renderTypeScriptBlock(ts,{showTitle:true})).join('')}</section>`
    :'';
  const hasFacts=r.facts.length||r.flags.length;
  const factsCard=hasFacts?`<section class="insightCard factsSection"><h3>这次较明显的表现</h3>
    ${r.facts.length?`<ul class="factList">${r.facts.map(f=>`<li>${esc(displayReason(f).replace(/^(.+?) (\d+) 分（\1）$/,'$1 $2 分'))}</li>`).join('')}</ul>`:''}
    ${r.flags.map(t=>`<p class="note">${esc(t)}</p>`).join('')}</section>`:'';
  return `${roleCards}${extCard}${factsCard}${part1}`
}
function fullForm(c){
 const teacherMode=staff&&!c.familyPreview;
 const a=c.answers;
 const list=a.scale==='four-v2'?items:form.items;
 const isFour=four(a);
 const sections={calc:'数学学习',read:'读写、理解与记忆',mood:'情绪与日常规则',start:'开始、专注与完成',absorb:'兴趣与投入',talk:'同伴互动'};
 const domains=[];
 const counts={4:0,3:0,2:0,1:0,0:0};
 let highTotal=0;
 list.forEach((x,i)=>{
   if(sections[x.id])domains.push({title:sections[x.id],items:[]});
   const n=a.scores[x.id],lv=severityLevel(a,n),pos=POSITIVE_ITEMS.has(x.id)?1:0;
   counts[lv]=(counts[lv]||0)+1;
   if(lv>=3&&!pos)highTotal++;
   domains.at(-1).items.push({x,i,lv,pos});
 });
 const answered=Object.values(a.scores).filter(n=>n!=null).length;
 const onlyHigh=answerFilter==='high';
 const distHtml=isFour
   ?`<div class="distPills">
      ${counts[4]?`<span class="distPill" data-lv="4"><i></i>严重 <b>${counts[4]}</b></span>`:''}
      ${counts[3]?`<span class="distPill" data-lv="3"><i></i>经常 <b>${counts[3]}</b></span>`:''}
      ${counts[2]?`<span class="distPill" data-lv="2"><i></i>偶尔 <b>${counts[2]}</b></span>`:''}
      ${counts[1]?`<span class="distPill" data-lv="1"><i></i>没有 <b>${counts[1]}</b></span>`:''}
    </div>`
   :`<div class="distPills">
      ${counts[4]?`<span class="distPill" data-lv="4"><i></i>8–10 分 <b>${counts[4]}</b></span>`:''}
      ${counts[3]?`<span class="distPill" data-lv="3"><i></i>6–7 分 <b>${counts[3]}</b></span>`:''}
    </div>`;
 const filterHtml=highTotal?`<div class="diagFilter" role="group" aria-label="筛选答卷表现">
   <button type="button" class="${!onlyHigh?'primary':'outline'}" data-action="ansFilter" data-value="all" aria-pressed="${!onlyHigh}">全部 ${list.length}</button>
   <button type="button" class="${onlyHigh?'primary':'outline'}" data-action="ansFilter" data-value="high" aria-pressed="${onlyHigh}">突出项 ${highTotal}</button>
 </div>`:'';
 const domainHtml=domains.map((g,idx)=>{
   const visible=onlyHigh?g.items.filter(it=>it.lv>=3&&!it.pos):g.items;
   if(!visible.length)return '';
   const highInGroup=g.items.filter(it=>it.lv>=3&&!it.pos).length;
   return `<section class="domainBlock">
     <div class="domainHead">
       <span class="domainIdx">${String(idx+1).padStart(2,'0')}</span>
       <h3>${esc(g.title)}</h3>
       <span class="domainStat${highInGroup?' hasAlert':''}">${highInGroup?highInGroup+' 项突出':'平稳'}</span>
     </div>
     <div class="diagTable">${visible.map(it=>renderDiagCard(a,it.x,it.i,teacherMode)).join('')}</div>
   </section>`;
 }).join('');
 const ratings=`<section class="diagBoard">
   <div class="diagToolbar">
     <div class="diagTitleRow"><h2>学习与日常表现</h2><span class="diagRatio">${answered} / ${list.length}</span>${distHtml}</div>
     ${filterHtml}
   </div>
   ${domainHtml||'<p class="muted emptyState">当前筛选下没有突出表现项。</p>'}
 </section>`;
 if(c.scaleOnly)return ratings;
 const grade=k=>a[k]===opts.grades[5]?a[k+'Score']+' / '+a[k+'Full']:a[k];
 const cell=(title,val,hi=false,span=false)=>{
   const value=Array.isArray(val)?val.join('、'):val;
   const empty=value===''||value==null;
   const show=value===0?'0':(empty?'—':value);
   return `<div class="specCell${empty?' isEmpty':''}${hi?' isKpi':''}${span?' span2':''}"><dt>${esc(title)}</dt><dd>${esc(show)}</dd></div>`;
 };
 const afterMin=a.minutes==null?null:(a.minutes%60?a.minutes+' 分钟':a.minutes/60+' 小时');
 const coreCells=[
   cell('出生日期',teacherMode?birthText(a.dob||c.archive?.dob,c.at):a.dob),
   cell('性别',a.sex),
   cell('年级',a.grade),
   cell('惯用手',a.hand),
   cell('学校类型',a.schoolType),
   cell('学校水平',a.schoolLevel),
   cell('数学成绩',grade('math'),true),
   cell('语文成绩',grade('chinese'),true),
   cell('数学课堂小测',a.quiz,false,a.hours==null),
   ...(a.hours!=null?[cell('校内学习（小时）',a.hours)]:[]),
   cell('课后学习时长',afterMin),
   cell('ADHD 评估',a.attention),
 ].join('');
 const goalsList=Array.isArray(a.goals)?a.goals:(a.goals?[a.goals]:[]);
 const dxRaw=a.diagnoses?a.diagnoses:a.sources;
 const dxList=Array.isArray(dxRaw)?dxRaw:(dxRaw?[dxRaw]:[]);
 const extraTokens=[];
 if(a.med)extraTokens.push(['用药/干预',a.med]);
 if(teacherMode||['age','iq','low','high','lowName','highName'].some(k=>a[k])){
   if(a.age!=null&&a.age!=='')extraTokens.push(['测评年龄',a.age]);
   if(a.iq!=null&&a.iq!=='')extraTokens.push(['总智商',a.iq]);
   if(a.highName||a.high!=null)extraTokens.push(['最高项',[a.highName,a.high].filter(x=>x!=null&&x!=='').join(' ')]);
   if(a.lowName||a.low!=null)extraTokens.push(['最低项',[a.lowName,a.low].filter(x=>x!=null&&x!=='').join(' ')]);
 }
 if(a.solo)extraTokens.push(['作品方式',a.solo]);
 if(a.artTime!=null&&a.artTime!=='')extraTokens.push(['作品用时',a.artTime+' 分钟']);
 const hasStrip=goalsList.length||dxList.length||extraTokens.length;
 const stripHtml=hasStrip?`<div class="specMetaStrip">
   ${goalsList.length?`<div class="stripGroup"><span class="stripLabel">家庭期望</span><div class="goalTags">${goalsList.map(g=>`<span class="goalTag">${esc(g)}</span>`).join('')}</div></div>`:''}
   ${dxList.length?`<div class="stripGroup"><span class="stripLabel">${a.diagnoses?(a.diagnoses.includes('ADHD')?'已有诊断':'其他诊断'):'已有评估'}</span><div class="dxTags">${dxList.map(d=>`<span class="dxTag">${esc(d)}</span>`).join('')}</div></div>`:''}
   ${extraTokens.length?`<div class="stripGroup"><span class="stripLabel">补充指标</span><div class="inlineTokens">${extraTokens.map(([k,v])=>`<span class="inlineToken"><em>${esc(k)}</em><b>${esc(v)}</b></span>`).join('')}</div></div>`:''}
 </div>`:'';
 const specBoard=`<section class="specBoard" aria-label="基本信息与学习情况">
   <dl class="specBoardGrid">${coreCells}</dl>
   ${stripHtml}
 </section>`;
 return `${specBoard}${ratings}`;
}
function scoreReason(c,indices){
  const scores=Object.entries(indices||{}).sort((a,b)=>b[1]-a[1]);
  if(scores.length<2||c.result.steps?.ability==='conflict')return '';
  const confirmed=c.verifiedReports?.some(p=>Object.keys(p.indices).length===scores.length&&scores.every(([k,v])=>p.indices[k]===v));
  if(!confirmed)return '';
  const [hi,max]=scores[0],[lo,min]=scores.at(-1),gap=max-min;
  const full=['言语理解','工作记忆','加工速度'].every(k=>k in indices)&&
    (scores.length===4&&'知觉推理'in indices||scores.length===5&&'视觉空间'in indices&&'流体推理'in indices);
  const mean=scores.reduce((sum,[,v])=>sum+v,0)/scores.length;
  const explain=(kind,text)=>`<div class="reason"><strong>${esc(dual(kind))}</strong><p>${esc(text)}</p></div>`;
  if(c.result.types.includes('边缘智力')&&full&&max<100&&mean<90)
    return explain('边缘智力',`${scores.length} 项主指数均低于 100 分，最高的${hi}为 ${max} 分。主指数平均为 ${+mean.toFixed(2)} 分，低于 90 分。`);
  if(c.result.types.includes('2E')&&gap>=20)
    return explain('2E',`${hi}最高，得 ${max} 分。${lo}最低，得 ${min} 分。两项相差 ${gap} 分，达到 20 分的分型条件。`);
  return ''
}
function paperNotes(c,f){
  const lines=(f.lines||[]).map(line=>`<p>${esc(line)}</p>`).join('');
  if(f.kind==='art'){
    const pages=f.parts?.some(w=>w.location||w.valid)?f.parts:c.works||[];
    return lines+pages.map((w,i)=>{
      const label=pages.length>1?`<h4>${esc(w.location||('第 '+(i+1)+' 页'))}</h4>`:'';
      if(!w.valid)return label+'<p>本页未提取到可用的作品信息。</p>';
      const observed=w.observation?`<p>${esc(w.observation)}</p>`:'';
      const facts=[`结构复杂度 ${w.complexity}/10`,`细节丰富度 ${w.detail}/10`,...(w.features||[])];
      return label+observed+`<small class="workFacts">${facts.map(t=>`<span>${esc(t)}</span>`).join('')}</small>`
    }).join('')
  }
  return lines+(f.parts||[]).map(p=>{
    const reason=scoreReason(c,p.indices);
    const text=[...Object.entries(p.indices||{}).map(pair=>pair.join(' ')),...(p.flags||[]),...(p.observations||[])].join('　');
    return (text?`<p class="indexValues">${esc([reportLocation(p),text].filter(Boolean).join(' · '))}</p>`:'')+reason
  }).join('')
}
function importedMaterials(c){
  const parts=c.verifiedReports.map((p,i)=>{
    const name=Object.keys(p.indices).length?'韦氏分项':'评估结论';
    return `<article class="doc"><h3>${name}${c.verifiedReports.length>1?' '+(i+1):''}</h3>
      <div class="fileLines">${paperNotes(c,{kind:'report',parts:[p]})}</div></article>`
  });
  for(const w of c.works){
    parts.push(`<article class="doc"><h3>作品记录</h3>
      <p>结构复杂度 ${esc(w.complexity)}/10　细节丰富度 ${esc(w.detail)}/10</p>
      </article>`)
  }
  if(!c.files.length)return parts.join('')||'<p>本次没有可核对的作品或报告记录。</p>';
  const groups=[['report','评估报告','份'],['art','孩子的作品','件']].map(([kind,title,unit])=>{
    const entries=c.files.filter(f=>f.kind===kind);
    if(!entries.length)return '';
    const tiles=entries.map((f,i)=>{
      const n=c.files.indexOf(f);
      const number=f.name.match(/(?:报告|作品)(\d+)\./)?.[1]||i+1;
      const label=(kind==='report'?'报告':'作品')+' '+number;
      const count=f.pages>1?`<small>${f.pages} 页</small>`:'';
      const tag=[f.dx?'诊断':'',f.iq?'智测':''].filter(Boolean).join(' · ');
      return `<button type="button" class="materialThumb" data-index="${n}" aria-pressed="false" title="${esc(f.name)}" aria-label="查看${label} ${esc(tag)}">
        <span class="thumbImage"><span>加载中…</span>${count}</span>
        <span class="thumbLabel"><span class="thumbTitle">${label}</span>${tag?`<em>${tag}</em>`:''}</span></button>`
    }).join('');
    return `<section class="materialGroup"><div class="materialGroupHead"><h3>${title}</h3><small>${entries.length} ${unit}</small></div><div class="thumbGrid">${tiles}</div></section>`
  }).join('');
  return `<div class="mediaWorkspace"><div class="originals">${groups}</div><div id="inlineViewer" class="inlineViewer" hidden></div></div>${parts.length?`<div class="extractedNotes"><h3>本次分型使用的记录</h3>${parts.join('')}</div>`:''}`
}

// Inline media viewer mounted directly below the thumbnail strip. Releases object URLs on leave.
function inlineViewer(host){
  host.innerHTML=`<div class="viewerHead">
      <div class="viewerMeta"><b id="photoTitle"></b><span class="viewerCounter" hidden><button type="button" id="prevFile" aria-label="上一件">←</button><span id="fileNumber"></span><button type="button" id="nextFile" aria-label="下一件">→</button></span></div>
      <div class="viewerTools"><div id="pageTools" hidden><button type="button" id="prevSheet">上一页</button><span id="sheetNumber"></span><button type="button" id="nextSheet">下一页</button></div>
        <button type="button" id="zoomPhoto">放大</button><div id="downloadOriginal"></div></div>
    </div>
    <div class="viewerStage" aria-live="polite"></div>`;
  const stage=$('.viewerStage',host), zoom=$('#zoomPhoto',host);
  let at=-1,page=1,entries=[],active,turn=0,readPage,onSelect=null;
  function release(){
    turn++;readPage?.abort();stage.replaceChildren();
    if(active)URL.revokeObjectURL(active);
    active=null
  }
  function fit(enlarge,x=.5,y=.5){
    const img=stage.querySelector('img');
    stage.classList.toggle('large',enlarge);
    zoom.textContent=enlarge?'还原':'放大';
    if(img){
      stage.scrollLeft=enlarge?x*img.width-stage.clientWidth/2:0;
      stage.scrollTop=enlarge?y*img.height-stage.clientHeight/2:0
    }
  }
  async function show(index,p=1){
    const entry=entries[index];
    if(!entry||p<1||p>(entry.pages||1))return;
    release();at=index;page=p;fit(false);zoom.disabled=true;
    host.hidden=false;
    onSelect?.(index);
    const version=turn;
    $('#photoTitle',host).textContent=entry.title||entry.name;
    $('#downloadOriginal',host).innerHTML=entry.id?button('下载原件','download','plain',entry.id):'';
    $('#prevFile',host).disabled=!index;$('#nextFile',host).disabled=index===entries.length-1;
    $('#fileNumber',host).textContent=(index+1)+' / '+entries.length;
    $('.viewerCounter',host).hidden=entries.length<2;
    $('#pageTools',host).hidden=!(entry.pages>1);
    $('#sheetNumber',host).textContent=p+' / '+entry.pages;
    $('#prevSheet',host).disabled=p===1;$('#nextSheet',host).disabled=p===entry.pages;
    stage.textContent='加载中…';
    const stale=()=>turn!==version||!host.isConnected;
    try{
      readPage=new AbortController();
      const source=await entry.src(p,readPage.signal);
      if(stale())return;
      const img=new Image();
      img.alt=entry.name+(entry.pages>1?' 第 '+p+' 页':'');
      img.src=typeof source==='string'?source:(active=URL.createObjectURL(source));
      await img.decode();
      if(stale())return;
      stage.replaceChildren(img);zoom.disabled=false;
      img.onclick=e=>fit(!stage.classList.contains('large'),e.offsetX/img.width,e.offsetY/img.height)
    }catch(e){
      if(stale())return;
      stage.textContent='无法显示这张图。';
      const retry=document.createElement('button');
      retry.type='button';retry.textContent='重新加载';retry.onclick=()=>show(index,p);stage.append(retry)
    }
  }
  zoom.onclick=()=>fit(!stage.classList.contains('large'));
  $('#prevFile',host).onclick=()=>show(at-1);$('#nextFile',host).onclick=()=>show(at+1);
  $('#prevSheet',host).onclick=()=>show(at,page-1);$('#nextSheet',host).onclick=()=>show(at,page+1);
  const onKey=e=>{
    if(!host.isConnected||host.hidden||/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName||''))return;
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
      const next=at+(e.key==='ArrowLeft'?-1:1);
      if(next>=0&&next<entries.length){e.preventDefault();show(next)}
    }else if(e.key==='PageUp'||e.key==='PageDown'){
      const next=page+(e.key==='PageUp'?-1:1);
      if(next>=1&&next<=(entries[at]?.pages||1)){e.preventDefault();show(at,next)}
    }
  };
  document.addEventListener('keydown',onKey);
  return {
    setEntries(list,selectCb){entries=list;onSelect=selectCb},
    show,
    dispose(){document.removeEventListener('keydown',onKey);release();entries=[]}
  }
}

function loadOriginals(c,documentType){
  const host=$('#inlineViewer');
  const tiles=$$('.materialThumb'),urls=[];
  if(!host||!tiles.length)return;
  const viewer=inlineViewer(host);
  const stop=new AbortController(),queue=new Set();
  const base=readPayload(c.id);
  let loading=0;
  const entries=tiles.map(tile=>{
    const f=c.files[Number(tile.dataset.index)];
    return {...f,src:async(p,signal)=>{
      const data=await api('read',{...base,file:f.id,view:p},true,signal);
      return data.slice(0,data.size,f.view==='pdf'?'image/jpeg':f.view)
    }}
  });
  function markActive(index){
    tiles.forEach((t,i)=>{
      const active=i===index;
      t.classList.toggle('isActive',active);
      t.setAttribute('aria-pressed',String(active));
    })
  }
  viewer.setEntries(entries,markActive);
  async function thumbnail(tile){
    const f=c.files[Number(tile.dataset.index)],box=tile.querySelector('.thumbImage');
    tile.removeAttribute('data-failed');
    box.firstElementChild.textContent='加载中…';
    try{
      const data=await api('read',{...base,file:f.id,view:1,thumbnail:true},true,stop.signal);
      if(!tile.isConnected)return;
      const image=new Image();image.alt='';
      image.src=URL.createObjectURL(data.slice(0,data.size,'image/jpeg'));urls.push(image.src);
      await image.decode();
      if(tile.isConnected)box.firstElementChild.replaceWith(image)
    }catch(e){
      if(!tile.isConnected)return;
      tile.dataset.failed='1';box.firstElementChild.textContent='点击重试'
    }
  }
  function pump(){
    while(queue.size&&loading<2&&!stop.signal.aborted){
      const tile=queue.values().next().value;
      queue.delete(tile);observer.unobserve(tile);loading++;
      thumbnail(tile).finally(()=>{loading--;pump()})
    }
  }
  const observer=new IntersectionObserver(changes=>{
    for(const item of changes){
      if(item.isIntersecting)queue.add(item.target);
      else queue.delete(item.target)
    }
    pump()
  },{rootMargin:'140px'});
  tiles.forEach((tile,i)=>{
    observer.observe(tile);
    tile.onclick=()=>{
      if(tile.dataset.failed){queue.add(tile);pump()}
      viewer.show(i)
    }
  });
  onLeave=()=>{
    observer.disconnect();queue.clear();stop.abort();viewer.dispose();
    for(const url of urls)URL.revokeObjectURL(url)
  };
  const targetIdx=entries.findIndex(e=>documentType&&e[documentType]);
  const initial=targetIdx>=0?targetIdx:0;
  viewer.show(initial);
  if(targetIdx>=0)requestAnimationFrame(()=>{
    const selected=tiles[targetIdx];
    if(selected?.isConnected)selected.scrollIntoView({block:'nearest'})
  })
}
function documents(c){
 const teacherMode=staff&&!c.familyPreview;
  if(teacherMode&&(c.materialGallery||c.archive))return importedMaterials(c);
  if(!c.files.length)return '<p>这次没有上传附件。</p>';
  const sorted=[...c.files].sort((a,b)=>a.kind.localeCompare(b.kind));
  const hasVisual=sorted.some(f=>teacherMode&&f.kind==='report'||f.kind==='art');
  const cards=sorted.map(f=>{
    const notes=teacherMode?paperNotes(c,f):'';
    const isVisual=teacherMode&&f.kind==='report'||f.kind==='art';
    return `<article class="doc" data-doc-index="${c.files.indexOf(f)}"><div class="line"><h3><small>${f.kind==='art'?'孩子的作品':'评估报告'}</small>${esc(f.name)}</h3>${button('下载文件','download','outline',f.id)}</div>
      ${isVisual?`<div class="docExcerpts" data-file-index="${c.files.indexOf(f)}"></div>`:''}
      ${notes?`<div class="fileLines">${notes}</div>`:''}</article>`
  }).join('');
  return `${hasVisual?'<div class="mediaWorkspace"><div id="docThumbStrip" class="originals docThumbStrip"></div><div id="inlineViewer" class="inlineViewer" hidden></div></div>':''}<div class="docMetaList">${cards}</div>`
}
async function loadDocuments(c){
 const teacherMode=staff&&!c.familyPreview;
  const base=filePayload(c);
  const host=$('#inlineViewer'),strip=$('#docThumbStrip');
  if(!host||!strip)return;
  const viewer=inlineViewer(host),stop=new AbortController(),urls=[];
  const entries=[],tiles=[];
  onLeave=()=>{stop.abort();viewer.dispose();urls.forEach(u=>URL.revokeObjectURL(u))};
  function markActive(index){
    tiles.forEach((t,i)=>{
      const active=i===index;
      t.classList.toggle('isActive',active);
      t.setAttribute('aria-pressed',String(active));
    })
  }
  viewer.setEntries(entries,markActive);
  function addTile(thumbSrc,f,title,src,pages=1){
    const index=entries.length;
    entries.push({id:f.id,name:f.name,title,pages,src:typeof src==='function'?src:()=>src});
    const tile=document.createElement('button');
    tile.type='button';tile.className='materialThumb';tile.setAttribute('aria-pressed','false');
    tile.title=title;tile.setAttribute('aria-label','查看 '+title);
    const box=document.createElement('span');box.className='thumbImage';
    const img=document.createElement('img');img.alt='';img.src=thumbSrc;box.append(img);
    if(pages>1){const tag=document.createElement('small');tag.textContent=pages+' 页';box.append(tag)}
    const lbl=document.createElement('span');lbl.className='thumbLabel';
    const titleSpan=document.createElement('span');titleSpan.className='thumbTitle';titleSpan.textContent=title;
    lbl.append(titleSpan);
    tile.append(box,lbl);
    tile.onclick=()=>viewer.show(index);
    tiles.push(tile);strip.append(tile);
    if(index===0)viewer.show(0);
  }
  const sorted=[...c.files].sort((a,b)=>a.kind.localeCompare(b.kind));
  for(const f of sorted){
    if(stop.signal.aborted||!strip.isConnected)return;
    const isVisual=teacherMode&&f.kind==='report'||f.kind==='art';
    if(!isVisual)continue;
    const idx=c.files.indexOf(f),req={...base,file:f.id};
    const slot=$(`.docExcerpts[data-file-index="${idx}"]`);
    try{
      if(teacherMode&&f.kind==='report'){
        const pages=await api('read',{...req,preview:true},false,stop.signal);
        if(!strip.isConnected)return;
        let imgCount=0;
        for(const v of pages){
          const loc=[v.member?`文件 ${v.member}`:'',v.page?`第 ${v.page} 页`:'原文',...v.flags,...(v.observations||[])].filter(Boolean).join(' · ');
          if(v.image){
            imgCount++;
            const src=`data:image/jpeg;base64,${v.image}`;
            addTile(src,f,`${f.name}${pages.length>1?' · '+(v.page?`第${v.page}页`:`页${imgCount}`):''}`,src,1)
          }else if(v.excerpt&&slot){
            const fig=document.createElement('figure');fig.className='docExcerpt';
            fig.innerHTML=`<figcaption>${esc(loc)}</figcaption><pre>${esc(v.excerpt)}</pre>`;
            slot.append(fig)
          }
        }
        if(!pages.length&&slot)slot.innerHTML='<p class="muted">未定位到分项或诊断页，可下载原件查看。</p>';
        continue
      }
      const pages=f.pages||f.parts?.length||1;
      const page=async(n,signal,thumbnail=false)=>{
        const data=await api('read',{...req,workPage:n,...(thumbnail?{thumbnail:true}:{})},true,signal);
        return data.slice(0,data.size,'image/jpeg')
      };
      const data=await page(1,stop.signal,true);
      if(!strip.isConnected)return;
      const thumbUrl=URL.createObjectURL(data);urls.push(thumbUrl);
      addTile(thumbUrl,f,f.name,page,pages)
    }catch(e){
      if(slot?.isConnected)slot.innerHTML=button('重新加载预览','section','outline','files')
    }
  }
}
async function displayRecord(documentType){
 const c=current,teacherMode=staff&&!c.familyPreview;
 const hasScript=teacherMode&&(c.studentScript?.supported||c.studentScriptPending||c.studentScriptError||scriptJob?.id===c.id);
 const sections=c.scaleOnly?{answers:'历史量表'}:{...(teacherMode?{result:'评测结果',...(hasScript?{script:'专项解读'}:{})}:{}),answers:'完整答卷',files:'作品与报告'};
 if(!Object.hasOwn(sections,recordTab))recordTab=teacherMode?'result':'answers';
 const back=c.familyPreview?backIconBtn('familyView','返回家长视图','heroBackIcon',c.id):backIconBtn('home','返回记录','heroBackIcon');
 const imported=teacherMode&&(c.materialGallery||c.archive);
 const amount=c.files.length;
 const r=c.result;
 const extraEvidence=teacherMode&&r?r.evidence.filter(t=>!r.steps?.checks?.some(x=>x.reason===t)):[];
 const roleBadges=teacherMode
   ?(r.types.map((x,idx)=>{
     const sub=x==='2E'?twiceText(r.twicePair):'';
     const showParent=r.types.length>1&&idx===0;
     const titleParts=[];
     if(showParent)titleParts.push('家长端展示此分型');
     if(x==='2E'&&r.twicePair?.detail)titleParts.push(r.twicePair.detail);
     const title=titleParts.length?` title="${esc(titleParts.join(' · '))}"`:'';
     return `<span class="resultRole${sub?' hasTwice':''}${showParent?' isParentShown':''}" data-type="${esc(x)}"${title}><span>${esc(dual(x))}</span>${showParent?'<em class="parentTag">家长端展示</em>':''}${sub?`<em class="roleSub">${esc(sub)}</em>`:''}</span>`;
   }).join('')||'<span class="resultRole">再观察几个具体情境</span>')
   :(c.roles?.map(x=>`<span class="resultRole" data-role="${esc(x.scene)}">${esc(x.name)}</span>`).join('')||'');
 const hist=teacherMode&&Array.isArray(c.recordHistory)?c.recordHistory:[];
 const histPicker=hist.length>1
   ?`<label class="historyPicker"><span class="srOnly">切换历次评测</span><select class="historySelect" data-action="switchRecord">${hist.map((h,idx)=>{
     const num=hist.length-idx;
     const sub=[h.grade,h.types?.length?h.types.map(t=>typeLabel(t,h.twicePair)).join(' / '):''].filter(Boolean).join(' · ');
     return `<option value="${esc(h.id)}"${h.id===c.id?' selected':''}>第 ${num} 次${idx===0?'（最新）':''} · ${esc(dt(h.at))}${sub?' · '+esc(sub):''}</option>`;
   }).join('')}</select></label>`
   :`<span>${dt(c.at)}</span>`;
 const eng=teacherMode&&c.engagement?c.engagement:null;
 const engageMeta=eng
   ?`<span class="heroMetrics"><span class="heroMetric" title="家长在线使用分型页面的累计时长"><em>家长在线</em><b>${esc(fmtDuration(eng.onlineSeconds))}</b></span><span class="heroMetric" title="家长访问结果页的累计次数"><em>访问结果</em><b>${esc(fmtVisits(eng.resultVisits))}</b></span></span>`
   :'';
 const paneBody=recordTab==='answers'?fullForm(c):recordTab==='files'?documents(c):recordTab==='script'?scriptBody(c):resultBody(c);
 draw(`<section class="report ${teacherMode?'teacherRecord':'familyReport'}">
   <div class="heroBand recordHero"><div class="wrap">
     <div class="recordHeroBar">
       <div class="recordHeroLeft">
         <div class="recordTitleLine">
           <div class="recordNameGroup">
             ${back}
             <h1>${esc(c.name)}</h1>
           </div>
           <p class="recordMeta">${histPicker}${c.scaleOnly?'':`<span>${amount} 份材料</span>`}${engageMeta}</p>
         </div>
       </div>
       ${roleBadges?`<div class="heroRoles">${roleBadges}</div>`:''}
     </div>
     ${extraEvidence.length?`<div class="heroEvidence">${extraEvidence.map(t=>`<p>${esc(displayReason(t))}</p>`).join('')}</div>`:''}
     <div class="recordNav darkTabs" ${c.scaleOnly?'hidden':''}>${Object.entries(sections).map(([k,title])=>{const busyTab=k==='script'&&scriptJob?.id===c.id;return `<button data-action="section" data-value="${k}" aria-pressed="${k===recordTab}"${busyTab?' class="isBusy" aria-busy="true"':''}><span>${title}</span>${k==='script'?'<i class="tabPrism" aria-hidden="true"></i>':''}</button>`}).join('')}</div>
   </div></div>
   <div class="pageBody"><div class="wrap"><div id="pane">${paneBody}</div>
   ${!teacherMode&&!staff&&!c.scaleOnly?button('删除本次记录及附件','remove','danger',c.id):''}</div></div>
 </section>`);
 if(teacherMode)navSync({view:'record',id:c.id,tab:recordTab});
 if(teacherMode&&c.studentScriptPending&&!c.studentScriptError&&scriptJob?.id!==c.id)void loadStudentScript(c,false);
 if(recordTab==='files'&&!imported)loadDocuments(c);
 if(recordTab==='files'&&imported&&amount)loadOriginals(c,documentType)
}
async function run(fn){
 if(busy)return;busy=true;message('');clearTimeout(window.liveTimer);
 const active=main.firstElementChild;
 if(active)active.inert=true;
 nav.inert=true;
 let failure;
 try{await fn()}catch(e){
   const offline=e.message==='Failed to fetch'||(e instanceof TypeError&&staff&&$('#login'));
   failure=offline?new Error('连接中断，请检查网络后重试。'):e;
 }finally{busy=false;if(active)active.inert=false;nav.inert=false;if(failure)active?.querySelector('.invalid select:has(option[value=""]:checked),select.invalid,input.invalid,.invalid .parts:not([hidden]) input,.invalid input')?.focus({preventScroll:true})}
 if(failure){
   const field=$('#loginError');
   if(field){if(field.textContent!==failure.message)showLoginError(failure)}
   else message(failure.message,true);
 }
}
let searchRun=0;
async function search(value,restoreId){
  value=String(value??'').trim();
  const field=$('#search input'),clr=$('#clearPhone');
  if(field&&field.value!==value)field.value=value;
  if(clr)clr.hidden=!value;
  const turn=++searchRun, panel=$('#rows'), badge=$('#rosterCount');
  phone=value;historyRows=[];panel.textContent=value?'正在查找…':'正在读取最近评测…';
  if(!navPop&&panel.isConnected)navSync({view:'home',phone:value},{replace:true});
  if(badge){badge.classList.remove('daily');badge.textContent=value?'正在查找…':'正在读取…'}
  try{
    const res=await api('history',{teacher:true,...queryScope(value)});
    if(turn!==searchRun||!panel.isConnected)return;
    historyRows=res.rows;
    const heading=value?'查询结果':'最近评测';
    const count=historyRows.length+' 位孩子';
    if(badge){badge.classList.add('daily');badge.textContent=heading+' · '+count}
    panel.innerHTML=(value||historyRows.length?rows():'<p class="muted emptyState">还没有评测记录。</p>');
    if(restoreId){
      const target=Array.from(panel.querySelectorAll('[data-action=read]')).find(b=>b.dataset.value===restoreId);
      if(target){target.focus({preventScroll:true});target.scrollIntoView({block:'center'})}
    }
  }catch(e){
    if(turn!==searchRun||!panel.isConnected)return;
    if(badge){badge.classList.remove('daily');badge.textContent='暂时无法读取'}
    panel.textContent=e.status?e.message:'连接中断，请检查网络后重试。';
    const retry=document.createElement('button');
    retry.type='button';retry.textContent='重试';
    retry.onclick=()=>search(value,restoreId);
    panel.append(retry)
  }
}
function resolveEmbedTarget(cfg,resMeta={}){
  if(cfg.externalChildId)return {id:cfg.recordId||'',scope:{externalChildId:cfg.externalChildId}};
  if(cfg.recordId)return {id:cfg.recordId,scope:{ssoDirect:true}};
  if(resMeta.externalChildId)return {id:'',scope:{externalChildId:resMeta.externalChildId}};
  if(resMeta.latestRecordId)return {id:resMeta.latestRecordId,scope:{ssoDirect:true}};
  return null;
}
async function navigateEmbedded(cfg,resMeta={}){
  const view=cfg.view||'';
  embedActiveView=view;
  const tab=cfg.tab||'result';
  if(!staff){
    if(view==='survey'){
      const h=await api('history',{});
      familyChildren=Array.isArray(h.children)?h.children:[];
      activeChildName=user;
      newForm('current');
      return true;
    }
    started=false;
    return false;
  }
  const target=resolveEmbedTarget(cfg,resMeta);
  if(view==='record'&&target){
    await readRecord(target.id,tab,undefined,target.scope);
    return true;
  }
  if(view==='familyView'&&target){
    await openFamilyView(target.id,target.scope,{standalone:true});
    return true;
  }
  if(view==='guide'){returnPage=home;await openGuide();return true}
  if(view==='speeches'){returnPage=home;await openSpeeches();return true}
  if(view==='chat'){
    if(!canUseChat()){
      embedNotify('denied',{view:'chat',detail:'当前账号暂未开通分型沟通助手权限。'});
      return false;
    }
    let studentObj=null;
    if(target){
      try{
        const rec=await api('read',readPayload(target.id,target.scope));
        studentObj={
          recordId:rec.id,name:rec.name,grade:rec.answers?.grade||'',
          types:rec.result?.types||[],twicePair:rec.result?.twicePair||null,source:'page',
        };
      }catch{}
    }
    chatState.standaloneEmbed=true;
    chatState.origin={view:'home',phone:'',label:'评测记录',student:studentObj};
    chatState.contextKey=studentObj?`student:${studentObj.recordId}`:'general';
    chatState.student=studentObj;
    chatState.messages=[];chatState.pendingImages=[];chatState.lastUserPrompt='';
    renderChatPage({replace:true});
    return true;
  }
  return false;
}
async function enterSite(res){
  externalOnly=false;
  if(staff){
    roleNames=res.roleNames||{};groups=Object.keys(roleNames);isAdmin=Boolean(res.isAdmin);
    staffPermissions=Array.isArray(res.permissions)?res.permissions:null;
    stopActivity();
  }else{
    isAdmin=false;staffPermissions=null;
  }
  user=res.name;familyChildren=[];activeChildName='';
  if(!staff){
    startActivity();
    initNavGuard({view:'home',child:''});
    const handled=embedConfig.view?await navigateEmbedded(embedConfig,res):false;
    if(!user)return;
    if(!handled)await home(null,{replace:true});
    if(!user)return;
    embedNotify('ready',{role:'parent',view:handled?(embedConfig.view||'home'):'home'});
    return;
  }
  initNavGuard({view:'home',phone:''});
  let initErr='';
  if(embedConfig.view){
    try{
      const handled=await navigateEmbedded(embedConfig,res);
      if(!user)return;
      if(handled){embedNotify('ready',{role:'teacher',view:embedConfig.view});return}
      if(embedConfig.view==='chat'&&!canUseChat())initErr='当前账号暂未开通分型沟通助手权限。';
    }catch(e){
      if(!user)return;
      initErr=e.status?e.message:'未能打开指定页面，已回到记录列表。';
    }
  }
  if(!openAfterLogin){
    await home(null,{replace:true});
    if(!user)return;
    if(initErr)message(initErr,true);
    embedNotify('ready',{role:'teacher',view:'home'});
    return;
  }
  returnPage=home;
  const target=openAfterLogin;
  openAfterLogin='';
  if(target==='#guide')await openGuide();else await openSpeeches();
  if(!user)return;
  embedNotify('ready',{role:'teacher',view:target.slice(1)});
}
async function restoreLogin(){
  if(ssoTicket){
    const ticket=ssoTicket;
    ssoTicket='';
    try{
      const res=await api('sso/exchange',{ticket,expectedActor:staff?'staff':'parent'});
      await enterSite(res);
      return;
    }catch(error){
      user='';isAdmin=false;staffPermissions=null;contextToken='';
      if(error.externalOnly||embedMode)externalOnly=true;
      const msg=error.status?error.message:'外部登录票据验证失败，请从原系统重新进入。';
      login(externalOnly||embedMode?msg:'');
      if(!(externalOnly||embedMode))showLoginError(error);
      if(!error._authHandled)embedNotify('auth_expired',{detail:msg});
      return;
    }
  }
  try{
    const res=await api('session');
    if(!res.name){
      externalOnly=Boolean(res.externalOnly);
      login();
      if(embedMode)embedNotify('auth_expired',{detail:'未登录'});
      return;
    }
    await enterSite(res)
  }catch(error){
    if([401,403,409,404].includes(error.status)){
      user='';isAdmin=false;staffPermissions=null;contextToken='';
      if(error.externalOnly||embedMode)externalOnly=true;
      login(externalOnly||embedMode?error.message:'');
      if(!(externalOnly||embedMode)&&[403,409].includes(error.status))showLoginError(error);
      if(embedMode&&!error._authHandled)embedNotify('auth_expired',{detail:error.message});
      return
    }
    user='';
    draw(`<div class="pageBody"><div class="wrap"><section class="welcome"><h1>暂时无法打开页面</h1>
      <p role="alert">${esc(error.status?error.message:'连接中断，请检查网络后重试。')}</p>
      ${button('重试','retrySession','primary')} ${button('退出','exit')}</section></div></div>`)
  }
}
function captureChatOrigin(){
  if(current&&$('.teacherRecord')&&!current.familyPreview){
    return {
      view:'record',id:current.id,tab:recordTab,label:current.name,
      student:{
        recordId:current.id,name:current.name,grade:current.answers?.grade||'',
        types:current.result?.types||[],twicePair:current.result?.twicePair||null,source:'page',
      },
    };
  }
  if(current?.familyPreview&&$('[data-family-preview="1"]')){
    const hit=historyRows.find(r=>r.id===current.id);
    return {
      view:'familyView',id:current.id,label:`${current.name}（家长视图）`,
      student:{
        recordId:current.id,name:current.name,grade:current.answers?.grade||hit?.grade||'',
        types:hit?.types||[],twicePair:hit?.twicePair||null,source:'page',
      },
    };
  }
  if($('.guide'))return {view:'guide',label:'分型说明',student:null};
  if($('.speechCatalog'))return {view:'speeches',label:'话术清单',student:null};
  return {view:'home',phone,label:'评测记录',student:null};
}
function splitChatParagraphs(text){
  const norm=String(text||'').replace(/\r\n/g,'\n').trim();
  if(!norm)return [];
  const blocks=norm.split(/\n\s*\n+/).map(b=>b.replace(/\n+/g,'').trim()).filter(Boolean);
  return blocks.length?blocks:[norm];
}
function renderChatReplyHtml(m,msgIdx){
  const paras=splitChatParagraphs(m.text);
  if(m.error||m.candidates?.length||!paras.length){
    return `<div class="chatReplyBody">${paras.map(p=>`<p>${esc(p)}</p>`).join('')||`<p>${esc(m.text||'')}</p>`}</div>`;
  }
  return `<div class="chatParaList">${paras.map((p,pi)=>`<div class="chatReplyPara">
    <p>${esc(p)}</p>
    <div class="chatParaBar"><button type="button" class="voteBtn chatParaCopy" data-action="chatCopyPara" data-msg="${msgIdx}" data-para="${pi}" aria-label="复制第 ${pi+1} 段">${COPY_ICON}<span>复制</span></button></div>
  </div>`).join('')}</div>`;
}
async function prepareChatImage(file){
  if(!file||file.size>8*1024*1024)throw Error('单张图片不能超过 8 MB。');
  if(!file.size)throw Error('图片为空，请重新选择。');
  let bmp=null;
  try{
    bmp=await createImageBitmap(file);
    const maxSide=1600;
    const scale=Math.min(1,maxSide/Math.max(bmp.width,bmp.height));
    const w=Math.max(1,Math.round(bmp.width*scale)),h=Math.max(1,Math.round(bmp.height*scale));
    const canvas=document.createElement('canvas');
    canvas.width=w;canvas.height=h;
    const ctx=canvas.getContext('2d');
    ctx.fillStyle='#ffffff';
    ctx.fillRect(0,0,w,h);
    ctx.drawImage(bmp,0,0,w,h);
    return {dataUrl:canvas.toDataURL('image/jpeg',0.86),name:file.name||'粘贴截图.jpg'};
  }catch{
    const dataUrl=await new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(String(reader.result||''));
      reader.onerror=()=>reject(new Error('无法读取该图片。'));
      reader.readAsDataURL(file);
    });
    return {dataUrl,name:file.name||'粘贴图片'};
  }finally{
    bmp?.close?.();
  }
}
async function addChatFiles(fileList){
  const list=Array.from(fileList||[]).filter(f=>f&&(f.type.startsWith('image/')||/\.(png|jpe?g|webp|gif|bmp|tiff?|heic|heif)$/i.test(f.name||'')));
  if(!list.length){message('只支持粘贴或选择图片文件。',true);return}
  for(const f of list){
    if(chatState.pendingImages.length>=4){message('单次最多附带 4 张图片。',true);break}
    try{
      const item=await prepareChatImage(f);
      if(chatState.pendingImages.length>=4){message('单次最多附带 4 张图片。',true);break}
      chatState.pendingImages.push(item);
    }catch(e){
      message(e.message||'图片处理失败。',true);
    }
  }
  paintChatPending();
}
function paintChatPending(){
  const host=$('#chatThumbRow');
  if(!host)return;
  host.hidden=!chatState.pendingImages.length;
  host.innerHTML=chatState.pendingImages.map((im,i)=>`<div class="chatThumb">
    ${im.dataUrl.startsWith('data:image/heic')||im.dataUrl.startsWith('data:image/tiff')
      ?`<span class="chatThumbAlt">${esc(im.name.slice(0,12))}</span>`
      :`<img src="${esc(im.dataUrl)}" alt="${esc(im.name)}">`}
    <button type="button" class="chatThumbDel" data-action="chatRemoveImg" data-value="${i}" aria-label="移除图片">×</button>
  </div>`).join('');
  updateChatSendState();
}
function updateChatSendState(){
  const ta=$('#chatInput'),btn=$('#chatSendBtn');
  if(!ta||!btn)return;
  btn.disabled=chatState.sending||(!ta.value.trim()&&!chatState.pendingImages.length);
}
function chatContextBadgeHtml(){
  const st=chatState.student;
  if(!st){
    return `<span class="chatCtxPill"><span>通用模式 · 发 11 位手机号可查单生</span></span>`;
  }
  const typeTxt=st.types?.length?st.types.map(t=>typeLabel(t,st.twicePair)).join(' / '):'';
  const meta=[st.grade,st.phoneMasked,typeTxt].filter(Boolean).join(' · ');
  return `<span class="chatCtxPill isStudent"><i aria-hidden="true"></i><b>${esc(st.name)}</b>${meta?`<span class="chatCtxMeta">${esc(meta)}</span>`:''}</span>
    <button type="button" class="chatMiniBtn" data-action="chatClearStudent">切回通用</button>`;
}
function paintChatStream({scrollMode='none'}={}){
  const stream=$('#chatStream'),ctxHost=$('#chatCtxHost');
  if(ctxHost)ctxHost.innerHTML=chatContextBadgeHtml();
  if(!stream)return;
  if(!chatState.messages.length&&!chatState.sending){
    const st=chatState.student;
    const quicks=activeChatFaqs();
    const intro=st
      ?`已读取「${st.name}」的原始评测记录，可继续追问分型、家长沟通或直接发诊断/聊天截图。`
      :'只回答学习分型、家长沟通和诊断/聊天截图解读；查具体孩子请直接发家长 11 位手机号。';
    stream.innerHTML=`<div class="chatWelcome">
      <h2>${st?`关于「${esc(st.name)}」想聊什么？`:'有什么分型或沟通问题？'}</h2>
      <p>${esc(intro)}</p>
      <div class="chatQuickWrap">
        <span class="chatQuickLabel">最常问的三个问题</span>
        <div class="chatQuickGrid">${quicks.map((q,i)=>`<button type="button" class="chatQuickBtn" data-action="chatQuick" data-value="${i}"><span>${esc(q)}</span><b aria-hidden="true">→</b></button>`).join('')}</div>
      </div>
    </div>`;
    stream.scrollTop=0;
    return;
  }
  const bubbles=chatState.messages.map((m,idx)=>{
    if(m.role==='user'){
      const imgHtml=m.images?.length
        ?`<div class="chatMsgImgs">${m.images.map(src=>src.startsWith('data:image/heic')||src.startsWith('data:image/tiff')
          ?`<span class="chatMsgImgAlt">已附原图</span>`
          :`<img src="${esc(src)}" alt="上传截图">`).join('')}</div>`
        :'';
      return `<article class="chatMsg isUser"><div class="chatBubble">${imgHtml}${m.text?`<p class="chatUserText">${esc(m.text)}</p>`:''}</div></article>`;
    }
    const candHtml=m.candidates?.length
      ?`<div class="chatCandRow">${m.candidates.map((c,ci)=>{
        const sub=[c.grade,c.types?.length?c.types.map(dual).join(' / '):''].filter(Boolean).join(' · ');
        return `<button type="button" class="outline chatCandBtn" data-action="chatPickStudent" data-msg="${idx}" data-value="${ci}"><b>${esc(c.name)}</b>${sub?`<span>${esc(sub)}</span>`:''}</button>`;
      }).join('')}</div>`
      :'';
    return `<article class="chatMsg isAi${m.error?' isErr':''}">
      <div class="chatAvatar" aria-hidden="true">${CHAT_ICON}</div>
      <div class="chatBubble">
        ${renderChatReplyHtml(m,idx)}
        ${candHtml}
      </div>
    </article>`;
  }).join('');
  const thinking=chatState.sending
    ?`<article class="chatMsg isAi isThinking" role="status" aria-live="polite">
      <div class="chatAvatar" aria-hidden="true"><div class="specOrb chatOrb"><span class="specRing specRingA"></span><span class="specRing specRingB"></span><span class="specCore"></span></div></div>
      <div class="chatBubble"><p class="muted">正在查阅记录与话术，整理回复中…</p></div>
    </article>`
    :'';
  stream.innerHTML=`<div class="chatThread">${bubbles}${thinking}</div>`;
  if(scrollMode==='bottom'){
    stream.scrollTop=stream.scrollHeight;
  }else if(scrollMode==='reply'){
    const aiNodes=stream.querySelectorAll('.chatMsg.isAi:not(.isThinking)');
    const lastAi=aiNodes[aiNodes.length-1];
    if(lastAi){
      const sRect=stream.getBoundingClientRect(),lRect=lastAi.getBoundingClientRect();
      stream.scrollTop=Math.max(0,stream.scrollTop+(lRect.top-sRect.top)-10);
    }
  }
}
function renderChatPage({replace=false}={}){
  const origLabel=chatState.origin?.label||'评测记录';
  draw(`<section class="chatPage">
    <div class="heroBand chatHeroBand"><div class="wrap chatHeroInner">
      <div class="chatTopRow">
        <div class="chatHeroLeft">
          ${backIconBtn('closeChat',`返回${origLabel}`,'heroBackIcon compactBack')}
          <div class="chatHeroTitle">
            <h1>分型沟通助手</h1>
            <span class="chatReturnHint">返回：${esc(origLabel)}</span>
          </div>
        </div>
        <button type="button" class="chatMiniBtn" data-action="chatReset">清空对话</button>
      </div>
      <div id="chatCtxHost" class="chatCtxRow">${chatContextBadgeHtml()}</div>
    </div></div>
    <div class="chatBody"><div class="wrap chatWrap">
      <div id="chatStream" class="chatStream" aria-live="polite"></div>
      <form id="chatForm" class="chatComposer" novalidate>
        <div id="chatThumbRow" class="chatThumbRow" hidden></div>
        <div class="chatInputRow">
          <label class="chatImgPick" title="添加诊断报告、聊天记录或文字截图">
            <input id="chatImgInput" type="file" accept="image/*,.heic,.heif,.tif,.tiff" multiple>
            ${IMG_ICON}<span>图片</span>
          </label>
          <textarea id="chatInput" rows="1" maxlength="2500" placeholder="问分型、话术或发图…" aria-label="输入问题"></textarea>
          <button type="submit" id="chatSendBtn" class="primary chatSendBtn" disabled>${SEND_ICON}<span>发送</span></button>
        </div>
      </form>
    </div></div>
  </section>`);
  navSync({view:'chat'},{replace});
  paintChatStream({scrollMode:chatState.messages.length?'reply':'none'});
  paintChatPending();
  const ta=$('#chatInput');
  const onPaste=e=>{
    if(!$('#chatForm'))return;
    const items=Array.from(e.clipboardData?.items||[]);
    const imgFiles=items.filter(it=>it.kind==='file'&&(it.type.startsWith('image/')||!it.type)).map(it=>it.getAsFile()).filter(Boolean);
    const directFiles=imgFiles.length?imgFiles:Array.from(e.clipboardData?.files||[]).filter(f=>f.type.startsWith('image/'));
    if(directFiles.length){
      e.preventDefault();
      void addChatFiles(directFiles);
    }
  };
  document.addEventListener('paste',onPaste);
  onLeave=()=>document.removeEventListener('paste',onPaste);
  ta?.addEventListener('input',updateChatSendState);
  ta?.addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){
      e.preventDefault();
      if(!$('#chatSendBtn')?.disabled)void submitChatTurn();
    }
  });
  if(isDesktopPointer())ta?.focus({preventScroll:true});
  void loadChatFaqs();
}
function openChat(){
  if(!canUseChat())return;
  const orig=captureChatOrigin();
  const nextKey=orig.student?`student:${orig.student.recordId}`:'general';
  chatState.standaloneEmbed=false;
  chatState.origin=orig;
  if(chatState.contextKey!==nextKey){
    abortChatRequest();
    chatState.contextKey=nextKey;
    chatState.student=orig.student?{...orig.student}:null;
    chatState.messages=[];
    chatState.pendingImages=[];
    chatState.lastUserPrompt='';
  }
  renderChatPage();
}
async function restoreChatOrigin(){
  const orig=chatState.origin||{view:'home',phone:''};
  if(orig.view==='record'&&orig.id){
    if(current&&current.id===orig.id&&!current.familyPreview){
      recordTab=orig.tab||'result';
      await displayRecord();
    }else{
      await readRecord(orig.id,orig.tab||'result');
    }
  }else if(orig.view==='familyView'&&orig.id){
    await openFamilyView(orig.id);
  }else if(orig.view==='guide'){
    await openGuide();
  }else if(orig.view==='speeches'){
    await openSpeeches();
  }else{
    phone=orig.phone||'';
    await home();
  }
}
async function closeChat(){
  if(!chatState.open)return;
  if(embedMode&&chatState.standaloneEmbed){
    embedNotify('close',{view:'chat'});
    return;
  }
  if(!embedMode&&history.state?.lpNav&&history.state.view==='chat'){
    history.back();
    return;
  }
  await restoreChatOrigin();
}
function buildChatHistoryPairs(){
  const pairs=[];
  const msgs=chatState.messages;
  for(let i=0;i<msgs.length-1;i++){
    const u=msgs[i],a=msgs[i+1];
    if(u.role==='user'&&a.role==='assistant'&&!a.error&&!a.candidates?.length&&a.text){
      const uText=(u.text||'').trim()||(u.images?.length?'[已发送图片]':'');
      if(uText){
        pairs.push({role:'user',content:uText},{role:'assistant',content:a.text});
      }
      i+=1;
    }
  }
  return pairs.slice(-10);
}
async function submitChatTurn(overrideText=null){
  if(!staff||!user||chatState.sending)return;
  const ta=$('#chatInput');
  const text=(overrideText!==null?overrideText:(ta?.value||'')).trim();
  const imgs=overrideText!==null?[]:chatState.pendingImages.map(im=>im.dataUrl);
  if(!text&&!imgs.length)return;
  if(text)chatState.lastUserPrompt=text;
  const hist=buildChatHistoryPairs();
  chatState.messages.push({role:'user',text,images:imgs});
  if(ta&&overrideText===null){
    ta.value='';
    if(!isDesktopPointer())ta.blur();
  }
  if(overrideText===null)chatState.pendingImages=[];
  abortChatRequest();
  const seq=chatState.reqSeq;
  const ctrl=new AbortController();
  chatState.abortCtrl=ctrl;
  chatState.sending=true;
  paintChatPending();
  paintChatStream({scrollMode:'bottom'});
  try{
    const prevStudent=chatState.student;
    const payload={
      message:text,
      images:imgs,
      history:hist,
      ...(prevStudent?.recordId?{recordId:prevStudent.recordId,studentSource:prevStudent.source||'page'}:{}),
    };
    const res=await api('chat',payload,false,ctrl.signal);
    if(seq!==chatState.reqSeq)return;
    if(res.student){
      const keepMask=prevStudent&&prevStudent.recordId===res.student.recordId&&prevStudent.phoneMasked&&!res.student.phoneMasked
        ?{phoneMasked:prevStudent.phoneMasked}:{};
      chatState.student={...res.student,...keepMask};
      chatState.contextKey=`student:${res.student.recordId}`;
    }
    chatState.messages.push({
      role:'assistant',
      text:res.reply||'暂时没有回复内容，请重试。',
      candidates:Array.isArray(res.candidates)?res.candidates:[],
    });
  }catch(e){
    if(seq!==chatState.reqSeq||e?.name==='AbortError')return;
    chatState.messages.push({
      role:'assistant',
      text:e.status?e.message:'分型助手暂时无法响应，请稍后重试。',
      error:true,
    });
  }finally{
    if(seq===chatState.reqSeq){
      chatState.abortCtrl=null;
      chatState.sending=false;
      paintChatStream({scrollMode:'reply'});
      updateChatSendState();
      if(isDesktopPointer())$('#chatInput')?.focus({preventScroll:true});
    }
  }
}
document.addEventListener('submit',e=>{
 e.preventDefault();const f=e.target;const d=Object.fromEntries(new FormData(f));
 if(staff&&f.id==='chatForm'){void submitChatTurn();return}
 if(staff&&f.id==='search'){
   const raw=String(d.phone??'').trim();
   search(raw);return
 }
 run(async()=>{
  if(f.id==='login'){
    if(staff){
      const res=await teacherLogin(f,d);
      if(res)await enterSite(res);
    }else{
      const p=cleanPhone(d.phone),nick=String(d.nickname||'').trim();
      if(!/^1[3-9][0-9]{9}$/.test(p))throw Object.assign(new Error('请填写 11 位手机号。'),{status:422,field:'phone'});
      if(!nick)throw Object.assign(new Error('请填写孩子昵称。'),{status:422,field:'nickname'});
      const res=await api('enter',{phone:p,nickname:nick});
      await enterSite(res);
    }
  }
  else await next()
 })
});
document.addEventListener('click',e=>{
 const btn=e.target.closest('[data-action]');if(!btn)return;
 const {action:k,value:v}=btn.dataset;
 if(k==='share'&&staff&&user){e.preventDefault();void copyFamilyURL();return}
 if(k==='vote'&&staff&&user){void handleVote(btn);return}
 if(k==='editSpeech'&&staff&&user&&isAdmin){openSpeechEditModal(btn.dataset.para);return}
 if(k==='openChat'&&canUseChat()){openChat();return}
 if(k==='closeChat'&&staff&&user){void closeChat();return}
 if(k==='chatReset'&&staff&&user){
   abortChatRequest();
   chatState.messages=[];chatState.pendingImages=[];chatState.lastUserPrompt='';
   paintChatPending();paintChatStream();return;
 }
 if(k==='chatClearStudent'&&staff&&user){
   abortChatRequest();
   chatState.student=null;chatState.contextKey='general';
   chatState.messages=[];chatState.pendingImages=[];chatState.lastUserPrompt='';
   paintChatPending();paintChatStream();return;
 }
 if(k==='chatRemoveImg'&&staff&&user){
   chatState.pendingImages.splice(Number(v),1);paintChatPending();return;
 }
 if(k==='chatQuick'&&staff&&user){
   const list=activeChatFaqs();
   const q=list[Number(v)];if(q)void submitChatTurn(q);return;
 }
 if(k==='chatCopyPara'&&staff&&user){
   const m=chatState.messages[Number(btn.dataset.msg)];
   const p=m?splitChatParagraphs(m.text)[Number(btn.dataset.para)]:'';
   if(p)void copyParagraphText(p).then(ok=>{if(ok)message('已复制该段内容')});
   return;
 }
 if(k==='chatPickStudent'&&staff&&user){
   const msgIdx=Number(btn.dataset.msg),candIdx=Number(v);
   const cand=chatState.messages[msgIdx]?.candidates?.[candIdx];
   if(cand){
     abortChatRequest();
     chatState.student=cand;
     chatState.contextKey=`student:${cand.recordId}`;
     paintChatStream();
     const strippedPrompt=(chatState.lastUserPrompt||'')
       .replace(/(?:\+?86[\s-]*)?1[3-9]\d[\s-]?\d{4}[\s-]?\d{4}/g,'')
       .replace(/\s+/g,' ')
       .trim();
     const follow=strippedPrompt&&strippedPrompt.length>=4&&!/^(?:帮我|请)?(?:查|看|搜|找)(?:一下|看)?\s*(?:这(?:位|个)?(?:孩子|同学|学生)?的?)?(?:情况|记录|评测|结果)?[？?。.]*$/.test(strippedPrompt)
       ?`请结合这位孩子的原始评测记录回答刚才的问题：${strippedPrompt}`
       :'请结合这位孩子的原始评测记录，用大白话讲讲核心卡点和怎么跟家长沟通';
     void submitChatTurn(follow);
   }
   return;
 }
 if(k==='ansFilter'&&current){
   answerFilter=v==='high'?'high':'all';
   const pane=$('#pane');if(pane)pane.innerHTML=fullForm(current);
   return;
 }
 if(k==='pickChild'&&!staff&&user){
   const idx=Number(v);
   if(idx===-1){
     if(activeChildName!==''){
       void flushActivity(false,activeChildName);
       activeChildName='';renderFamilyHome()
     }
     return;
   }
   const chosen=familyChildren[idx];
   if(chosen&&chosen.name!==activeChildName){
     void flushActivity(false,activeChildName);
     activeChildName=chosen.name;renderFamilyHome()
   }
   return;
 }
 if(k==='retryScript'&&canUseChat()&&current&&!current.familyPreview){void loadStudentScript(current,Boolean(current.studentScriptRetryRegen));return}
 if(k==='regenScript'&&canUseChat()&&current&&!current.familyPreview){void loadStudentScript(current,true);return}
 if(staff&&user&&$('.speechCatalog')&&['spType','spKind','spSort','spTag','spClear'].includes(k)){
   if(k==='spType'){
     speechFilter.type=v;
     for(const b of $$('.catalogRail [data-action="spType"]')){
       const on=b.dataset.value===v;b.classList.toggle('primary',on);b.classList.toggle('outline',!on);b.setAttribute('aria-pressed',String(on));
     }
   }else if(k==='spKind'){
     speechFilter.kind=v;
     for(const b of $$('.catalogRail [data-action="spKind"]')){
       const on=b.dataset.value===v;b.classList.toggle('primary',on);b.classList.toggle('outline',!on);b.setAttribute('aria-pressed',String(on));
     }
   }else if(k==='spSort'){
     speechFilter.sort=v;
     for(const b of $$('.catalogRail [data-action="spSort"]')){
       const on=b.dataset.value===v;b.classList.toggle('primary',on);b.classList.toggle('outline',!on);b.setAttribute('aria-pressed',String(on));
     }
   }else if(k==='spTag'){
     if(speechFilter.tags.has(v))speechFilter.tags.delete(v);else speechFilter.tags.add(v);
   }else if(k==='spClear'){
     speechFilter.type='全部';speechFilter.kind='全部';speechFilter.tags.clear();speechFilter.query='';
     const s=$('#speechSearch');if(s)s.value='';
     for(const b of $$('.catalogRail [data-action="spType"]')){
       const on=b.dataset.value==='全部';b.classList.toggle('primary',on);b.classList.toggle('outline',!on);b.setAttribute('aria-pressed',String(on));
     }
     for(const b of $$('.catalogRail [data-action="spKind"]')){
       const on=b.dataset.value==='全部';b.classList.toggle('primary',on);b.classList.toggle('outline',!on);b.setAttribute('aria-pressed',String(on));
     }
   }
   renderSpeechList();
   return;
 }
 run(async()=>{
  if(k==='retrySession')await restoreLogin();
  else if(k==='jumpRole'&&staff&&user){
   const idx=Number(v),role=$('#guide-'+idx);
   for(const b of $$('.guideSticky .roleJump')){
     const on=Number(b.dataset.value)===idx;
     b.classList.toggle('isActive',on);b.setAttribute('aria-pressed',String(on));
   }
   role.scrollIntoView({block:'start'});requestAnimationFrame(()=>role.focus({preventScroll:true}))
  }else if(k==='guide'&&staff&&user){
   if(!$('.speechCatalog,.guide'))returnPage=current&&$('.report')?readRecord.bind(null,current.id,recordTab):home;
   await openGuide()
  }else if(k==='speeches'&&staff&&user){
   if(!$('.speechCatalog,.guide')){
     if(current&&$('.report'))returnPage=readRecord.bind(null,current.id,recordTab);
     else returnPage=home
   }
   await openSpeeches()
  }
  else if(k==='back'&&staff&&user)await (returnPage||home)()
  else if(k==='home'){stopScriptJob();const top=btn.closest('nav');if(staff&&top)phone='';const restoreTarget=current?.recordHistory?.[0]?.id||current?.id;await home(staff&&!top?restoreTarget:null)}
  else if(k==='start')newForm('current')
  else if(k==='startOther')newForm('other')
  else if(k==='prev'&&step===0){if(confirm('离开会清空未提交的答案。确定返回？')){started=false;await home()}}
  else if(k==='prev'||k==='goto'){step=k==='prev'?step-1:+v;edit()}
  else if(k==='familyView'&&staff&&user)await openFamilyView(v)
  else if(k==='closeFamily'&&staff&&current?.familyPreview)await closeFamilyView()
  else if(k==='read'&&staff&&user)await readRecord(v)
  else if(k==='openPaper'&&staff&&user)await readRecord(v,'files',btn.dataset.field)
  else if(k==='discard'){
    await api('discard',{id:v});files=files.filter(x=>x.id!==v);verified.forEach(x=>{if(x.startsWith(v+':'))verified.delete(x)});
    fileList()
  }else if(k==='remove'&&confirm('将永久删除这次评测和附件，确定删除？')){await api('remove',{id:v});current=null;await home()}
  else if(k==='exit'){
    if(started&&!confirm('离开会清空未提交的答案。确定退出？'))return;
    stopScriptJob();
    if(!staff&&user)await flushActivity(true);
    stopActivity();
    await api('exit',{teacher:staff});started=false;isAdmin=false;staffPermissions=null;activeRecordScope=null;history.replaceState({},'',baseHref());location.reload()
  }else if(k==='download'){
    const blob=await api('read',{...filePayload(current),file:v},true),u=URL.createObjectURL(blob);
    const a=document.createElement('a');a.href=u;a.download=current.files.find(x=>x.id===v).name;a.click();setTimeout(()=>URL.revokeObjectURL(u),10000)
  }
  else if(k==='section'){
    if((!staff||current?.familyPreview)&&v!=='answers'&&v!=='files')return;
    recordTab=v;await displayRecord();
    $('.recordNav [aria-pressed=true]')?.focus({preventScroll:true})
  }
 })
});
document.addEventListener('change',e=>{
 const f=e.target;
 if(f.id==='chatImgInput'&&staff&&user){const list=Array.from(f.files);f.value='';void addChatFiles(list);return}
 if(f.type==='file'){const list=Array.from(f.files);f.value='';run(()=>upload(f.dataset.kind,list));return}
 if(f.matches('[data-action="switchRecord"]')&&staff&&user&&f.value){run(()=>readRecord(f.value,recordTab))}
});
for(const k of ['dragover','dragleave','drop'])document.addEventListener(k,e=>{
 const hasFiles=Array.from(e.dataTransfer?.types||[]).includes('Files');
 if(hasFiles||k==='drop')e.preventDefault();
 const chatDrop=e.target.closest('.chatComposer');
 if(chatDrop&&staff&&user){
   if(k==='dragover'&&hasFiles)chatDrop.classList.add('drag');
   else if(k==='dragleave'&&!chatDrop.contains(e.relatedTarget))chatDrop.classList.remove('drag');
   else if(k==='drop'){chatDrop.classList.remove('drag');if(e.dataTransfer?.files?.length)void addChatFiles(e.dataTransfer.files)}
   return;
 }
 const node=e.target.closest('.drop');if(!node)return;
 if(k==='dragover'&&hasFiles)node.classList.add('drag');
 else if(k==='dragleave'&&!node.contains(e.relatedTarget))node.classList.remove('drag');
 else if(k==='drop'){node.classList.remove('drag');const list=Array.from(e.dataTransfer.files);if(list.length)run(()=>upload(node.dataset.kind,list))}
});
window.addEventListener('popstate',e=>{
  if(!user)return;
  const st=e.state;
  const role=staff?'teacher':'parent';
  if(!st||!st.lpNav||st.role!==role)return;
  closeActiveDialog();
  if(st.guard){
    const now=Date.now();
    if(now-lastGuardPop<2500){
      lastGuardPop=0;
      history.back();
      return;
    }
    lastGuardPop=now;
    const stay=staff
      ?{lpNav:true,role:'teacher',view:'home',phone}
      :{lpNav:true,role:'parent',view:'home',child:activeChildName};
    navKey=navStateKey(stay);
    history.pushState(stay,'',baseHref());
    message('再按一次返回将退出当前页面');
    return;
  }
  run(async()=>{
    navPop=true;
    try{
      if(staff){
        if(st.view==='home'){
          stopScriptJob();previewOrigin=null;phone=st.phone||'';
          await home();
        }else if(st.view==='record'&&st.id){
          if(current&&current.id===st.id&&!current.familyPreview){
            recordTab=st.tab||'result';
            await displayRecord();
          }else{
            await readRecord(st.id,st.tab||'result');
          }
        }else if(st.view==='familyView'&&st.id){
          await openFamilyView(st.id);
        }else if(st.view==='guide'){
          await openGuide();
        }else if(st.view==='speeches'){
          await openSpeeches();
        }else if(st.view==='chat'){
          renderChatPage({replace:true});
        }else{
          await home();
        }
      }else{
        if(st.view==='survey'){
          if(started&&answers){
            step=Math.max(0,Math.min(4,Number(st.step)||0));
            edit();
          }else{
            navPop=false;
            renderFamilyHome({replace:true});
          }
        }else{
          if(started){
            if(!confirm('离开会清空未提交的答案。确定返回？')){
              navPop=false;
              navSync({view:'survey',step},{forcePush:true});
              return;
            }
            started=false;
          }
          if(st.child&&familyChildren.some(c=>c.name===st.child)&&st.child!==activeChildName){
            void flushActivity(false,activeChildName);
            activeChildName=st.child;
          }
          renderFamilyHome();
        }
      }
    }finally{
      navPop=false;
    }
  });
});
if(embedMode){
  window.addEventListener('message',e=>{
    if(e.source!==window.parent)return;
    if(e.origin!==location.origin&&e.origin!==embedParentOrigin)return;
    const msg=e.data;
    if(!msg||typeof msg!=='object'||msg.source!=='tri-learning-profile-host')return;
    if(msg.type==='navigate'&&user){
      run(async()=>{
        const nextCfg={
          view:String(msg.view||'').trim(),
          recordId:String(msg.recordId||'').trim(),
          externalChildId:String(msg.externalChildId||'').trim(),
          tab:String(msg.tab||'result').trim(),
        };
        const ok=await navigateEmbedded(nextCfg);
        if(!user)return;
        if(!ok){
          await home(null,{replace:true});
          if(!user)return;
          if(nextCfg.view==='chat'&&!canUseChat())message('当前账号暂未开通分型沟通助手权限。',true);
        }
        embedNotify('ready',{role:staff?'teacher':'parent',view:ok?(nextCfg.view||'home'):'home'});
      });
    }
  });
}
window.addEventListener('beforeunload',e=>{if(started){e.preventDefault();e.returnValue=''}});
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
fetch('assets/form.json').then(r=>r.json()).then(data=>{
 // During a rollback, catch a mismatched form before the user starts filling it.
 if(!Array.isArray(data.options.diagnoses))throw Error();
 form=data;opts=form.options;items=currentItems();return restoreLogin()
}).catch(()=>message('问卷未加载，请刷新页面重试。',true))
