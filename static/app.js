'use strict';
const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
const main=$('#main'),nav=$('#nav'),live=$('#live'),staff=location.pathname.endsWith('/teacher/');
const esc=x=>String(x??'').replace(/[&"<>']/g,c=>({'&':'&amp;','"':'&quot;',"'":'&#39;','<':'&lt;','>':'&gt;'}[c]));
const dt=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
const groups=['2E','边缘智力','ADHD','谱系','读写障碍','天赋'];
const friendly={'2E':'2E · 能力差异','边缘智力':'边缘智力 · 多项基础支持','ADHD':'ADHD · 注意与执行','谱系':'谱系倾向 · 互动与适应','读写障碍':'读写障碍 · 读写支持','天赋':'天赋 · 拓展学习'};
const purpose='这是教学支持方向，不能用于确认或排除医学诊断。';
let contextToken='';
let restore=new URLSearchParams(location.hash.slice(1)).get('restore');
if(restore)history.replaceState({},'',location.pathname);
let form,opts,items,qa,user='',phone='',answers,files=[],verified=new Set(),step=0,requestId,historyRows=[],busy=false,examples,returnPage,started=false;
const button=(title,act,cls='plain',value='')=>`<button type="button" class="${cls}" data-action="${act}" data-value="${esc(value)}">${esc(title)}</button>`;
const box=(name,title,checked=false)=>`<label class="check"><input type="checkbox" name="${name}" ${checked?'checked':''}><span>${title}</span></label>`;
const chips=types=>types.map(t=>`<span class="chip">${esc(t)}</span>`).join(' ')||'待补充观察';
const titles=['在校学习','学习与日常表现','家庭期望','评估与材料','核对并提交'];
function draw(html){
  nav.innerHTML=(user?`<span class="name">${esc(user)}</span>`:'')+(staff&&user?button('查记录','home')+button('示例','demos'):'')+button('家长问答','faq')+(user?button('退出','exit'):'');
  main.innerHTML=html;window.scrollTo(0,0);message('');
}
function message(s,error=false){live.textContent=s;live.className=error?'error':'';if(error)window.liveTimer=setTimeout(()=>{live.textContent=''},5200)}
async function api(url,data={},blob=false){
  const fd=data instanceof FormData;
  const r=await fetch('api/'+url,{method:'POST',headers:{'X-Profile':'1',...(contextToken?{'X-Profile-Context':contextToken}:{}),...(fd?{}:{'Content-Type':'application/json'})},body:fd?data:JSON.stringify(data)});
  if(!r.ok){
    const err=await r.json().catch(()=>({}));
    if(!['enter','teacher'].includes(url)&&(r.status===401||(staff&&[403,409,503].includes(r.status)))){
      user='';contextToken='';current=null;started=false;answers=null;files=[];phone='';historyRows=[];examples=null;returnPage=null;login()
    }
    throw Error(err.detail|| (r.status===413?'文件过大，请缩小后重试。':'请求未完成，请稍后重试。'));
  }
  if(['teacher','enter'].includes(url))contextToken=r.headers.get('X-Profile-Context')||'';
  return blob?r.blob():r.json();
}
function login(){
  document.title=(staff?'教师查询':'家长评测')+' · 铁三角学习图谱';
  draw(`<section class="entry">
    <div class="story"><h1>${staff?'评测记录查询':'孩子的学习图谱'}</h1>
    <p>${staff?'按家庭查找历次评测、报告和作品。':'从学习和日常表现中，找到适合孩子的下一步。'}</p>
    <img class="art" src="assets/map.svg" alt="" /><div class="legend"><i></i>${staff?'教师工作台':'家长评测'}<span>铁三角教育</span></div></div>
    <form id="login" class="entryForm">
    <h2>${staff?'教师登录':restore?'在本机恢复评测':'开始或查看评测'}</h2>
    <p class="muted">${staff?'仅限在职且账号已启用的正式教师查询。':'再次查看时，请使用评测时的手机号、昵称和浏览器。'}</p>
    ${staff?`<label>教师姓名或邮箱<input name="login" required maxlength="254" autocomplete="username" aria-describedby="loginHelp loginError"></label>
    <p id="loginError" role="alert" tabindex="-1"></p>`:`<label>家长手机号<input type="tel" name="phone" inputmode="numeric" pattern="1[3-9][0-9]{9}" autocomplete="tel-national" maxlength="11" required placeholder="11 位手机号"></label>
    <label>孩子昵称<input name="nickname" required maxlength="28" placeholder="请勿使用真实姓名" autocomplete="off"></label>
    ${box('consent','我是监护人，同意用以上信息关联评测。')}
    <details class="privacy"><summary>隐私与换设备说明</summary>${privacy()}</details>`}
    <button class="primary full" type="submit">${staff?'进入查询站':'进入评测页'} <span aria-hidden="true">→</span></button>
    ${staff?`<p class="muted" id="loginHelp"><span>首次使用这个浏览器，请先</span><a href="/dashboard/login" target="_blank" rel="noopener noreferrer">登录铁三角学生库 ↗</a></p>
    <a class="parentEntry" href="./">我是家长，去评测或查看结果 →</a>`:''}
    </form></section>`);
  $('#login input[name=login]')?.addEventListener('input',()=>{$('#loginError').textContent=''})
}
function privacy(){return `<p>铁三角用手机号和昵称关联本机访问凭据。换设备前，请先在原设备的记录页生成一次性链接。公共设备上请选“退出并移除此设备”。</p><p>答卷、报告与作品用于教学，提交后所有获准的在职教师均可用完整手机号查阅。你可以在记录页删除。未提交的临时附件在 24 小时后清理。请遮住姓名、学校、证件号和人脸。</p><p>智能分析可选，开启后会将不含身份字段的评分、选项、目标和核对后的报告指标交给 DeepSeek。作品图片需另行同意。未经同意不发送原件。需要帮助请联系负责老师。</p>`}
async function home(){
  if(staff){draw(`<section class="paper"><h1>按手机号查找评测</h1><form id="search" class="search"><input aria-label="家长手机号" type="tel" name="phone" placeholder="完整的家长手机号" maxlength="11" pattern="1[3-9][0-9]{9}" value="${esc(phone)}" required><button class="primary">查找记录</button></form><div id="rows">${phone?rows():'<p class="muted">仅限授权教学查阅。查询和附件下载均留有记录。</p>'}</div></section>`);return}
  const result=await api('history');
  user=result.name;historyRows=result.rows;
  draw(`<section class="paper"><div class="line"><h1>${esc(user)}的评测</h1>${button('开始新评测','start','primary')}</div>
   ${historyRows.length?rows():`<div class="empty"><h2>第一次填写</h2><p>按近三个月的表现作答。成绩参考最近一学期。没观察过、拿不准的项目选“不清楚”。</p><p>有韦氏报告或孩子的作品，可以准备好文件，在最后一步上传。</p></div>`}
   <details><summary>更换设备或使用公共电脑</summary><p>新设备不会自动显示旧记录。用原设备生成一次性链接，发给自己，在新设备输入相同的手机号和昵称。链接 10 分钟内有效，请勿转发给他人。</p>
    ${historyRows.length?button('生成一次性链接','transfer','outline'):''} ${button('退出并移除此设备','forget')}<div id="transfer"></div></details></section>`)
}
function rows(){return historyRows.length?`<div class="rows"><div class="row muted"><span>孩子昵称</span><span>评测时间</span><span>教学方向</span><span></span></div>${historyRows.map(r=>`<div class="row"><b>${esc(r.name)}</b><span>${dt(r.at)}</span><span>${chips(r.types)}</span>${button('查看结果','read','outline',r.id)}</div>`).join('')}</div>`:'<p>未找到这个手机号的评测，请核对号码。</p>'}
function faq(list){
  return list.map(i=>{
    const q=qa[i];
    if(!q)return '';
    const answer=q.a.split('\n\n').map(text=>`<p>${esc(text)}</p>`).join('');
    return `<details class="qa"><summary>${esc(q.q)}</summary><div class="answer">${answer}</div></details>`;
  }).join('');
}
function library(filter='全部'){
  const types=['全部',...groups,'交叉问题'];
  const titles=['全部','能力差异','基础理解','专注习惯','日常交往','阅读书写','拓展学习','交叉问题'];
  const filters=types.map((t,i)=>`<button type="button" class="${t===filter?'primary':'outline'}" data-action="filter" data-value="${esc(t)}" aria-pressed="${t===filter}">${titles[i]}</button>`).join('');
  draw(`<section class="paper">${button('← 返回','back')}<h1>家长问答</h1>
   <div class="filters topics" role="group" aria-label="按问题筛选">${filters}</div>
   ${faq(qa.flatMap((q,i)=>filter==='全部'||(filter==='交叉问题'?q.for.length>1:q.for.includes(filter))?[i]:[]))}</section>`)
}
function newForm(){
  answers={scores:{},detail:{},goals:[],sources:[],ai:false,imageConsent:false};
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
function ratings(){
  return `<p>按近三个月的表现凭第一印象打分。0 分完全不符合，10 分完全符合。没机会观察就选“不清楚”。</p><p class="muted">有多种表现时可点选符合的细节。专注时间不计手机、电视或音频。</p>
  <div id="count"></div>${items.map((x,i)=>{
    const n=answers.scores[x.id];
    return `<fieldset class="rating" id="r${i}"><legend><span>${i+1}.</span> ${esc(x.text)}</legend>
      <div class="scale">${[0,1,2,3,4,5,6,7,8,9,10,null].map(k=>`<label><input type="radio" name="rate_${x.id}" value="${k}" ${n===k?'checked':''}><span>${k??'不清楚'}</span></label>`).join('')}</div>
      ${x.choices.length?`<div class="parts" ${!n?'hidden':''}><small>符合的表现（可多选）</small>${x.choices.map(z=>`<label><input type="checkbox" name="opt_${x.id}" value="${esc(z)}" ${answers.detail[x.id]?.includes(z)?'checked':''}>${esc(z)}</label>`).join('')}</div>`:''}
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
  <p>材料均可选。请先遮住姓名、学校、证件号和人脸。支持 JPG、PNG、HEIC、WebP、PDF、Word 和 ZIP，单份最多 32 MB，合计最多 8 份、64 MB。PDF 最多 24 页。压缩包请勿加密或嵌套。</p>
  ${box('accept','我是监护人，同意铁三角加密保存本次答卷及所选材料，供获准的在职教师查阅和安排教学。',answers.accept)}
  <details><summary>查看数据使用和删除说明</summary>${privacy()}</details>
  ${drop('report','上传评估报告或韦氏分数页')}
  <details ${answers.age||answers.low||answers.iq?'open':''}><summary>做过韦氏测评但没有报告，可手填</summary>
  <div class="grid">${input('age','测评时年龄（岁）','number','min="2" max="30" step="any"')}${input('iq','总智商','number','min="30" max="200"')}</div>
  ${[['low','最低'],['high','最高']].map(([k,n])=>`<div class="grid">${input(k+'Name',n+'项名称','text','placeholder="例如 工作记忆" maxlength="30"')}${input(k,n+'项指数分','number','min="30" max="170"')}</div>`).join('')}</details>
  <h3>近期作品（选填）</h3>
  <p>请选一件作品，如绘画或模型。多页文件只分析首页。实际用时请按观察填写，拿不准可以留空。</p>
  ${box('imageConsent','同意将去除文件元数据的作品图交给 DeepSeek 分析结构和细节。请在上传前勾选，否则只供教师查看。',answers.imageConsent)}
  ${drop('art','上传一件作品')}
  <div id="artInfo" ${files.some(f=>f.kind==='art')?'':'hidden'}>${input('artTime','实际投入时间（分钟，不含休息）','number','min="1" max="100000"')}${choice('solo','完成方式',['独立完成','有人帮助','不清楚'])}</div>`
}
function fileList(){
  for(const k of ['report','art']){
    if(!$('#'+k+'List'))return;
    $('#'+k+'List').innerHTML=files.filter(f=>f.kind===k).map(f=>`<div class="uploaded"><div class="line"><b>${esc(f.name)}</b>${button('移除','discard','plain',f.id)}</div>
      ${f.parts.map((p,i)=>{
        if(k==='art')return p.valid?`作品结构复杂度 ${p.complexity}/10，细节度 ${p.detail}/10 · ${esc(p.features.join('、'))}`:(f.imageConsent?'未获得可靠图像分析，已留给老师。':'仅供教师查看。')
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
  }).join('')}</dl><details><summary>查看 25 项评分与细节</summary>${items.map(x=>`<div class="scoreline"><div>${esc(x.text)}<small>${esc(d.detail?.[x.id]?.join('、'))}</small></div><strong>${d.scores[x.id]??'不清楚'}</strong></div>`).join('')}</details>`
}
function review(){
  return summary(answers)+`<h3>附带材料（${files.length}）</h3>${files.map(f=>`<p>${esc(f.name)} · ${f.kind==='report'?'确认 '+f.parts.filter((_,i)=>verified.has(f.id+':'+i)).length+' 份提取结果':'作品'}</p>`).join('')}
  <h3>个性化建议</h3>${box('ai','同意将去身份的评分、具体表现、成绩档、目标、已确认的报告指标和获准的作品分析结果发送给 DeepSeek，生成教学建议。',answers.ai)}
  <p class="muted">不勾选也可提交，仍可查看教学方向与家长问答。手机号、昵称、用药信息和报告原件不发送给模型。</p>`
}
function edit(){
  const body=[basics,ratings,()=>choice('goals','您希望孩子有哪些进步？（可多选）',opts.goals,true),attachments,review];
  draw(`<div class="workspace"><aside><h2>家长评测</h2>${titles.map((x,i)=>`<button type="button" data-action="goto" data-value="${i}" ${i>step?'disabled':''} class="${i===step?'active':''}"><span>${i+1}</span>${x}</button>`).join('')}</aside>
   <form id="survey" class="paper"><small>第 ${step+1} 步 / 5</small><h1>${titles[step]}</h1>${body[step]()}
   <div class="actions">${button(step?'上一步':'返回','prev','outline')}<button type="submit" class="primary">${step===4?'提交并查看结果':'下一步'}</button></div></form></div>`);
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
 if(step===1)for(const x of items)if(!(x.id in answers.scores))missing('rate_'+x.id,'请评分或选择“不清楚”。');
 if(step===3&&!answers.attention)missing('attention','请按最近一次评估选择，未评估可以选“不清楚”。');
 if(step===3&&!answers.accept)missing('accept','提交前请确认监护人授权。');
 if(step<4){step++;edit();return}
 return submit()
}
async function submit(){
  message('正在核对评分和材料，请稍候…');
  const r=await api('submit',{answers,files:files.map(f=>f.id),verified:[...verified],requestId});
  started=false;answers=null;files=[];
  await readRecord(r.id);
}
async function upload(kind,list){
 if(!answers.accept)throw Error('请先确认材料使用授权。');
 const a=Array.from(list);
 if(kind==='art'&&(a.length>1||files.some(f=>f.kind==='art')))throw Error('一次请选一件作品，替换前请移除旧文件。');
 if(files.length+a.length>8||[...a,...files].reduce((n,x)=>n+x.size,0)>64*1024*1024)throw Error('最多 8 份，合计不超过 64 MB。');
 for(const f of a){
   if(f.size>32*1024*1024)throw Error('单份文件不能超过 32 MB。');
   const fd=new FormData();fd.append('file',f);fd.append('kind',kind);fd.append('consent',!!answers.imageConsent);fd.append('guardian',true);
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
  if(p){p.hidden=!v;if(!v){p.querySelectorAll('input').forEach(c=>c.checked=false);delete answers.detail[id]}}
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

let current;
const readPayload=id=>({id,phone,teacher:staff});
async function readRecord(id){
  current=await api('read',readPayload(id));const c=current,r=c.result;
  draw(`<section class="paper report">${button('← 返回记录','home')}
  <h1>${esc(c.name)}的学习图谱</h1><p class="muted">${dt(c.at)} · ${purpose}</p>
  <div class="result"><h2>${r.types.map(x=>'<span>'+esc(friendly[x])+'</span>').join('')||'再观察几个具体情境'}</h2>
  ${r.evidence.map(t=>`<p>${esc(t)}</p>`).join('')}</div>
  ${r.facts.length?'<h3>这次较明显的表现</h3>'+r.facts.map(f=>`<p>${esc(f)}</p>`).join(''):''}
  ${r.flags.map(t=>`<p class="note">${esc(t)}</p>`).join('')}
  ${r.plan?`<h3>可以这样试一次</h3><small>DeepSeek 生成的教学建议${r.comparison.length?' · '+esc(r.comparison.join(' / ')):''}</small><p>${esc(r.plan)}</p><p>${esc(r.observe)}</p>`:`<p class="muted">${r.aiState==='未授权'?'本次使用问卷规则和教学问答。':'智能建议暂未生成，以下按教学规则匹配。'}</p>`}
  <h2>适合这次情况的问答</h2>${faq(r.qa)}
  <details><summary>本次答卷与项间分差</summary>${summary(c.answers)}
  <h3>同一孩子的项间分差</h3><dl>${Object.entries(r.patterns).map(([k,v])=>`<div><dt>${esc(k)}</dt><dd>${v>0?'+':''}${v}</dd></div>`).join('')}</dl>
  <p>正值表示前项评分较高。执行项取书写、读题、学习分心、遗忘，理解项取计算、表达、听后处理。缺项不计算。</p></details>
  <h3>本次材料（${c.files.length}）</h3>
  ${c.files.map(f=>`<div class="line"><span>${esc(f.name)}</span>${button('下载原件','download','outline',f.id)}</div>`).join('')}
  ${c.verifiedReports.map(p=>`<p>已确认 · ${esc([...Object.entries(p.indices).map(x=>x.join(' ')),...p.flags].join('，'))}</p>`).join('')}
  ${c.works.map(w=>`<p>作品结构 ${w.complexity}/10 · 细节 ${w.detail}/10 · ${esc(w.features.join('、'))}</p>`).join('')}
  ${!staff?button('删除本次记录及附件','remove','danger',id):''}</section>`)
  $('.qa')?.setAttribute('open','')
}
function showDemos(t=groups[0]){
 draw(`<section class="paper">${button('← 返回查询','home')}<h1>教学案例</h1><p>来自铁三角真实档案的去标识节选。每组两例，旧表和新问卷题目不同，不能用这些节选还原完整评测。天赋组是高成绩、高认知表现的候选对照。</p>
 <div class="filters">${groups.map(x=>button(x,'demoType',x===t?'primary':'outline',x)).join('')}</div>
 ${examples.filter(x=>x.group===t).map((x,i)=>`<article><h2>${t} · 案例 ${i+1}</h2><small>${esc(x.note)}</small><h3>${esc(x.subject)}</h3><p>${esc(x.facts.join('　'))}</p><p>${esc(x.lesson)}</p></article>`).join('')}
 ${faq(qa.flatMap((x,i)=>x.for.includes(t)?[i]:[]))}</section>`)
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
async function search(){
  const res=await api('history',{phone,teacher:true}); historyRows=res.rows;$('#rows').innerHTML=rows()
}
document.addEventListener('submit',e=>{
 e.preventDefault();const f=e.target;const d=Object.fromEntries(new FormData(f));
 run(async()=>{
  if(f.id==='login'){
    const res=await api(staff?'teacher':'enter',staff?d:{...d,consent:!!d.consent,transfer:restore});
    user=res.name;restore=null;await home()
  }else if(f.id==='search'){phone=d.phone;historyRows=[];$('#rows').textContent='正在查找…';try{await search()}catch(err){if($('#rows'))$('#rows').textContent='查询未完成。';throw err}}
  else await next()
 })
});
document.addEventListener('click',e=>{
 const btn=e.target.closest('[data-action]');if(!btn)return;
 const {action:k,value:v}=btn.dataset;
 run(async()=>{
  if(k==='faq'){
   if(!$('.filters')||!main.querySelector('.qa')||$('.filters [data-action=demoType]'))returnPage=started?edit:!user?login:current&&$('.report')?()=>readRecord(current.id):home;
   library()
  }else if(k==='filter'){library(v);$('.topics [aria-pressed=true]').focus({preventScroll:true})}
  else if(k==='back')await (returnPage||login)()
  else if(k==='home')await home()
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
  }else if(k==='remove'&&confirm('将永久删除这次答卷、结果和附件，确定删除？')){await api('remove',{id:v});current=null;await home()}
  else if(k==='exit'||k==='forget'){
    if(started&&!confirm('离开会清空未提交的答案。确定退出？'))return;
    await api('exit',{teacher:staff,forget:k==='forget'});started=false;location.reload()
  }else if(k==='download'){
    const blob=await api('read',{...readPayload(current.id),file:v},true),u=URL.createObjectURL(blob);
    const a=document.createElement('a');a.href=u;a.download=current.files.find(x=>x.id===v).name;a.click();setTimeout(()=>URL.revokeObjectURL(u),10000)
  }else if(k==='demos'){examples=await api('examples');showDemos()}
  else if(k==='demoType')showDemos(v)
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
Promise.all(['form','qna'].map(k=>fetch('assets/'+k+'.json').then(r=>r.json()))).then(data=>{
 [form,qa]=data;opts=form.options;items=form.items;
 if(location.hash==='#qna'||location.hash==='#qna-cross'){
   const cross=location.hash==='#qna-cross';
   history.replaceState({},'',location.pathname+location.search);
   library(cross?'交叉问题':'全部');
 }else login()
}).catch(()=>message('问卷未加载，请刷新页面重试。',true))
