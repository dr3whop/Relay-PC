"use strict";
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const I=(k,c='')=>`<svg class="${c}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyphs[k]||''}</svg>`;
const tile=(name,c="")=>`<span class="tile ${c}">${I(name)}</span>`;
const btn=(name,msg,icon='',cls='secondary',id='')=>`<button type="button" class="${cls}" data-do="${name}" data-id="${esc(id)}">${icon?I(icon):''}${esc(msg)}</button>`;
const mini=(action,icon,label,id='')=>`<button type="button" class="icon" data-do="${action}" data-id="${esc(id)}" title="${esc(label)}" aria-label="${esc(label)}">${I(icon)}</button>`;
const when=t=>new Date(t*1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
const empty=(icon,title,msg,action='')=>`<div class="empty">${tile(icon)}<h3>${title}</h3><p>${msg}</p>${action}</div>`;
const modes={chat:['Chat','MessageSquare','Ask questions or work with attachments.'],agent:['Agent','Bot','Use calculation and file tools. Review PC actions.'],docx:['Word','FileText','Draft a Word document.'],xlsx:['Excel','FileSpreadsheet','Prepare a spreadsheet from rows of data.'],pptx:['Slides','Presentation','Make a PowerPoint outline with simple slides.'],comfy:['ComfyUI','Image','Prepare a prompt for a trusted workflow.'],launch:['Open app','Monitor','Propose a Windows app launch.']};
const statusLabel={done:'Complete',queued:'Queued',running:'Working',review:'Review',applying:'Applying',failed:'Failed',cancelled:'Stopped'};
const active=s=>['queued','running','review','applying'].includes(s);
const badge=j=>`<span class="state ${j.state}">${j.state==='queued' && j.due>Date.now()/1000+2?'Scheduled':statusLabel[j.state]}</span>`;
const authKey="relay.device";
let ticket=localStorage.getItem(authKey)||'', data=null, current='', view='new', mode='chat', option='', files=[], due=0, busy=false, topicData=[], version='', filter='All', toastTimer, polling=false, liveDialog='', lastGood=0, lastCheck=0, online=null, forcedBottom=true, isUploading=false;
document.querySelectorAll('[data-icon]').forEach(el=>el.insertAdjacentHTML('afterbegin',I(el.dataset.icon)));
$('gateHelp').textContent=location.hostname==='127.0.0.1'?'Enter the PC unlock code shown in the Relay window.':'Open Pair phone in Relay on your PC, then enter the temporary code.';
function notify(m){
  if($('dialog').open&&$('msg')){$('msg').textContent=m;return}
  $('snack').textContent=m;$('snack').hidden=false;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('snack').hidden=true,4400);
}
function popup(title,body,id='popup'){
  liveDialog=id;
  $('dialogbody').innerHTML=`<div class="split dhead"><h2>${esc(title)}</h2>${mini('close','X','Close')}</div><div class="stack">${body}<div class="err" id="msg" role="alert"></div></div>`;
  if(!$('dialog').open)$('dialog').showModal();
  $('dialog').scrollTop=0;
}
function closePop(){if($('dialog').open)$('dialog').close();liveDialog=''}
$('dialog').addEventListener('close',()=>{$('dialogbody').replaceChildren();liveDialog=''});
$('dialog').addEventListener('click',e=>{if(e.target===$('dialog')&&e.target.getBoundingClientRect().top>e.clientY)closePop()});
function lock(){
  ticket=''; localStorage.removeItem(authKey);closePop();
  $('shell').hidden=true;$('gate').hidden=false;
  data=null;$('code').value='';
}
async function api(route,body={},file=null){
  const r=await fetch('/api/'+route,{method:'POST',credentials:'omit',cache:'no-store',headers:{'X-Relay':'1',Authorization:'Bearer '+ticket,'Content-Type':file?'application/octet-stream':'application/json'},body:file||JSON.stringify(body)});
  if(r.status===401)lock();
  if(route==='download'&&r.ok)return r.blob();
  const v=await r.json();
  if(!r.ok)throw Error(v.error||'Could not complete request.');
  return v;
}
async function unlock(code){
  $('gateError').textContent='';
  try{
    if(code){ticket=(await api('login',{code})).token;localStorage.setItem(authKey,ticket)}
    if(!ticket)return;
    data=await api('home');lastGood=Date.now();
    $('gate').hidden=true;$('shell').hidden=false;
    await navigate('new');if(data.pc){probe()}
  }catch(e){$('gateError').textContent=e.message}
}
$('unlock').onsubmit=e=>{e.preventDefault();unlock($('code').value.trim())};
function shortModel(){
  let id=(mode==='agent'&&data.agent_model)||data.model||'';
  return id.replace(/^.*\//,'').replace(/-uncensored-heretic-v3(-gguf)?/i,' · Heretic').replace(/\.gguf$/,'')||'Choose model'
}
function renderSidebar(){
  if(!data)return;
  let activeJobs=data.items.filter(j=>active(j.state)).length;
  $('nav').innerHTML=[['tasks','ListChecks','Tasks',activeJobs],['files','FolderClosed','Files',0],['memory','NotebookText','Memory',0]].map(([v,ic,t,n])=>`<button data-do="${v}" class="${view===v?'active':''}">${I(ic)}${t}${n?`<span class="count">${n}</span>`:''}</button>`).join('');
  $('recent').innerHTML=data.topics.map(t=>`<button data-do="chat" class="${current===t.topic?'active':''}" data-id="${t.topic}" title="${esc(t.title)}">${esc(t.title)}</button>`).join('')||'<p>Your conversations will appear here.</p>';
  $('foot').innerHTML=(data.pc?btn('phone','Pair phone','Smartphone',''):'')+btn('diagnose','PC status','Cpu','')+btn('settings',data.pc?'Settings':'This device','Settings','');
  $('model').innerHTML=`<span class="dot ${data.model&&online!==false?'ok':''}"></span><span class="cut">${esc(online===false?'LM Studio offline':shortModel())}</span>${I('ChevronDown')}`;
  $('model').title=data.model||'Connect to LM Studio';
}
function resetDraft(){
  mode='chat';files=[];option='';due=0;$('prompt').value='';
}
function renderComposer(){
  $('mode').innerHTML=I(modes[mode][1])+modes[mode][0]+I('ChevronDown');
  $('chips').innerHTML=files.map((f,i)=>`<button class="chip" data-do="detach" data-id="${i}" title="Remove attachment">${I('Paperclip')}<span class="cut">${esc(f)}</span>${I('X')}</button>`).join('')+(due?btn('unschedule',when(due),'X','chip'):'')+(mode==='comfy'?btn('comfy',option,'Image','chip'):'');
  $('below').textContent=mode==='agent'?'Relay will ask before making changes on your PC.':(['docx','xlsx','pptx','comfy'].includes(mode)?'Review your draft before it runs or saves.':'');
  $('send').disabled=busy||isUploading;
  $('clock').classList.toggle('activebtn',!!due);
  $('prompt').placeholder=mode==='agent'?'Describe a task for your PC…':mode==='chat'?'Ask a question or describe a task…':mode==='comfy'?'Describe the scene to render…':'Describe what to create…';
  renderSidebar()
}
function hero(){
  let hour=new Date().getHours(),greeting=hour<12?'Good morning':hour<18?'Good afternoon':'Good evening';
  $('title').textContent='New chat';
  $('page').innerHTML=`<section class="welcome wrapbox"><div class="hero"><h1>${greeting}, Drew.</h1><p>What would you like to work on?</p></div><div id="slot"></div>
    <div id="setup"></div>
    <div class="ideas">${[['create','FileText','Create a document','blue'],['analyze','FileChartColumn','Analyze a file',''],['pc','Monitor','Run a PC task','gold'],['comfy','Layers3','Use ComfyUI','violet']].map(([a,i,t,c])=>`<button class="idea" data-do="${a}">${tile(i,c)}${t}</button>`).join('')}</div>
    </section>`;
  $('slot').replaceWith($('compose'));$('compose').hidden=false;renderComposer();renderSetup();
}
function renderSetup(){
  if(!$('setup'))return;
  $('setup').innerHTML=(!data.model||online===false)?`<div class="setup">${I('Unplug')}<div class="grow"><strong>${data.model?'Reconnect LM Studio':'Connect your local model'}</strong><p>${data.pc?'Start the server in LM Studio’s Developer tab, then choose your model.':'Choose a model in Settings on your PC.'}</p></div>${data.pc?btn('settings','Connect','ArrowRight','primary'):''}</div>`:'';
}
function screen(title,sub,action,content){
  $('title').textContent=title;
  $('page').innerHTML=`<section class="wrapbox screen"><div class="split section-head"><div><h1>${title}</h1><p class="sub">${sub}</p></div>${action}</div>${content}</section>`;
}
function tasks(){
  const j=data.items.filter(j=>filter==='All'||(filter==='Review'&&j.state==='review')||(filter==='Active'&&active(j.state))||(filter==='Finished'&&!active(j.state)));
  let tabs=`<div class="tabs">${['All','Active','Review','Finished'].map(t=>btn('filter',t,'',filter===t?'active':'',t)).join('')}</div>`;
  let results=j.map(x=>`<button class="listrow" data-do="chat" data-id="${x.topic}">${tile(modes[x.mode][1])}<div class="grow"><p class="cut">${esc(x.prompt)}</p><small>${modes[x.mode][0]} · ${when(x.due)}</small></div>${badge(x)}${I('ChevronRight')}</button>`).join('');
  screen('Tasks','Chats and scheduled work run one at a time on your PC.',btn('pc','New task','Plus','primary'),tabs+(results?'<div class="list">'+results+'</div>':empty('ListChecks','No tasks here', 'Choose New task to get started.')));
}
function fileRows(picking=false){
  return data.files.length?'<div class="list">'+data.files.map(f=>`<div class="listrow">${tile(/(csv|xlsx|tsv)$/i.test(f.name)?'FileSpreadsheet':'FileText','blue')}<div class="grow"><p class="cut" title="${esc(f.name)}">${esc(f.name)}</p><small>${(f.size/1024).toFixed(1)} KB · ${when(f.ts)}</small></div>${mini('use',files.includes(f.name)&&picking?'Check':'Plus','Attach to chat',f.name)}${!picking?mini('download','Download','Download',f.name):''}</div>`).join('')+'</div>':empty('FolderClosed','No files yet','Upload a trusted file or save a draft from a chat.')
}
function filePage(){
  screen('Files','Only attachments you choose are sent to the local model.',btn('upload','Upload','Upload','primary'),
    `<div class="stack">${fileRows()}${data.pc?`<div class="hint">Local folder · ${esc(data.folder)}<br>Remove files using Windows File Explorer.</div>`:''}</div>`)
}
function memory(){
  let rows=data.notes.map(n=>`<div class="listrow"><p>${esc(n.value)}</p>${data.pc?mini('forget','Trash2','Remove memory',n.id):''}</div>`).join('');
  screen('Memory','These notes go to the local model with every request.',data.pc?btn('remember','Add note','Plus','primary'):'',
    `<div class="stack">${rows?'<div class="list">'+rows+'</div>':empty('NotebookText','What should Relay remember?','Save preferences like “Use inches and millimeters for 3D printing.”')}<div class="hint">Only you can add notes on the PC. Keep passwords and sensitive details out of memory.</div></div>`)
}
function rich(s){
  return String(s||'').split('```').map((part,i)=>i%2?'<pre>'+esc(part)+'</pre>':esc(part).replace(/^#{1,4} (.+)$/gm,'<b class="head">$1</b>').replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/`([^`\n]+)`/g,'<code>$1</code>')).join('');
}
function review(j){
  const p=j.plan;if(!p)return '';
  return `<div class="approval card stack"><div class="row">${I('ShieldCheck')}<h3>${p.kind==='write_file'?'Create':p.kind==='open_app'?'Open':'Queue'} ${esc(p.name)}?</h3></div>
   <p class="sub">${p.kind==='write_file'?'This creates a new file in Relay Files. Existing copies keep their names.':p.kind==='comfy'?'Run your trusted workflow on the PC with this text in node '+esc(p.node)+'. Check GPU memory before approving.':'Review the action before it runs on your PC.'}</p>
   <pre>${esc(p.content)}</pre><div class="row">${btn('approve',p.kind==='write_file'?'Approve & save':p.kind==='comfy'?'Approve & queue':'Approve & open','Check','primary',j.id)}${btn('decline','Decline','','secondary',j.id)}</div></div>`
}
function renderChat(){
  const page=$('page'),bottom=page.scrollHeight-page.scrollTop-page.clientHeight<110;
  const last=topicData.at(-1);
  $('title').textContent=topicData[0]?.prompt||'Chat';
  page.innerHTML=`<section class="messages wrapbox">${topicData.map(j=>{
    let show=j.answer&&j.answer!==j.plan?.content;
    return `<div class="message"><div class="mine"><div class="context">${modes[j.mode][0]} · ${when(j.created)}</div><div class="bubble prose">${esc(j.prompt)}</div>${j.files.map(f=>btn('download',f,'Paperclip','chip cut',f)).join('')}</div>
     <div class="speaker"><img alt="" src="/logo.svg"><strong>Relay</strong>${j.state!=='done'?badge(j):''}</div>
     <div class="events">${j.events.map(e=>`<div>${I('CheckCheck')}${esc(e)}</div>`).join('')}</div>
     ${show?`<div class="prose">${rich(j.answer)}</div>`:''}
     ${j.state==='review'?review(j):''}
     ${['running','queued','applying'].includes(j.state)?`<div class="pending">${I('LoaderCircle','spin')}${j.state==='queued'?(j.due>Date.now()/1000?'Scheduled for '+when(j.due):'Waiting in the queue'):j.state==='applying'?'Applying your approved action':j.answer?'Writing…':'Working on your PC…'}</div>`:''}
     ${j.error?`<p class="err">${esc(j.error)}</p>`:''}
     <div class="actions">${j.output?btn('download',j.output,'Download','secondary cut',j.output):''}${j.answer&&j.state!=='running'&&j.state!=='review'?mini('copy','Copy','Copy answer',j.id):''}${j.state==='review'&&j.plan?mini('copy','Copy','Copy preview',j.id):''}${['running','queued'].includes(j.state)?btn('cancel','Stop','CircleStop','secondary mini',j.id):''}${['failed','cancelled'].includes(j.state)?btn('retry','Retry in new chat','RefreshCw','secondary mini',j.id):''}</div></div>`
  }).join('')}${last&&data.pc&&!active(last.state)?btn('delete','Delete chat','Trash2','mini small'):''}</section>`;
  $('compose').hidden=last&&active(last.state);
  if(forcedBottom||bottom){page.scrollTop=page.scrollHeight;forcedBottom=false}
}

async function navigate(v,topic='',preserve=false){
  closePop();$('shell').classList.remove('opened');
  $('dock').appendChild($('compose'));$('compose').hidden=true;
  if(!preserve)resetDraft();
  if(view==='chat'||view==='new')$('page').replaceChildren();
  view=v;current=topic;topicData=[];version='';forcedBottom=true;
  $('page').scrollTop=0;
  renderSidebar();
  if(v==='new')hero();
  if(v==='tasks')tasks();
  if(v==='files')filePage();
  if(v==='memory')memory();
  if(v==='chat'){
    $('title').textContent='Chat';renderComposer();
    await updateChat(true)
  }
}
async function updateChat(force=false){
  if(!data||view!=='chat')return;
  const req=current;
  const stamp=data.items.filter(x=>x.topic===current).map(x=>x.modified).join('|');
  if(!force&&version===stamp&&stamp)return;
  const result=await api('thread',{topic:req});
  if(view!=='chat'||current!==req)return;
  if(!result.messages.length){await navigate('new');return}
  topicData=result.messages;version=stamp;renderChat()
}
async function refresh(force=false){
  const info=await api('home');
  if(!ticket)return;
  let prev=data;
  data=info;lastGood=Date.now();if($('model').textContent==='Reconnecting…')renderSidebar();
  if(force||JSON.stringify(prev)!==JSON.stringify(data)){
    renderSidebar();
    if(view==='new')renderSetup();
    if(view==='tasks')tasks();
    if(view==='memory')memory();
    if(view==='files')filePage();
    if(view==='chat')await updateChat(force);
  }
}
async function probe(){
  if(!data?.pc||liveDialog==='settings')return;
  lastCheck=Date.now();
  try{let r=await api('models');online=!data?.model||r.models.includes(data?.model)}catch{online=false}
  renderSidebar();if(data)renderSetup();
}
async function pulse(){
  if(!ticket||!data||document.hidden||polling||busy)return;
  polling=true;
  try{
    await refresh();
    if(view==='chat'&&data?.items.some(j=>j.topic===current&&j.state==='running'))await updateChat();
    if(Date.now()-lastCheck>60000&&data?.pc&&!data.items.some(j=>j.state==='running'))probe();
  }catch(e){if(ticket&&Date.now()-lastGood>7000)$('model').textContent='Reconnecting…'}
  finally{polling=false}
}
function tick(){setTimeout(async()=>{await pulse();tick()},data?.items.some(j=>j.state==='running'||j.state==='queued'&&j.due<Date.now()/1000+2)?850:3900)}
function opts(ids,selected){
  return ids.map(k=>`<option value="${esc(k)}" ${k===selected?'selected':''}>${esc(k)}</option>`).join('')
}
async function loadModels(){
  if(!$('modelList'))return;
  const token=$('lmkey').value.trim();
  $('modelList').innerHTML='<p class="small">Checking LM Studio…</p>';
  try{
    let result=await api('models',token?{token}:{});
    if(!$('modelList'))return;
    $('lmkey').value='';
    let list=result.models,preferred=data.model||list.find(x=>/qwen4.*heretic/i.test(x))||list.find(x=>/qwen4/i.test(x));
    online=true;$('msg').textContent='';
    $('modelList').innerHTML=list.length?`<label>Chat and document model<select id="choice">${opts(list,preferred)}</select></label>
      <label>Agent model<select id="agentchoice"><option value="">Same as chat</option>${opts(list,data.agent_model)}</select></label>
      <p class="small">Use a model with tool support for Agent mode. Start with standard Qwen if Heretic misses tool calls.</p>
      ${btn('saveSettings','Save model selection','Check','primary')}`:'<p class="hint">The server is online. Load a model in LM Studio and press Refresh.</p>';
  }catch(e){
    online=false;if($('modelList'))$('modelList').innerHTML=`<p class="hint">${esc(e.message)}</p>`
  }
  if(data){renderSidebar();renderSetup()}
}
function settings(){
  if(!data.pc){
    popup('Paired device',`<p>This browser is paired to your PC. It can read chats and files, queue tasks, and review actions.</p><p class="hint">Current model · ${esc(data.model||'Choose a model on your PC')}</p>${btn('logout','Sign out of this device','LogOut','secondary')}`);
    return
  }
  popup('Local settings',`<div class="split"><span class="row">${I('Cpu')}<strong>LM Studio</strong></span>${btn('scan','Refresh','RefreshCw','secondary mini')}</div>
  <p class="sub">In LM Studio, load Qwen and open <b>Developer → Start server</b>. Keep network sharing off. Relay connects to <code>127.0.0.1:${data.port}</code>.</p>
  <div class="stack" id="modelList"></div>
  <details><summary>LM Studio API token</summary><p class="small">Only if you turned on authentication in LM Studio. The token stays in PC memory until you close Relay.</p><br><input id="lmkey" type="password" autocomplete="off" placeholder="Local API token"><br>${btn('scan','Use token & refresh','KeyRound')}</details>
  <details><summary>Storage and privacy</summary><div class="stack"><p>Chat history, approval requests and notes are in a local SQLite database. Uploaded files stay in Relay Files. Data is not separately encrypted on the PC.</p><p>Paired phones can see this shared workspace. Never send anyone your pairing code.</p><p class="hint">${esc(data.folder)}</p></div></details>
  <div class="split">${btn('phone','Pair phone','Smartphone')}${btn('logout','Sign out here','Lock','mini')}</div>`,'settings');loadModels()
}
function phones(){
  const phones=data.devices.map(x=>`<div class="split"><p class="small">Paired ${when(x.created)}<br>Expires ${when(x.expires)}</p>${btn('revoke','Disconnect','X','secondary mini danger',x.id)}</div>`).join('');
  popup('Pair your phone',`<ol class="sub">
    <li>Install <a href="https://tailscale.com/download" target="_blank" rel="noreferrer">Tailscale</a> on your PC and phone. Connect both using the same private account.</li>
    <li>Run <b>Phone.cmd</b> on this PC. Approve Serve and HTTPS if asked. Leave the window open. Keep Funnel off.</li>
    <li>Paste the HTTPS address it displays. Make a code and scan the QR using your phone’s camera.</li>
  </ol>
  <label>Private Tailscale address<input type="url" id="origin" placeholder="https://your-pc.your-network.ts.net" value="${esc(data.origin)}"></label>
  ${btn('pair','Create pairing code','Smartphone','primary')}
  <div id="qr"></div>
  <p class="hint">Only pair a phone you trust. It can see all chats, files and memory, and approve PC actions. Keep the PC awake. Tailscale HTTPS publishes your device’s DNS name in certificate logs.</p>
  <h3>Paired browsers</h3>${phones||'<p class="small">No other browsers connected.</p>'}${btn('refreshPhone','Refresh devices','RefreshCw','secondary')}`,'phones')
}
async function makeQR(){
  let r=await api('pair',{origin:$('origin').value});
  if(!$('qr'))return;
  $('qr').innerHTML=`<div class="stack"><img class="qr" alt="Scan to pair your phone" src="${r.qr}"><p class="pin">${r.code.slice(0,5)} ${r.code.slice(5)}</p><p class="small">Single use. Expires in five minutes at ${when(r.expires)}. Or open the address above on your phone and enter this code.</p>${btn('endPair','Invalidate code','X')}</div>`;
  $('qr').scrollIntoView({block:'nearest'});
}
const pickMode=(k,a='choose')=>`<button class="opt" data-do="${a}" data-id="${k}">${tile(modes[k][1])}<span class="grow">${modes[k][0]}<small>${modes[k][2]}</small></span>${I(mode===k?'Check':'ChevronRight')}</button>`;
function modesDialog(title,ids){
  popup(title,'<div>'+ids.map(k=>pickMode(k)).join('')+'</div>')
}
function pcTask(){
  popup('Run a PC task',`<div>${pickMode('agent','taskmode')}${pickMode('comfy','taskmode')}</div>
  <h3>Try a Windows action</h3><p class="sub">These work without a model. Relay will ask for approval first.</p>
  <div class="row wrap">${btn('launch','Calculator','Calculator','secondary','Calculator')}${btn('launch','Notepad','FileText','secondary','Notepad')}${btn('launch','Files folder','FolderOpen','secondary','Files folder')}</div>`)
}
function comfy(){
  let paths=data.workflows.map(f=>f.name);
  popup('ComfyUI',`<p class="sub">Relay prepares a prompt for a trusted workflow on your PC. You can review it before it goes to ComfyUI.</p>
    ${paths.length?`<label>Local workflow<select id="flow">${opts(paths,option)}</select></label>${btn('flow','Use this workflow','Check','primary')}`:'<p class="hint">No workflows found. Add a workflow on your PC first.</p>'}
    <details ${paths.length?'':'open'}><summary>Connect a workflow</summary><ol><li>In ComfyUI, set the positive CLIPTextEncode text to exactly <code>{{prompt}}</code>.</li>
    <li>Save your own trusted workflow in API format. Put the JSON file in <code>%LOCALAPPDATA%\\RelayPC\\Workflows</code>.</li>
    <li>Run ComfyUI locally on port 8188. Refresh here and choose your file.</li></ol></details>
    <p class="small">Use local nodes only. Some workflows can contact remote services and spend credits. Review the template before using it.</p>${btn('refreshComfy','Refresh list','RefreshCw')}`);
}
function schedule(){
  const t=new Date(due?due*1000:Date.now()+3600000);
  const local=new Date(t.getTime()-t.getTimezoneOffset()*60000).toISOString().slice(0,16);
  popup('Schedule this task',`<label>Start time on this device<input type="datetime-local" id="timed" value="${local}"></label><p class="sub">Set a time, then send the request. The PC must be awake with Relay and LM Studio running. Missed tasks start when Relay reopens.</p><p class="hint">One-time schedule. File saves and PC actions still wait for your approval.</p>${btn('setTime','Set time','CalendarClock','primary')}${due?btn('unschedule','Remove schedule','X'):''}`)
}
function attach(){
  popup('Attach files',`<p class="small">Use up to 4 trusted files, 8 MB each. The model receives text previews, up to 18,000 characters total. Word, Excel, PowerPoint, text PDF, CSV, TSV, TXT, MD, LOG or JSON. Copies remain in Relay Files.</p>
  ${btn('upload','Upload from this device','Upload','primary')}
  <div class="split"><strong>Relay Files</strong>${btn('close','Done','Check','secondary mini')}</div>${fileRows(true)}`,'attach')
}
async function submit(options={}){
  const p=options.prompt||$('prompt').value.trim();if(!p){$('prompt').focus();return}
  if(!data.model&&options.mode!=='launch'){if(data.pc)settings();else notify('Select a model on the PC first.');return}
  if(busy||isUploading)return;
  busy=true;renderComposer();
  try{
    const res=await api('submit',{prompt:p,mode,option,due,files,topic:current,...options});
    closePop();await refresh();await navigate('chat',res.topic);
  }finally{busy=false;$('send').disabled=false}
}
function useFile(name){
  if(files.includes(name))files=files.filter(x=>x!==name);
  else if(files.length<4)files.push(name);else throw Error('Attach up to four files.');
  renderComposer();
}
function focusPrompt(){if(matchMedia('(min-width:750px)').matches)$('prompt').focus()}
$('prompt').addEventListener('keydown',e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&matchMedia('(pointer:fine)').matches){
    e.preventDefault();submit().catch(e=>notify(e.message))
  }
});
$('pick').addEventListener('change',async()=>{
  const batch=Array.from($('pick').files);$('pick').value='';
  if(!batch.length)return;
  const justStore=view==='files';isUploading=true;$('send').disabled=true;
  try{
    if(!justStore&&batch.length+files.length>4)throw Error('Attach up to four files at once.');
    for(const f of batch){
      if(f.size>8388608)throw Error('Use files smaller than 8 MB.');
      let res=await api('upload?name='+encodeURIComponent(f.name),{},f);
      if(!justStore)useFile(res.name)
    }
    closePop();notify(justStore?'Saved to Relay Files.':'Attached to this message.');
  }catch(e){notify(e.message)}
  finally{isUploading=false;$('send').disabled=false;await refresh(true).catch(e=>notify(e.message))}
});
async function download(name){
  let blob=await api('download',{name});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
}

document.addEventListener('click',async ev=>{
  const el=ev.target.closest('button[data-do]');if(!el)return;
  const a=el.dataset.do,id=el.dataset.id;
  if(el.dataset.busy)return;
  el.dataset.busy='1';
  try{
    if(a==='sidebar')$('shell').classList.toggle(matchMedia('(max-width:900px)').matches?'opened':'compact');
    if(['tasks','new','memory','files'].includes(a)){filter='All';await navigate(a)}
    if(a==='chat')await navigate('chat',id);
    if(a==='settings')settings();
    if(a==='diagnose'){
      popup('PC status','<p class="small">Checking memory and storage…</p>','diagnose');
      const pc=await api('pc_status');
      if(liveDialog==='diagnose')popup('PC status',Object.entries(pc).map(([k,v])=>'<div class="card"><b>'+esc(k)+'</b><p class="prose">'+esc(v)+'</p></div>').join('')+btn('diagnose','Refresh','RefreshCw'),'diagnose');
    }
    if(a==='close')closePop();
    if(a==='phone')phones();
    if(a==='pair')await makeQR();
    if(a==='endPair'||a==='revoke'||a==='refreshPhone'){
      if(a!=='refreshPhone')await api(a==='endPair'?'end_pair':'revoke',{id});
      await refresh();phones()
    }
    if(a==='logout'){
      await api('logout');lock();location.reload()
    }
    if(a==='scan')await loadModels();
    if(a==='saveSettings'){
      await api('configure',{model:$('choice').value,agent_model:$('agentchoice').value});
      online=true;closePop();await refresh(true);notify('Local model connected.')
    }
    if(a==='remember'){
      popup('Remember a preference',`<label>Note<textarea id="note" maxlength="350" rows="4" placeholder="Use US dollars for prices."></textarea></label>${btn('addNote','Save note','Check','primary')}`);$('note').focus()
    }
    if(a==='addNote'){await api('memory',{value:$('note').value});closePop();await refresh()}
    if(a==='forget')popup('Remove this note?',`<p>${esc(data.notes.find(x=>x.id===id)?.value)}</p>${btn('confirmForget','Remove note','Trash2','secondary danger',id)}`);
    if(a==='confirmForget'){await api('remove_note',{id});closePop();await refresh()}
    if(a==='filter'){filter=id;tasks()}
    if(a==='delete')popup('Delete this chat?',`<p>This removes the conversation and its task history. Files and saved notes stay on the PC.</p>${btn('confirmDelete','Delete chat','Trash2','secondary danger',current)}`);
    if(a==='confirmDelete'){await api('remove_topic',{topic:id});closePop();await navigate('new');await refresh()}
    if(a==='send')await submit();
    if(a==='pc')pcTask();
    if(a==='launch')await submit({prompt:'Open '+id+' on my PC.',mode:'launch',option:id,topic:'',files:[],due:0});
    if(a==='copy'){
      let j=topicData.find(j=>j.id===id);
      await navigator.clipboard.writeText(j.plan?.content||j.answer);notify('Copied.')
    }
    if(a==='download')await download(id);
    if(a==='create')modesDialog('Create a file',['docx','xlsx','pptx']);
    if(a==='modes')modesDialog('Choose a mode',['chat','agent','docx','xlsx','pptx','comfy']);
    if(a==='comfy')comfy();
    if(a==='refreshComfy'){await refresh();comfy()}
    if(a==='flow'){
      option=$('flow').value;mode='comfy';closePop();renderComposer();focusPrompt()
    }
    if(a==='choose'||a==='taskmode'){
      if(a==='taskmode'&&view!=='new')await navigate('new');
      if(id==='comfy'){comfy()}else{mode=id;option='';closePop();renderComposer();focusPrompt()}
    }
    if(a==='attach'||a==='analyze')attach();
    if(a==='detach'){files.splice(Number(id),1);renderComposer()}
    if(a==='use'){
      if(view==='files'){await navigate('new');useFile(id);focusPrompt()}
      else{useFile(id);attach()}
    }
    if(a==='upload')$('pick').click();
    if(a==='schedule')schedule();
    if(a==='unschedule'){due=0;closePop();renderComposer()}
    if(a==='setTime'){
      let val=Date.parse($('timed').value);
      if(!val||val<Date.now())throw Error('Select a time in the future.');
      due=Math.floor(val/1000);closePop();renderComposer()
    }
    if(['approve','decline','cancel','retry'].includes(a)){
      el.disabled=true;
      let result=await api('action',{action:a,id});
      await refresh(true);
      if(result.topic)await navigate('chat',result.topic);
    }
  }catch(err){notify(err.message)}
  finally{delete el.dataset.busy;if(el.isConnected&&a!=='send')el.disabled=false}
});
const code=new URLSearchParams(location.hash.slice(1)).get('join');
if(location.hash)history.replaceState(null,'',location.pathname);
unlock(code);
tick();
document.addEventListener('visibilitychange',()=>{if(!document.hidden)pulse()});
