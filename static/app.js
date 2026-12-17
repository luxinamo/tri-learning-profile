'use strict';
const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
const main=$('#main'),nav=$('#nav'),live=$('#live'),staff=location.pathname.endsWith('/teacher/');
const esc=x=>String(x??'').replace(/[&"<>']/g,c=>({'&':'&amp;','"':'&quot;',"'":'&#39;','<':'&lt;','>':'&gt;'}[c]));
const dt=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
let groups=[], roleNames={};
const dual=t=>roleNames[t]?((t==='天赋'?'高天赋':t)+' · '+roleNames[t]):t;
function portraits(roles,empty=false){
  if(staff)return '';
  if(!roles?.length)return empty?'<p class="muted">已保存答卷，本次暂未匹配到角色。</p>':'';
  return `<div class="portraits" aria-label="部落角色">${roles.map(r=>`<article class="portrait">
    <div class="stage"><div class="art" aria-hidden="true" data-scene="${esc(r.scene)}"></div></div>
    <div class="portraitText"><h2>${esc(r.name)}</h2><strong>${esc(r.theme)}</strong><p>${esc(r.story)}</p><p>${esc(r.practice)}</p></div>
    </article>`).join('')}</div>`
}
let stopMotion,onLeave;
let openAfterLogin=staff&&['#qna','#qna-cross','#demos'].includes(location.hash)?location.hash:'';
if(['#qna','#qna-cross','#demos'].includes(location.hash))history.replaceState({},'',location.pathname+location.search);
let contextToken='';
let restore=new URLSearchParams(location.hash.slice(1)).get('restore');
if(restore)history.replaceState({},'',location.pathname);
let form,opts,items,qa,user='',phone='',answers,files=[],verified=new Set(),step=0,requestId,historyRows=[],busy=false,examples,returnPage,started=false;
const button=(title,act,cls='plain',value='')=>`<button type="button" class="${cls}" data-action="${act}" data-value="${esc(value)}">${esc(title)}</button>`;
const box=(name,title,checked=false)=>`<label class="check"><input type="checkbox" name="${name}" ${checked?'checked':''}><span>${title}</span></label>`;
const chips=types=>types.map(t=>`<span class="chip">${esc(dual(t))}</span>`).join(' ')||'待补充观察';
const titles=['在校学习','学习与日常表现','家庭期望','评估与材料','核对并提交'];
function draw(html){
  onLeave?.();onLeave=null;
  stopMotion?.();stopMotion=null;
  $('header').hidden=!user;
  main.classList.toggle('landing',!user);
  nav.innerHTML=user?`<span class="name">${esc(user)}</span>`+
    (staff?button('查记录','home')+button('演示用户','demos')+button('家长问答','faq'):'')+button('退出','exit'):'';
  main.innerHTML=html;
  const scenes=$$('.portrait .art').map(el=>{
    const name=el.dataset.scene;
    if(window.startProfileMotion)return window.startProfileMotion(el,name);
    el.innerHTML=`<img alt="" src="assets/${esc(name)}.webp">`;
  });
  if(scenes.length)stopMotion=()=>scenes.forEach(stop=>stop?.());
  window.scrollTo(0,0);message('');
}
function message(s,error=false){live.textContent=s;live.className=error?'error':'';if(error)window.liveTimer=setTimeout(()=>{live.textContent=''},5200)}
async function api(url,data={},blob=false){
  const fd=data instanceof FormData;
  const r=await fetch('api/'+url,{method:'POST',headers:{'X-Profile':'1','X-Profile-View':'roles-v1',...(contextToken?{'X-Profile-Context':contextToken}:{}),...(fd?{}:{'Content-Type':'application/json'})},body:fd?data:JSON.stringify(data)});
  if(!r.ok){
    const err=await r.json().catch(()=>({}));
    if(!['enter','teacher'].includes(url)&&(r.status===401||(staff&&[403,409,503].includes(r.status)))){
      user='';contextToken='';demo=false;fromList=false;current=null;started=false;answers=null;files=[];phone='';historyRows=[];examples=null;qa=null;returnPage=null;login()
    }
    throw Error(err.detail|| (r.status===413?'文件过大，请缩小后重试。':'请求未完成，请稍后重试。'));
  }
  if(['teacher','enter'].includes(url))contextToken=r.headers.get('X-Profile-Context')||'';
  return blob?r.blob():r.json();
}
function login(){
  document.title=(staff?'教师查询 · ':'')+'学习问题分型评测';
  draw(`<section class="entry">
    <div class="story"><h1>学习问题分型评测</h1>
    <p>${staff?'查询历次评测、报告和作品':'从日常表现中，找到孩子学习时卡住的地方'}</p>
    <div class="art" aria-hidden="true"></div>
    </div>
    <form id="login" class="entryForm">
    <h2>${staff?'教师登录':restore?'在本机恢复评测':'家长登录'}</h2>
    ${staff?`<label>教师姓名或邮箱<input name="login" required maxlength="254" autocomplete="username" aria-describedby="loginHelp loginError"></label>
    <p id="loginError" role="alert" tabindex="-1"></p>`:`<label>家长手机号<input type="tel" name="phone" inputmode="numeric" pattern="1([3-9][0-9]{9}|00000000(0[1-9]|1[0-2]))" autocomplete="tel-national" maxlength="11" required placeholder="11 位手机号"></label>
    <label>孩子昵称<input name="nickname" required maxlength="28" placeholder="请输入孩子昵称" autocomplete="off"></label>`}
    <button class="primary full" type="submit">${staff?'进入查询站':'进入评测页'} <span aria-hidden="true">→</span></button>
    ${staff?`<p class="muted" id="loginHelp"><span>首次使用这个浏览器，请先</span><a href="/dashboard/login" target="_blank" rel="noopener noreferrer">登录学生库 ↗</a></p>
    <a class="parentEntry" href="./">我是家长，去填写或查看答卷 →</a>`:''}
    </form></section>`);
  if(window.startProfileMotion)stopMotion=window.startProfileMotion($('.art'));
  else $('.art').innerHTML='<img alt="" src="assets/orbit.webp">';
  $('#login input[name=login]')?.addEventListener('input',()=>{$('#loginError').textContent=''})
}
async function home(){
  fromList=false;current=null;
  if(staff){
    draw(`<section class="paper lookup"><h1>按手机号查找评测</h1>
     <form id="search" class="search">
      <div class="numberBox">
       <input aria-label="家长手机号" type="tel" inputmode="numeric" name="phone" autocomplete="off" placeholder="家长手机号" maxlength="11" pattern="1([3-9][0-9]{9}|00000000(0[1-9]|1[0-2]))" value="${esc(phone)}" required>
       <button type="button" id="clearPhone" aria-label="清空手机号和搜索结果" ${phone?'':'hidden'}><span aria-hidden="true">×</span></button>
      </div>
      <button type="submit" class="primary">查找记录</button>
     </form><div id="rows" aria-live="polite"></div></section>`);
    const field=$('#search input'),clear=$('#clearPhone');
    const reset=()=>{field.value='';clear.hidden=true;field.focus();search('')};
    clear.addEventListener('click',reset);
    field.addEventListener('keydown',e=>{if(e.key==='Escape'&&field.value){e.preventDefault();reset()}});
    field.addEventListener('input',()=>{
      clear.hidden=!field.value;
      if(!field.value){search('');return}
      if(phone && field.value!==phone){
        ++searchRun; phone=''; historyRows=[]; $('#rows').replaceChildren()
      }
    });
    const today=()=>{
      if(!field.isConnected||document.hidden||field.value)return;
      search('')
    };
    document.addEventListener('visibilitychange',today);
    onLeave=()=>document.removeEventListener('visibilitychange',today);
    search(phone);
    return
  }
  const result=await api('history',{demo});
  user=result.name;historyRows=result.rows;
  if(demo){
    draw(`<section class="paper"><h1>${esc(user)}的评测</h1><p class="muted">演示用户 · 只读</p>${portraits(result.latest,true)}<h2>历史量表</h2>${rows()}</section>`);return
  }
  draw(`<section class="paper"><div class="line"><h1>${esc(user)}的评测</h1>${button('开始新评测','start','primary')}</div>
   ${historyRows.length?portraits(result.latest,true)+"<h2>历史量表</h2>"+rows():`<div class="empty"><h2>第一次填写</h2><p>按近三个月的表现作答。成绩参考最近一学期。没观察过、拿不准的项目选“不清楚”。</p><p>有韦氏报告或孩子的作品，可以准备好文件，在最后一步上传。</p></div>`}
   <details><summary>更换设备或使用公共电脑</summary><p>新设备不会自动显示旧记录。用原设备生成一次性链接，发给自己，在新设备输入相同的手机号和昵称。链接 10 分钟内有效，请勿转发给他人。</p>
    ${historyRows.length?button('生成一次性链接','transfer','outline'):''} ${button('退出并移除此设备','forget')}<div id="transfer"></div></details></section>`)
}
function rows(){return historyRows.length?`<div class="rows ${staff?'':'familyRows'}"><div class="row muted"><span>孩子昵称</span><span>评测时间</span>${staff?'<span>教学方向</span>':''}<span></span></div>${historyRows.map(r=>`<div class="row"><b>${esc(r.name)}${!staff&&r.roles?.length?'<small class="pastRole">'+esc(r.roles.join(' · '))+'</small>':''}</b><span>${dt(r.at)}</span>${staff?'<span>'+chips(r.types)+'</span>':''}${button('查看记录','read','outline',r.id)}</div>`).join('')}</div>`:'<p>未找到这个手机号的评测，请核对号码。</p>'}
function faq(list){
  if(!staff||!user||!qa)return '';
  return list.map(i=>{
    const q=qa[i];
    if(!q)return '';
    const answer=q.a.split('\n\n').map(text=>`<p>${esc(text)}</p>`).join('');
    return `<details class="qa"><summary>${esc(q.q)}</summary><div class="answer">${answer}</div></details>`;
  }).join('');
}
async function openLibrary(filter='全部'){
  if(!staff||!user)return;
  qa=await api('qna');
  library(filter)
}
function library(filter='全部'){
  if(!staff||!user||!qa)return;
  const selected=groups.includes(filter)?filter:'全部';
  const filters=['全部',...groups].map(t=>`<button type="button" class="${t===selected?'primary':'outline'}" data-action="filter" data-value="${esc(t)}" aria-pressed="${t===selected}">${esc(dual(t))}</button>`).join('');
  const contents=groups.filter(t=>selected==='全部'||selected===t).map(t=>{
    const ids=qa.flatMap((q,i)=>q.for[0]===t?[i]:[]);
    return `<section class="questionGroup"><h2>${esc(dual(t))} <small>${ids.length} 问</small></h2>${faq(ids)}</section>`;
  }).join('');
  draw(`<section class="paper">${button('← 返回','back')}<h1>家长问答</h1>
   <input id="questionSearch" type="search" aria-label="查找家长问答" placeholder="搜索问题或回答" autocomplete="off">
   <div class="filters topics" role="group" aria-label="按分型筛选">${filters}</div>${contents}<p class="muted" id="emptyQuestions" hidden>这一组里没有匹配的问答，请试试其他词。</p></section>`)
  const search=$('#questionSearch');
  search.addEventListener('input',()=>{
    const tokens=search.value.toLowerCase().trim().split(/\s+/);
    let visible=0;
    for(const section of $$('.questionGroup')){
      let n=0;
      for(const row of section.querySelectorAll('.qa')){
        row.hidden=!tokens.every(word=>row.textContent.toLowerCase().includes(word));
        if(!row.hidden)n++;
      }
      section.hidden=!n;
      section.querySelector('small').textContent=n+' 问';
      visible+=n;
    }
    $('#emptyQuestions').hidden=!!visible;
  })
}
function newForm(){
  answers={scale:'four-v1',scores:{},detail:{},goals:[],sources:[],ai:false,imageConsent:false};
  started=true;files=[];verified.clear();requestId=crypto.randomUUID();step=0;edit()
}
const input=(key,title,type='text',props='')=>`<label>${title}<input name="${key}" type="${type}" value="${esc(answers[key])}" ${props}></label>`;
function choice(key,title,options=opts[key],multi=false){
  const v=answers[key];
  return `<fieldset><legend>${title}</legend><div class="options">${options.map((t,i)=>`<label><input type="${multi?'checkbox':'radio'}" name="${key}" value="${esc(t)}" ${(multi?v?.includes(t):v===t)?'checked':''}>${esc(t)}</label>`).join('')}</div></fieldset>`
}
function basics(){
  return `<p class="muted">请按孩子平时的情况填写，拿不准的输入框可留空。</p>
  <div class="grid">${input('dob','出生日期','date','max="'+new Date().toISOString().slice(0,10)+'"')}${input('sex','性别','text','maxlength="12"')}${input('grade','年级或幼儿园班级','text','maxlength="18"')}</div>
  ${choice('hand','惯用手')}${choice('schoolType','学校类型')}${choice('schoolLevel','按您的了解，学校水平如何？')}
  <h3>工作日每天的学习时间</h3><div class="grid">${input('hours','校内（小时）','number','min="0" max="24" step="any"')}${input('minutes','放学后（分钟）','number','min="0" max="1440"')}</div>
  <h3>最近一学期的成绩</h3><p class="muted">每科选最常见的分数段。非百分制或波动大时，选“填写得分和满分”。</p>
  ${[['math','数学'],['chinese','语文']].map(([k,t])=>choice(k,t,opts.grades)+`<div id="${k}Points" class="grid" ${answers[k]===opts.grades[5]?'':'hidden'}>${input(k+'Score',t+'常见得分','number','step="any" min="0"')}${input(k+'Full',t+'满分','number','step="any" min="1"')}</div>`).join('')}
  ${choice('quiz','数学课堂小测通常能做完多少？')}
`;
}
const levels=['没有','偶尔','经常','严重'];
const four=d=>d.scale==='four-v1';
const ratingLabel=(d,n)=>n==null?'不清楚':four(d)?levels[n-1]:n+' 分';
function ratings(){
  return `<p>回想近三个月，每行选一项。没机会观察或拿不准，选“不清楚”。</p><p class="muted">“没有”和“偶尔”都算没有明显问题。兴趣和长处特别突出时，可选“严重”。专注时间不计看手机、电视或听音频。</p>
  <div id="count"></div>${items.map((x,i)=>{
    const n=answers.scores[x.id];
    return `<fieldset class="rating" id="r${i}"><legend><span>${i+1}.</span> ${esc(x.text)}</legend>
      <div class="scale">${[1,2,3,4,null].map(k=>`<label${k===null?' class="unknown"':''}><input type="radio" name="rate_${x.id}" value="${k}" ${n===k?'checked':''}><span>${ratingLabel(answers,k)}</span></label>`).join('')}</div>
      ${x.choices.length?`<div class="parts" ${n>=3?'':'hidden'}><small>符合的表现（可多选）</small>${x.choices.map(z=>`<label><input type="checkbox" name="opt_${x.id}" value="${esc(z)}" ${answers.detail[x.id]?.includes(z)?'checked':''}>${esc(z)}</label>`).join('')}</div>`:''}
      </fieldset>`
  }).join('')}`
}
function counter(){if($('#count'))$('#count').textContent='已答 '+Object.keys(answers.scores).length+' / '+items.length}
function drop(k,title){return `<label class="drop" data-kind="${k}"><b>${title}</b><span>点击选择或拖入文件</span><input aria-label="${title}" type="file" data-kind="${k}" accept="image/*,.pdf,.doc,.docx,.zip" ${k==='report'?'multiple':''}></label><div id="${k}List"></div>`}
function attachments(){
  return `${choice('sources','已有的诊断或评估（可多选，未做过可跳过）',opts.sources,true)}
  ${choice('attention','医院对注意缺陷多动障碍（ADHD）的评估，以最近一份为准')}
  ${input('med','用药名称或固定干预项目（选填）','text','maxlength="200"')}
  <h3>评估报告与韦氏分数页</h3>
  <p>材料均可选。支持 JPG、PNG、HEIC、WebP、PDF、Word 和 ZIP，单份最多 32 MB，合计最多 8 份、64 MB。PDF 最多 24 页。压缩包请勿加密或嵌套。</p>
  ${box('accept','同意保存答卷和上传的材料，供教学团队查阅。',answers.accept)}
  ${drop('report','上传评估报告或韦氏分数页')}
  <details ${answers.age||answers.low||answers.iq?'open':''}><summary>做过韦氏测评但没有报告，可手填</summary>
  <div class="grid">${input('age','测评时年龄（岁）','number','min="2" max="30" step="any"')}${input('iq','总智商','number','min="30" max="200"')}</div>
  ${[['low','最低'],['high','最高']].map(([k,n])=>`<div class="grid">${input(k+'Name',n+'项名称','text','placeholder="例如 工作记忆" maxlength="30"')}${input(k,n+'项指数分','number','min="30" max="170"')}</div>`).join('')}</details>
  <h3>近期作品（选填）</h3>
  <p>请选一件作品，如绘画或模型。多页文件只分析首页。实际用时请按观察填写，拿不准可以留空。</p>
  ${box('imageConsent','用 DeepSeek 分析作品的结构和细节（选填，上传前勾选）。',answers.imageConsent)}
  ${drop('art','上传一件作品')}
  <div id="artInfo" ${files.some(f=>f.kind==='art')?'':'hidden'}>${input('artTime','实际投入时间（分钟，不含休息）','number','min="1" max="100000"')}${choice('solo','完成方式',['独立完成','有人帮助','不清楚'])}</div>`
}
function fileList(){
  for(const k of ['report','art']){
    if(!$('#'+k+'List'))return;
    $('#'+k+'List').innerHTML=files.filter(f=>f.kind===k).map(f=>`<div class="uploaded"><div class="line"><b>${esc(f.name)}</b>${button('移除','discard','plain',f.id)}</div>
      ${k==='art'?'':f.parts.map((p,i)=>{
        const desc=[...Object.entries(p.indices).map(([key,v])=>key+' '+v),...p.flags].join('，');
        return `<p>${f.parts.length>1?'文件 '+(i+1)+' · ':''}${esc(desc)||'没有可自动采用的项目，原件已保留给老师。'}</p>${desc?box('proof_'+f.id+':'+i,'与这份报告一致，纳入分析',verified.has(f.id+':'+i)):''}`
      }).join('')}</div>`).join('')
  }
  if($('#artInfo'))$('#artInfo').hidden=!files.some(f=>f.kind==='art')
}
function summary(d){
  const fields={dob:'出生日期',sex:'性别',grade:'年级',hand:'惯用手',schoolType:'学校类型',schoolLevel:'学校水平',hours:'校内学习（小时）',minutes:'放学后（分钟）',math:'数学',chinese:'语文',quiz:'数学小测',goals:'家庭期望',sources:'已有评估',attention:'医院 ADHD 评估',med:'用药或干预',age:'测评年龄',iq:'总智商',lowName:'最低项',low:'最低分',highName:'最高项',high:'最高分',solo:'作品完成方式',artTime:'作品用时（分钟）'};
  return `<dl>${Object.entries(fields).map(([k,t])=>{
    let val=d[k]; if(!val&&val!==0||Array.isArray(val)&&!val.length)return '';
    if(val===opts.grades[5])val=d[k+'Score']+' / '+d[k+'Full'];
    return `<div><dt>${t}</dt><dd>${esc(Array.isArray(val)?val.join('、'):val)}</dd></div>`
  }).join('')}</dl><details><summary>查看 25 项选择与细节</summary>${items.map(x=>`<div class="scoreline"><div>${esc(x.text)}<small>${esc(d.detail?.[x.id]?.join('、'))}</small></div><strong>${ratingLabel(d,d.scores[x.id])}</strong></div>`).join('')}</details>`
}
function review(){
  return summary(answers)+`<h3>附带材料（${files.length}）</h3>${files.map(f=>`<p>${esc(f.name)} · ${f.kind==='report'?'确认 '+f.parts.filter((_,i)=>verified.has(f.id+':'+i)).length+' 份提取结果':'作品'}</p>`).join('')}
  <h3>个性化建议</h3>${box('ai','同意用 DeepSeek 核对分型依据并生成学习建议。（选填）',answers.ai)}`
}
function edit(){
  const body=[basics,ratings,()=>choice('goals','您希望孩子有哪些进步？（可多选）',opts.goals,true),attachments,review];
  draw(`<div class="workspace"><aside><h2>家长评测</h2>${titles.map((x,i)=>`<button type="button" data-action="goto" data-value="${i}" ${i>step?'disabled':''} class="${i===step?'active':''}"><span>${i+1}</span>${x}</button>`).join('')}</aside>
   <form id="survey" class="paper"><small>第 ${step+1} 步 / 5</small><h1>${titles[step]}</h1>${body[step]()}
   <div class="actions">${button(step?'上一步':'返回','prev','outline')}<button type="submit" class="primary">${step===4?'提交评测':'下一步'}</button></div></form></div>`);
  fileList();counter()
}
function missing(name,msg){
 const el=$('[name="'+name+'"]');el?.closest('fieldset')?.scrollIntoView({block:'center'});el?.focus({preventScroll:true});throw Error(msg)
}
function next(){
 if(step===0){
  for(const k of ['hand','schoolType','schoolLevel','math','chinese','quiz']){
    if(!answers[k])missing(k,'请完成此项选择。');
    if(answers[k]===opts.grades[5]&&(!(answers[k+'Full']>0)||!(answers[k+'Score']>=0)||answers[k+'Score']>answers[k+'Full']))missing(k,'请核对得分和满分。')
  }
 }
 if(step===1)for(const x of items)if(!(x.id in answers.scores))missing('rate_'+x.id,'请选一项，拿不准时选“不清楚”。');
 if(step===3&&!answers.attention)missing('attention','请按最近一次评估选择，未评估可以选“不清楚”。');
 if(step===3&&!answers.accept)missing('accept','请确认是否同意保存答卷和材料。');
 if(step<4){step++;edit();return}
 return submit()
}
async function submit(){
  message('正在核对评分和材料，请稍候…');
  await api('submit',{answers,files:files.map(f=>f.id),verified:[...verified],requestId});
  started=false;answers=null;files=[];
  await home();message('评测已提交。');
}
async function upload(kind,list){
 if(!answers.accept)throw Error('请先确认材料使用授权。');
 const a=Array.from(list);
 if(kind==='art'&&(a.length>1||files.some(f=>f.kind==='art')))throw Error('一次请选一件作品，替换前请移除旧文件。');
 if(files.length+a.length>8||[...a,...files].reduce((n,x)=>n+x.size,0)>64*1024*1024)throw Error('最多 8 份，合计不超过 64 MB。');
 for(const f of a){
   if(f.size>32*1024*1024)throw Error('单份文件不能超过 32 MB。');
   const fd=new FormData();fd.append('file',f);fd.append('kind',kind);fd.append('consent',!!answers.imageConsent);fd.append('guardian',answers.accept);
   message('正在处理 '+f.name+'…');
   files.push(await api('file',fd));fileList();
 }
 message('')
}
main.addEventListener('input',e=>{
 const el=e.target;if(!el.closest('#survey')||el.type==='file')return;
 const k=el.name;
 if(k.startsWith('rate_')){
  const id=k.slice(5),v=JSON.parse(el.value);answers.scores[id]=v;
  const p=el.closest('fieldset').querySelector('.parts');
  if(p){p.hidden=!(v>=3);if(p.hidden){p.querySelectorAll('input').forEach(c=>c.checked=false);delete answers.detail[id]}}
  counter()
 }else if(k.startsWith('proof_')){
  if(el.checked)verified.add(k.slice(6));else verified.delete(k.slice(6))
 }else if(k==='imageConsent'&&files.some(f=>f.kind==='art')){
  el.checked=answers.imageConsent;message('如需更改授权，请先移除作品，再重新上传。',true)
 }else if(k.startsWith('opt_')||['goals','sources'].includes(k)){
  const list=$$('input[name="'+k+'"]:checked').map(x=>x.value)
  if(k.startsWith('opt_'))answers.detail[k.slice(4)]=list;else answers[k]=list
 }else{
  if(el.type==='number'&&el.value==='')delete answers[k];
  else answers[k]=el.type==='checkbox'?el.checked:el.type==='number'?el.valueAsNumber:el.value;
  if(k==='math'||k==='chinese'){
   const hide=el.value!==opts.grades[5];$('#'+k+'Points').hidden=hide;
   if(hide)for(const n of ['Score','Full']){delete answers[k+n];$('[name="'+k+n+'"]').value=''}
  }
 }
})

let current,demo=false,fromList=false,group='全部',recordTab='answers';
const readPayload=id=>({id,teacher:staff,demo,...(staff&&!phone?{today:true}:{phone})});
async function readRecord(id,section){
  current=await api('read',readPayload(id));
  recordTab=staff?(section||(current.demo?'answers':'result')):'answers';
  await displayRecord()
}
function stepList(steps){
  if(!staff||!Array.isArray(steps?.checks))return '';
  const m=steps.model;
  const review=!m?'本次仅按问卷和已确认的材料核对。':
    m.invalid?'模型返回不完整，本次按原始证据计算。':
    !m.deltaMatch?'模型回传的韦氏分差与原分项不符，本次按原分项计算。':
    m.disagree?.length?'模型与规则的判断有差异，已按原始证据复核 '+m.disagree.join('、')+'。':'模型与规则的六项判断一致。';
  const rows=steps.checks.map(item=>{
    const status=item.kept?'已列入':!item.matched?'未列入':
      '符合条件，按顺序未保留';
    return `<li><b>${esc(dual(item.name))}</b><span class="${item.kept?'kept':''}">${status}</span><p>${esc(item.reason)}</p></li>`;
  });
  return `<details open class="checkSteps"><summary>逐项核对分型依据</summary><ol>${rows.join('')}</ol><p class="muted">${esc(review)}</p></details>`;
}
function resultBody(c){
  if(!staff)return '';
  const r=c.result;
  const indices=Object.entries(c.verifiedReports?.[0]?.indices||{}).sort((a,b)=>b[1]-a[1]);
  const high=indices[0],low=indices.at(-1);
  const spread=c.demo&&indices.length>1?`<p>${esc(high[0])}最高（${high[1]}），${esc(low[0])}最低（${low[1]}），相差 ${high[1]-low[1]} 分。</p>`:'';
  const notes=r.flags.filter(x=>!(c.demo&&x.startsWith('有报告未识别或未确认')));
  return `<div class="result"><h2>${r.types.map(x=>'<span>'+esc(dual(x))+'</span>').join('')||'再观察几个具体情境'}</h2>
  ${spread}${r.evidence.filter(t=>!spread||!t.startsWith('已确认的韦氏主指数')).map(t=>`<p>${esc(t)}</p>`).join('')}</div>
  ${stepList(r.steps)}
  ${r.facts.length?'<h3>这次较明显的表现</h3>'+r.facts.map(f=>`<p>${esc((c.demo?f.replace(/^计算 /,'原表数学综合 '):f).replace(/^(.+?) (\d+) 分（\1）$/,'$1 $2 分'))}</p>`).join(''):''}
  ${notes.map(t=>`<p class="note">${esc(t)}</p>`).join('')}
  ${r.plan?`<h3>可以这样试一次</h3><small>DeepSeek 生成的教学建议${r.comparison.length?' · '+esc(r.comparison.join(' / ')):''}</small><p>${esc(r.plan)}</p><p>${esc(r.observe)}</p>`:r.aiState==='未授权'?'':'<p class="muted">个性化建议暂未生成。</p>'}
  <h3>${four(c.answers)?'项间档差':'项间分差'}</h3><dl>${Object.entries(r.patterns).map(([k,v])=>`<div><dt>${esc(k)}</dt><dd>${v>0?'+':''}${v}</dd></div>`).join('')}</dl>
  <p class="muted">${four(c.answers)?'没有和偶尔合并为一档，经常、严重各高一档。正值表示前一项更明显。':'正值表示前项评分较高。'}执行项取书写、读题、学习分心、遗忘中第二高分。理解项取${c.demo?'原表数学综合':'计算'}、表达、听后处理的中位数。缺项不计算。</p>
  `
}
function fullForm(c){
 const a=c.answers,source=c.origin;
 const grade=k=>a[k]===opts.grades[5]?a[k+'Score']+' / '+a[k+'Full']:a[k];
 const fields=rows=>'<dl class="responses">'+rows.map(([k,title,val=a[k]])=>{
   const value=Array.isArray(val)?val.join('、'):val;
   const known=source?.fields.includes(k);
   const unavailable=source&&!known&&!['ai','imageConsent'].includes(k)&&!a[k]&&a[k]!==0;
   const show=unavailable?'档案未记录':value===0?0:value||'未填写';
   if(k==='dob'&&c.demo){
     if(!staff)return '';
     const t=c.teacherOriginal;
     const dob=a.dob||t?.original;
     const mismatch=dob&&t?.registered&&dob!==t.registered;
     const both=dob&&t?.registered===dob;
     const item=(title,v,by)=>`<div><dt>${title}</dt><dd>${esc(v)}<small>${by}</small></dd></div>`;
     if(!t&&!dob)return item(title,'未随答卷提供','演示档案');
     return (dob?item(title,dob,both?'家长原表与学生档案一致':'家长原表'):'')+
       (!both&&t?.registered?item(mismatch?'出生日期（请核对）':title,t.registered,mismatch?'学生档案，与家长原表不同':'学生档案，家长原表未记录'):'');
   }
   return `<div><dt>${title}</dt><dd>${esc(show)}${known?`<small>${source.mapped?.includes(k)?'据家长描述勾选':'档案记录'}</small>`:''}</dd></div>`
 }).join('')+'</dl>';
 return ` <h3>在校学习</h3>${fields([['dob','出生日期'],['sex','性别'],['grade','年级'],['hand','惯用手'],['schoolType','学校类型'],['schoolLevel','学校水平'],['hours','校内学习（小时）'],['minutes','放学后（分钟）'],['math','数学成绩',grade('math')],['chinese','语文成绩',grade('chinese')],['quiz','数学课堂小测']])}
 <h3>学习与日常表现 <small>${Object.values(a.scores).filter(n=>n!=null).length} / ${items.length} 项有记录</small></h3>
 ${items.map(({id,text,choices},i)=>{
   const n=a.scores[id], v=a.detail?.[id]||[];
   const origin=source&&n!=null?(id==='calc'?'原表数学':'原表'):'';
   return `<div class="scoreline"><div><span class="ordinal">${i+1}.</span>${esc(text)}
     ${choices.length&&(staff|| (four(a)?n>=3:n))?`<small>${v.length?(source?'据家长描述勾选　':'已选　')+esc(v.join('、')):'未勾选具体表现'}</small>`:''}</div>
     <strong>${ratingLabel(a,n)}${origin?`<small>${origin}</small>`:''}</strong></div>`
 }).join('')}
 <h3>家庭期望</h3>${fields([['goals','希望孩子有进步的方面']])}
 <h3>已有评估与作品说明</h3>${fields([['sources','已有评估'],['attention',source?'医院 ADHD 评估（家长自报）':'医院 ADHD 评估'],['med','用药或固定干预'],
 ...(staff||['age','iq','low','high','lowName','highName'].some(k=>a[k])?[['age','测评时年龄'],['iq','总智商'],['lowName','最低项'],['low','最低分'],['highName','最高项'],['high','最高分']]:[]),
 ['solo','作品完成方式'],['artTime','作品用时（分钟）'],['imageConsent','作品智能分析',a.imageConsent?'开启':'未开启'],['ai','个性化建议',a.ai?'开启':'未开启']])}`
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
function paperNotes(c,f,reasons){
  const lines=(f.lines||[]).map(line=>`<p>${esc(line)}</p>`).join('');
  if(f.kind==='art'){
    const w=c.works?.find(w=>w.valid);
    if(!w)return lines;
    const time=c.answers.artTime;
    const observed=w.observation?`<p>${esc(w.observation)}</p>`:'';
    let link='';
    if(c.result.steps?.art){
      const kept=c.result.types.includes('谱系');
      link=`<p>家长记录孩子独立完成这件作品，用时 ${esc(time)} 分钟。持续处理这些细节，${kept?'是本次判断谱系特征的依据之一。':'是这次任务中能持续专注的证据。'}</p>`
    }
    return lines+observed+link+`<small>结构 ${esc(w.complexity)}/10　细节 ${esc(w.detail)}/10　${esc(w.features.join('、'))}</small>`
  }
  return lines+(f.parts||[]).map(p=>{
    const reason=scoreReason(c,p.indices);
    if(reason)reasons.add(reason);
    const text=[...Object.entries(p.indices||{}).map(pair=>pair.join(' ')),...(p.flags||[])].join('　');
    return (text?`<p class="indexValues">${esc(text)}</p>`:'')+reason
  }).join('')
}
function documents(c){
  const reasons=new Set();
  const cards=[...c.files].sort((a,b)=>a.kind.localeCompare(b.kind)).map(f=>{
    const inline=staff&&f.kind==='report'||/\.(?:png|jpe?g|webp|gif|bmp)$/i.test(f.name)&&(c.demo||f.kind==='art');
    const notes=staff?paperNotes(c,f,reasons):'';
    return `<article class="doc"><div class="line"><h3>${esc(f.name)}</h3>${button('下载文件','download','outline',f.id)}</div>
      ${inline?`<div class="preview" data-file-index="${c.files.indexOf(f)}">正在加载…</div>`:''}
      ${notes?`<div class="fileLines">${notes}</div>`:''}</article>`
  }).join('');
  if(!staff)return cards||'<p>这次没有上传附件。</p>';
  const extra=(c.result.steps?.checks||[]).filter(x=>x.kept&&['2E','边缘智力'].includes(x.name)&&!reasons.size)
    .map(x=>`<div class="reason"><strong>${esc(dual(x.name))}</strong><p>${esc(x.reason)}</p></div>`).join('');
  return (cards||'<p>这次没有上传附件。</p>')+extra
}
function pagePreview(v){
  const loc=[v.member?`文件 ${v.member}`:'',v.page?`第 ${v.page} 页`:'原文',...v.flags].filter(Boolean).join(' · ');
  const view=v.image?`<img src="data:image/jpeg;base64,${esc(v.image)}" alt="${esc(loc)}">`:`<pre>${esc(v.excerpt)}</pre>`;
  return `<figure><figcaption>${esc(loc)}</figcaption>${view}</figure>`
}
async function loadDocuments(c){
  const base=readPayload(c.id);
  for(const slot of $$('.preview[data-file-index]')){
    if(!slot.isConnected)return;
    const f=c.files[Number(slot.dataset.fileIndex)],req={...base,file:f.id};
    try{
      if(staff&&!c.demo&&f.kind==='report'){
        const pages=await api('read',{...req,preview:true});
        if(!slot.isConnected)return;
        slot.innerHTML=pages.map(pagePreview).join('');
        if(!pages.length)slot.textContent='未定位到分项或诊断页，可下载原件查看。';
        continue
      }
      const data=await api('read',req,true);
      if(!slot.isConnected)return;
      const image=document.createElement('img');image.alt=f.name;
      const ext=f.name.split('.').pop().toLowerCase();
      const url=URL.createObjectURL(data.slice(0,data.size,'image/'+(ext==='jpg'?'jpeg':ext)));
      try{image.src=url;await image.decode();if(slot.isConnected)slot.replaceChildren(image)}
      finally{URL.revokeObjectURL(url)}
    }catch(e){if(slot.isConnected)slot.innerHTML=button('重新加载预览','section','outline','files')}
  }
}
async function displayRecord(){
 const c=current,sections={answers:'完整答卷',files:'作品与报告'};
 if(staff)sections.result='评测结果';
 if(!Object.hasOwn(sections,recordTab))recordTab='answers';
 const back=fromList?button('← 演示用户','demos','plain',group):button('← 返回记录','home');
 draw(`<section class="paper report">${back}<div class="line recordTitle"><h1>${esc(c.name)}的评测</h1>${staff?'<span>'+chips(c.result.types)+'</span>':''}</div>
 <p class="muted"><span>${c.demo?'演示用户 · 只读':'提交于'}</span>　<span>${c.demo&&!staff?dt(c.at).split(' ')[0]:dt(c.at)}</span>　<span>${c.files.length} 份材料</span></p>
 ${portraits(c.roles,true)}
 <div class="recordNav">${Object.entries(sections).map(([k,title])=>`<button data-action="section" data-value="${k}" aria-pressed="${k===recordTab}">${title}</button>`).join('')}</div>
 <div id="pane">${recordTab==='answers'?fullForm(c):recordTab==='files'?documents(c):resultBody(c)}</div>
 ${!staff&&!c.demo?button('删除本次记录及附件','remove','danger',c.id):''}</section>`)
 if(recordTab==='files')loadDocuments(c)
}
function showDemos(t='全部'){
 group=t;current=null;fromList=false;
 const byType=k=>examples.filter(x=>k==='全部'||(x.types.length?x.types:['待补充观察']).includes(k));
 const rows=byType(t);
 const filters=['全部',...groups,'待补充观察'];
 draw(`<section class="paper roster">${button('← 返回查询','home')}
 <h1>演示用户 <small>${examples.length} 人</small></h1>
 <div class="filters cohorts">${filters.map(x=>button(dual(x)+' '+byType(x).length,'demoType',x===t?'primary':'outline',x)).join('')}</div>
 ${!rows.length?`<p class="muted">暂无记录。</p>`: ''}
 <div class="demoRow demoHead" ${!rows.length?'hidden':''}><span>用户</span><span>教学方向</span><span>演示手机号</span><span>登录昵称</span><span>材料</span><span></span></div>
 ${rows.map(x=>`<div class="demoRow">
 <strong>${esc(x.name)}</strong><span class="kind">${x.types.map(t=>esc(dual(t))).join('<br>')||'待补充观察'}</span>
 <button class="copyCell" data-action="copy" aria-label="复制手机号 ${esc(x.phone)}">${esc(x.phone)}</button>
 <button class="copyCell" data-action="copy" aria-label="复制登录昵称 ${esc(x.nickname)}">${esc(x.nickname)}</button>
 <span class="count">${x.count} 份</span><div class="pair">${button('查看记录','profile','plain',x.phone)}${button('家长视图 ↗','family','outline',x.phone)}</div></div>`).join('')}</section>`)
}
function openParent(row){
 const tab=window.open('./#demo','_blank');
 if(!tab)throw Error('浏览器拦截了新窗口，请允许打开或复制登录信息。');
 const send=e=>{
   if(e.source!==tab||e.origin!==location.origin||e.data!=='profile-ready')return;
   removeEventListener('message',send);
   if(user&&examples?.includes(row))tab.postMessage({phone:row.phone,nickname:row.nickname},location.origin)
 };
 addEventListener('message',send);setTimeout(()=>removeEventListener('message',send),15000)
}
function receiveParent(){
 if(staff||location.hash!=='#demo'||!window.opener)return;
 history.replaceState({},'',location.pathname);
 const accept=e=>{
   if(e.origin!==location.origin||e.source!==window.opener||!e.data?.nickname)return;
   removeEventListener('message',accept);window.opener=null;
   const f=$('#login');f.elements.phone.value=e.data.phone;f.elements.nickname.value=e.data.nickname;
   f.requestSubmit()
 };
 addEventListener('message',accept);window.opener.postMessage('profile-ready',location.origin)
}

async function run(fn){
 if(busy)return;busy=true;message('');clearTimeout(window.liveTimer);
 const active=main.firstElementChild;
 if(active)active.inert=true;
 nav.inert=true;
 let failure='';
 try{await fn()}catch(e){
   const offline=e.message==='Failed to fetch'||(e instanceof TypeError&&staff&&$('#login'));
   failure=offline?'连接中断，请检查网络后重试。':e.message;
 }finally{busy=false;if(active)active.inert=false;nav.inert=false}
 if(failure){
   const field=staff&&$('#loginError');
   if(field){field.textContent=failure;field.focus()}
   else message(failure,true);
 }
}
let searchRun=0;
async function search(value){
  const turn=++searchRun, panel=$('#rows');
  phone=value;historyRows=[];panel.textContent=value?'正在查找…':'正在读取今日评测…';
  try{
    const res=await api('history',{teacher:true,...(value?{phone:value}:{today:true})});
    if(turn!==searchRun||!panel.isConnected)return;
    historyRows=res.rows;
    if(value){panel.innerHTML=rows();return}
    const people=res.people??res.rows.length;
    const count=people===res.rows.length?people+' 人':people+' 人 · '+res.rows.length+' 份';
    panel.innerHTML=`<h2 class="daily">今日评测 <small>${esc(count)}</small></h2>`+
      (historyRows.length?rows():'<p class="muted">今天还没有人提交评测。</p>')
  }catch(e){
    if(turn!==searchRun||!panel.isConnected)return;
    panel.textContent=e.message
  }
}
document.addEventListener('submit',e=>{
 e.preventDefault();const f=e.target;const d=Object.fromEntries(new FormData(f));
 if(staff&&f.id==='search'){search(d.phone);return}
 run(async()=>{
  if(f.id==='login'){
    const res=await api(staff?'teacher':'enter',staff?d:{...d,transfer:restore});
    if(staff){roleNames=res.roleNames||{};groups=Object.keys(roleNames)} user=res.name;demo=!staff&&res.demo===true;restore=null;if(!staff||!openAfterLogin)await home();

    if(staff&&openAfterLogin){
      if(openAfterLogin==='#demos'){
        openAfterLogin='';examples=await api('examples');showDemos();return
      }
      const filter='全部';
      openAfterLogin='';returnPage=home;await openLibrary(filter)
    }
  }
  else await next()
 })
});
document.addEventListener('click',e=>{
 const btn=e.target.closest('[data-action]');if(!btn)return;
 const {action:k,value:v}=btn.dataset;
 run(async()=>{
  if(k==='faq'&&staff&&user){
   if(!$('.topics')){
     const demo=$('.filters [data-action=demoType].primary');
     if(current&&$('.report'))returnPage=readRecord.bind(null,current.id,recordTab);
     else returnPage=demo?showDemos.bind(null,demo.dataset.value):home
   }
   await openLibrary()
  }else if(k==='filter'&&staff&&user){const q=$('#questionSearch').value;library(v);$('#questionSearch').value=q;$('#questionSearch').dispatchEvent(new Event('input'));$('.topics [aria-pressed=true]').focus({preventScroll:true})}
  else if(k==='back'&&staff&&user)await (returnPage||home)()
  else if(k==='home'){if(staff&&btn.closest('nav'))phone='';await home()}
  else if(k==='start')newForm()
  else if(k==='prev'&&step===0){if(confirm('离开会清空未提交的答案。确定返回？')){started=false;await home()}}
  else if(k==='prev'||k==='goto'){step=k==='prev'?step-1:+v;edit()}
  else if(k==='read')await readRecord(v)
  else if(k==='transfer'){
    const data=await api('transfer');$('#transfer').innerHTML=`<label>请复制给自己<input readonly value="${esc(data.url)}"></label>`;$('#transfer input').select()
  }else if(k==='discard'){
    await api('discard',{id:v});files=files.filter(x=>x.id!==v);verified.forEach(x=>{if(x.startsWith(v+':'))verified.delete(x)});
    if(!files.some(f=>f.kind==='art')){delete answers.solo;delete answers.artTime;$$('#artInfo input').forEach(x=>{if(x.type==='radio')x.checked=false;else x.value=''})}
    fileList()
  }else if(k==='remove'&&confirm('将永久删除这次评测和附件，确定删除？')){await api('remove',{id:v});current=null;await home()}
  else if(k==='exit'||k==='forget'){
    if(started&&!confirm('离开会清空未提交的答案。确定退出？'))return;
    await api('exit',{teacher:staff,demo,forget:k==='forget'});started=false;location.reload()
  }else if(k==='download'){
    const blob=await api('read',{...readPayload(current.id),file:v},true),u=URL.createObjectURL(blob);
    const a=document.createElement('a');a.href=u;a.download=current.files.find(x=>x.id===v).name;a.click();setTimeout(()=>URL.revokeObjectURL(u),10000)
  }else if(k==='demos'&&staff&&user){examples=await api('examples');showDemos(v||'全部')}
  else if(k==='demoType')showDemos(v)
  else if(k==='copy'){await navigator.clipboard.writeText(btn.textContent);message('已复制'+(btn.textContent.startsWith('1')?'手机号':'登录昵称'));window.liveTimer=setTimeout(()=>message(''),1700)}
  else if(k==='profile'&&staff){
    const row=examples.find(x=>x.phone===v);phone=v;historyRows=[];fromList=true;await readRecord(row.id);historyRows=[{id:row.id,at:current.at,name:row.name,types:current.result.types,demo:true}]
  }else if(k==='family'&&staff)openParent(examples.find(x=>x.phone===v))
  else if(k==='section'){
    if(!staff&&v!=='answers'&&v!=='files')return;
    recordTab=v;await displayRecord();
    $('.recordNav [aria-pressed=true]')?.focus({preventScroll:true})
  }
 })
});
document.addEventListener('change',e=>{const f=e.target;if(f.type==='file'){const list=Array.from(f.files);f.value='';run(()=>upload(f.dataset.kind,list))}});
for(const k of ['dragover','dragleave','drop'])document.addEventListener(k,e=>{
 e.preventDefault();const node=e.target.closest('.drop');if(!node)return;
 node.classList.toggle('drag',k==='dragover');
 if(k==='drop'){const list=Array.from(e.dataTransfer.files);run(()=>upload(node.dataset.kind,list))}
});
window.addEventListener('beforeunload',e=>{if(started){e.preventDefault();e.returnValue=''}});
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
fetch('assets/form.json').then(r=>r.json()).then(data=>{
 form=data;opts=form.options;items=form.items;login();receiveParent()
}).catch(()=>message('问卷未加载，请刷新页面重试。',true))
