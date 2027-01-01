"use strict";
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const I=(k,c='')=>`<svg class="${c}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyphs[k]||''}</svg>`;
const tile=(name,c="")=>`<span class="tile ${c}">${I(name)}</span>`;
const btn=(name,msg,icon='',cls='secondary',id='')=>`<button type="button" class="${cls}" data-do="${name}" data-id="${esc(id)}">${icon?I(icon):''}${esc(msg)}</button>`;
const mini=(action,icon,label,id='',extra='',pressed)=>`<button type="button" class="icon${extra ? ` ${extra}` : ''}" data-do="${action}" data-id="${esc(id)}" title="${esc(label)}" aria-label="${esc(label)}"${pressed===undefined?'':` aria-pressed="${pressed}"`}>${I(icon)}</button>`;
const when=t=>new Date(t*1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
const empty=(icon,title,msg,action='')=>`<div class="empty">${tile(icon)}<h3>${title}</h3><p>${msg}</p>${action}</div>`;
const modes={pdf:['PDF','FileText','Verified PDF copy.'],chat:['Chat','MessageSquare','Ask questions or work with attachments.'],agent:['Agent','Bot','Use calculation and file tools. Review PC actions.'],docx:['Word','FileText','Draft a Word document.'],xlsx:['Excel','FileSpreadsheet','Prepare a spreadsheet from rows of data.'],pptx:['Slides','Presentation','Make a PowerPoint outline with simple slides.'],comfy:['ComfyUI','Image','Prepare a prompt for a trusted workflow.'],launch:['Open app','Monitor','Propose a Windows app launch.']};
modes.desktop=['Desktop','Monitor','Work across apps with full access or choose one window.'];
modes.live=['Live Desktop','ScanLine','Get guidance or let Relay act across apps or in one window for one task.'];
modes.code=['Code with Relay','Code2','Write and test Python in a local Git repository.'];
modes.music=['Create music','Play','Make a track on this PC with ACE Music. Add lyrics for vocals.'];
const statusLabel={done:'Complete',queued:'Queued',running:'Working',review:'Review',applying:'Applying',failed:'Failed',cancelled:'Stopped'};
const active=s=>['queued','running','review','applying'].includes(s);
const badge=j=>`<span class="state ${j.state}">${j.state==='queued' && j.due>Date.now()/1000+2?'Scheduled':statusLabel[j.state]}</span>`;
const authKey="relay.device";
const localRelay=location.hostname==='127.0.0.1';
const joinParams=new URLSearchParams(location.hash.slice(1));
const tailnetHost=/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2}ts\.net$/;
let phoneHost=localRelay?joinParams.get('phone'):null;
let trayDraftKey=localRelay?joinParams.get('trayDraft'):null;
const namedProject=()=>data?.pc===true&&!!data.workspace&&data.workspace.project!=='owner';
const liveAvailable=()=>data?.pc===true&&data.liveDesktop===true&&!!data.desktopEpoch&&!data.offline
  &&!namedProject()&&location.hostname==='127.0.0.1';
const desktopMode=()=>mode==='desktop'||mode==='live';
const modeChoices=()=>namedProject()?['chat']:['chat','agent',...(liveAvailable()?['live']:[]),
  ...(data?.pc&&!data.offline?['desktop']:[]),'docx','xlsx','pptx',...(data?.pc&&!data.offline?['comfy']:[]),
  ...(personalPC()?['music']:[])];
let copySubmission=null,capability='';
const capabilities={
  create:{mode:'docx',label:'Create a document',icon:'FileText',
    hint:'Describe your Word document. Use the mode menu to choose Excel or Slides.'},
  analyze:{mode:'chat',label:'Analyze a file',icon:'FileChartColumn',
    hint:'Attach a file and describe what Relay should analyze.'},
  pc:{mode:'agent',label:'Run a PC task',icon:'Monitor',
    hint:'Describe the task. Relay asks you to review PC actions before they run.'},
  comfy:{mode:'comfy',label:'Create an image or video',icon:'Layers3',
    hint:'Describe what to render and choose a format in the composer.'},
  music:{mode:'music',label:'Create music',icon:'Play',
    hint:'Describe your track and choose a duration. Relay uses ACE Music on this PC.'},
  code:{mode:'chat',label:'Code & self-improve',icon:'Code2',
    hint:'Describe the change. Send opens Code with Relay so you can choose a repository and Python file.'}
};
function capabilityChoices(){
  if(namedProject())return ['analyze'];
  return ['create','analyze','pc',...(modeChoices().includes('comfy')?['comfy']:[]),
    ...(personalPC()?['music']:[]),...(connections?.coding?.()?['code']:[])];
}
function capabilityButtons(){
  return capabilityChoices().map(id=>{
    const {label,icon}=capabilities[id],selected=capability===id;
    return `<button type="button" class="chip capability-pill" data-do="capability" data-id="${id}"
      aria-pressed="${selected}" ${busy||branchDraft?'disabled':''}>${I(icon)}<span>${esc(label)}</span></button>`;
  }).join('');
}
function selectCapability(id){
  if(busy||branchDraft||!capabilityChoices().includes(id))return;
  if(capability===id)return chooseMode('chat');
  chooseMode(capabilities[id].mode,undefined,id);
}
async function submitCodingCapability(prompt){
  if(!connections?.coding?.())throw Error('Code with Relay is unavailable in this workspace.');
  const session=ticket,page=pageGeneration;
  const dialog=$('dialog'),panel=$('dialogbody');
  const opening=connections.open(true);
  if(dialog.open&&liveDialog==='connections'&&typeof MutationObserver==='function'){
    const copyGoal=()=>{
      if(session!==ticket||page!==pageGeneration||liveDialog!=='connections')return observer.disconnect();
      const goal=$('repoGoal');
      if(goal){
        if(!goal.value)goal.value=prompt;
        observer.disconnect();
      }
    };
    const observer=new MutationObserver(copyGoal);
    observer.observe(panel,{childList:true,subtree:true});
    dialog.addEventListener('close',()=>observer.disconnect(),{once:true});
    copyGoal();
  }
  await opening;
}
const printLogPrompt=()=> 'Read the attached print log, add the difference for each part, save a new workbook'+(data.offline?'.':', and open it.');
function offerWorkbook(){
  return data?.pc&&!namedProject()&&data.workbookCopies&&['chat','agent','xlsx'].includes(mode)
    &&files.length===1&&/\.(xlsx|csv)$/i.test(files[0])&&!due&&!chatLinks.ids().length&&!pcFiles.request().targets.length;
}
function offerCalculation(){
  return ['chat','agent'].includes(mode)&&files.length===1&&/\.(xlsx|csv)$/i.test(files[0])
    &&!due&&!chatLinks.ids().length&&!pcFiles.request().targets.length;
}
const comparePrompt='Which part accounts for the largest share of the extra grams? Show the source cells and calculation. Compare its share with its own percentage over plan.';
function offerDocument(){
  return data?.pc&&!namedProject()&&data.documentCopies&&['docx','pptx'].includes(mode)
    &&!due&&!chatLinks.ids().length&&!pcFiles.request().targets.length;
}
let desktopWindow=null,desktopReview=null,desktopAccess=null;
const desktopLifetime=10*60*1000;
const desktopWarning='Window access lets Relay click and type in this window without asking. Mistakes can change files or submit forms.';
const entireWarning='With full access, Relay can read open windows, launch and switch apps, click and type without asking. Mistakes can change files or submit forms.';
const entireLabel='Allow entire desktop for this chat';
const entireDesktop=choice=>choice?.scope==='entire';
const desktopStopKey='Esc or Ctrl+Shift+F8';
const modeKey='relay.mode', workflowKey='relay.workflow', plainChatChoice='plain-chat';
let plainChat=false;
function preference(key,value){
  try{
    if(value===undefined)return localStorage.getItem(key);
    if(value===null)localStorage.removeItem(key);else localStorage.setItem(key,value);
  }catch{return null}
}
let ticket=preference(authKey)||'', data=null, current='', view='new', mode='chat', option='', files=[], due=0, busy=false, topicData=[], version='', filter='All', toastTimer, polling=false, liveDialog='', lastGood=0, lastCheck=0, online=null, forcedBottom=true, isUploading=false;
document.querySelectorAll('[data-icon]').forEach(el=>el.insertAdjacentHTML('afterbegin',I(el.dataset.icon)));
if(!localRelay)$('gateHelp').textContent='Open Pair phone in Relay on your PC, then scan its QR or enter the temporary code here.';
const voice=setupDictation();
const gameTalk=typeof setupGameTalk==='function'?setupGameTalk():null;
const drafts=typeof setupDrafts==='function'?setupDrafts({onError:notify}):null;
const appearance=typeof setupAppearance==='function'?setupAppearance({defaultTheme:'midnight'}):null;
const gpuPanel=typeof setupGPU==='function'?setupGPU():null;
const projectSpaces=typeof setupProjectSpaces==='function'?setupProjectSpaces():null;
const previousSources=typeof setupPreviousSources==='function'?setupPreviousSources():null;
// Only authenticated read views use these tab-local caches.
const viewPayloads=new Map(), homeViews=new Map();
const library=typeof setupLibrary==='function'?setupLibrary(viewPayloads):null;
const creativeStudio=typeof setupCreativeStudio==='function'?setupCreativeStudio():null;
const skills=typeof setupSkills==='function'?setupSkills():null;
const learning=typeof setupLearning==='function'?setupLearning(watchImprovementCount):null;
const codeCheck=typeof setupCodeCheck==='function'?setupCodeCheck():null;
const analysis=typeof setupAnalysis==='function'?setupAnalysis({onCheck:codeCheck?.open}):null;
const assistantProfiles=typeof setupAssistantProfiles==='function'?setupAssistantProfiles():null;
const recurrences=typeof setupRecurrences==='function'?setupRecurrences(viewPayloads):null;
const readAloud=typeof setupReadAloud==='function'?setupReadAloud():null;
const voicePreview=typeof setupVoicePreview==='function'?setupVoicePreview():null;
const replyVolumeKey='relay.talkVolume';
const storedVolume=preference(replyVolumeKey);
let replyVolume=/^(?:\d{1,2}|100)$/.test(storedVolume)?Number(storedVolume):100;
applyReplyVolume();
const imageMask=typeof setupImageMask==='function'?setupImageMask():null;
const videoFrame=typeof setupVideoFrame==='function'?setupVideoFrame({attach:file=>uploadFiles([file])}):null;
const localForm=typeof setupLocalForm==='function'?setupLocalForm():null;
const temporaryChat=typeof setupTemporaryChat==='function'?setupTemporaryChat():null;
const replyStyle=typeof setupReplyStyle==='function'?setupReplyStyle({
  onChange(value){if(data?.pc){data.replyStyle=value;renderComposer()}}
}):null;
let ignoreStyle=false;
const githubIssues=typeof setupGitHubIssues==='function'?setupGitHubIssues():null;
const connections=typeof setupConnections==='function'?setupConnections(
  ()=>!branchDraft&&!desktopMode()&&!isUploading&&!voice.active&&!busy&&!changingProject):null;
const cropper=typeof setupCrop==='function'?setupCrop({
  popup,closePop,download:(name,signal)=>api('download',{name},null,signal),deriveOnServer:true
}):null;
const chatLinks=setupLinks(saveDraft), pcFiles=setupAccess();
let editingDraft=false,pageGeneration=0;
const repositoryReviewActions=new Map(),taskActions=new Map();
let branchDraft=null;
const conversations=typeof setupConversations==='function'?setupConversations({startDraft}):null;
const workPanel=typeof setupWorkPanel==='function'?setupWorkPanel({exportCopy,canvas:{
  async read(name){
    const file=await api('download',{name});
    return decodeCanvasFile(file);
  },
  async rewrite(payload){return (await api('canvas_rewrite',payload)).answer},
  async save(name,text){
    const result=await api('upload?name='+encodeURIComponent(name),{},new Blob([text],{type:'application/octet-stream'}));
    void refresh(true).catch(()=>{});
    return result.name;
  }
}}):null;
workPanel?.mount();
async function startDraft({source,branch,prompt}){
  const session=ticket;
  await navigate('new');
  if(session!==ticket||!data||view!=='new'||editingDraft)return;
  branchDraft={...branch,topic:source.topic};
  mode='chat';option='';
  $('prompt').value=prompt;
  saveDraft();renderComposer();renderSetup();focusPrompt();
}
async function exportCopy(payload){
  if(namedProject())throw Error('Choose Personal to save a new Office copy.');
  const session=ticket,scope=data.draftScope,topic=current;
  const same=()=>data&&ticket===session&&scope===data.draftScope;
  const result=await api('edited_export',payload);
  const deadline=Date.now()+60000;
  while(same()&&result.topic===topic&&Date.now()<deadline){
    const thread=await api('thread',{topic});
    const job=thread.messages.find(j=>j.id===result.id);
    if(!same()||!job)break;
    if(!active(job.state)){
      await refresh(true).catch(()=>{});
      if(job.state==='done'&&job.documentCopy&&job.output)return {output:job.output};
      throw Error(job.error||'Copy stopped. Check Tasks before resuming.');
    }
    await new Promise(done=>setTimeout(done,500));
  }
  throw Error('Save unconfirmed. Check Tasks before resuming.');
}
function saveDraft(pendingRevision){
  if(!drafts||!data?.draftScope||!['chat','new','today'].includes(view))return null;
  editingDraft=true;
  return drafts.save(data,{topic:current,prompt:$('prompt'),files:previousSources?.draftFiles(files)||files,
    links:chatLinks.ids(),mode,branch:branchDraft},pendingRevision);
}
$('prompt').addEventListener('input',()=>{
  sizeMobilePrompt();
  saveDraft();
  if((desktopMode()&&canStartTalk()&&instantTalk!==showInstantTalk())||
    (mode==='live'&&desktopWindow?.liveKind==='act'&&desktopWindow.gameOffer!==gameOffer()))renderComposer();
});
for(const event of ['select','keyup','pointerup'])$('prompt').addEventListener(event,()=>{
  if(editingDraft&&!busy)saveDraft();
});
function showDrafts(){
  if(!drafts||!data?.draftScope)return;
  const rows=drafts.list(data);
  popup('Drafts',`<p class="sub">This PC browser keeps up to eight unsent drafts for 14 days. Restoring one never sends a message. Check the sources and mode before sending.</p>`+
    (rows.length?rows.map(r=>`<div class="card stack"><div class="split"><b class="cut">${esc(r.title)}</b><small>${when(r.updated/1000)}</small></div>
      <p class="prose">${esc(r.preview)}</p><div class="split">${r.blocked?esc(r.blocked):btn('resumeDraft','Resume','FileText','secondary',r.id)}
      ${btn('discardDraft','Discard','Trash2','mini danger',r.id)}</div></div>`).join(''):'<p>No saved drafts yet.</p>'),'drafts');
}
async function resumeDraft(id){
  if(!drafts||liveDialog!=='drafts'||busy||isUploading||voice.active)return;
  const session=ticket,scope=data?.draftScope;
  await refresh(false,true);
  if(session!==ticket||scope!==data?.draftScope||liveDialog!=='drafts')return;
  const row=drafts.list(data).find(r=>r.id===id);
  if(!row||row.blocked){showDrafts();return notify(row?.blocked||'This draft is no longer available.')}
  await navigate(row.topic?'chat':'new',row.topic);
  if(session!==ticket||scope!==data?.draftScope||current!==row.topic||editingDraft||!['chat','new'].includes(view))return;
  const draft=drafts.restore(data,id);
  if(!draft||draft.topic!==row.topic)return notify('This draft is no longer available.');
  editingDraft=true;
  mode=modeChoices().includes(draft.mode)?draft.mode:'chat';option='';files=draft.files;
  branchDraft=draft.branch||null;
  chatLinks.restore(draft.links);
  const input=$('prompt');
  input.value=draft.text;
  renderComposer();renderSidebar();
  if(view==='new')renderSetup();
  input.focus();input.setSelectionRange?.(draft.start,draft.end,draft.direction);
  if(draft.skippedFiles||draft.skippedLinks)notify('Some attachments or chats changed or are missing. Check the sources before sending.');
}
let homeRequest=0, threadRequest=0, modelRequest=0, lastHome=0, retryModels=false;
let changingProject=false,removal=null;
const pendingApi=new Set(),downloadURLs=new Map();
function notify(m){
  if(changingProject)return;
  if($('dialog').open&&$('msg')){$('msg').textContent=m;return}
  $('snack').textContent=m;$('snack').hidden=false;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('snack').hidden=true,4400);
}
let renderURL='',renderName='';
function releasePlayback(){
  if(renderURL){
    $('renderAudio')?.pause?.();
    URL.revokeObjectURL(renderURL);
    renderURL=renderName='';
  }
}
function closeProjectHandoff(){
  if(typeof ProjectHandoffEntry!=="undefined")ProjectHandoffEntry.close();
}
function canOpenProjectHandoff(){
  return typeof ProjectHandoffEntry!=="undefined" && ProjectHandoffEntry.available();
}
function popup(title,body,id='popup'){
  if(typeof CodeRepairJournalEntry!=='undefined')CodeRepairJournalEntry.close();
  if(liveDialog==='projectHandoff')closeProjectHandoff();
  if(liveDialog==='creativeStudio')creativeStudio?.close();
  if(liveDialog==='mediaGallery')closeGallery();
  releasePlayback();
  voicePreview?.stop();
  readAloud?.stop();
  if(liveDialog==='imageMask')imageMask?.cleanup();
  if(liveDialog==='github')githubIssues?.cleanup();
  if(liveDialog==='videoFrame')videoFrame?.cleanup();
  if(liveDialog==='codeCheck')codeCheck?.cleanup();
  temporaryChat?.cleanup();
  removal=null;
  if(liveDialog==='crop')cropper?.dispose();
  if(liveDialog==='steer')voice.cancelSteer?.();
  liveDialog=id;
  $('dialogbody').innerHTML=`<div class="split dhead"><h2 id="dialogTitle" tabindex="-1">${esc(title)}</h2>${mini('close','X','Close')}</div><div class="stack">${body}<div class="err" id="msg" role="alert"></div></div>`;
  if(!$('dialog').open)$('dialog').showModal();else $('dialogTitle').focus();
  $('dialog').scrollTop=0;
}
function closePop(){
  if(typeof CodeRepairJournalEntry!=='undefined')CodeRepairJournalEntry.close();
  if(liveDialog==='projectHandoff')closeProjectHandoff();
  if(liveDialog==='creativeStudio')creativeStudio?.close();
  if(liveDialog==='mediaGallery')closeGallery();
  releasePlayback();
  voicePreview?.stop();
  readAloud?.stop();
  if(liveDialog==='imageMask')imageMask?.cleanup();
  if(liveDialog==='github')githubIssues?.cleanup();
  if(liveDialog==='videoFrame')videoFrame?.cleanup();
  if(liveDialog==='codeCheck')codeCheck?.cleanup();
  temporaryChat?.cleanup();
  removal=null;
  gpuPanel?.dispose();
  if(liveDialog==='crop')cropper?.dispose();
  if(liveDialog==='steer')voice.cancelSteer?.();
  if($('dialog').open)$('dialog').close();
  liveDialog='';
}
$('dialog').addEventListener('close',()=>{
  if($('dialog').open)return; // Another dialog may have opened before this event arrived.
  if(typeof CodeRepairJournalEntry!=='undefined')CodeRepairJournalEntry.close();
  if(liveDialog==='projectHandoff')closeProjectHandoff();
  if(liveDialog==='creativeStudio')creativeStudio?.close();
  if(liveDialog==='mediaGallery')closeGallery();
  releasePlayback();
  voicePreview?.stop();
  readAloud?.stop();
  if(liveDialog==='imageMask')imageMask?.cleanup();
  if(liveDialog==='github')githubIssues?.cleanup();
  if(liveDialog==='videoFrame')videoFrame?.cleanup();
  if(liveDialog==='codeCheck')codeCheck?.cleanup();
  if(liveDialog==='steer')voice.cancelSteer?.();
  $('dialogbody').replaceChildren();liveDialog=''
});
$('dialog').addEventListener('click',e=>{if(e.target===$('dialog')&&e.target.getBoundingClientRect().top>e.clientY)closePop()});
function clearWorkspace(){
  if(liveDialog==='projectHandoff')closeProjectHandoff();
  relayLifecycle?.suspend();
  stopScreenCapture();
  releaseTalk();
  voiceVersion++;
  voiceSaving=null;
  gameTalk?.stop();
  codeCheck?.cleanup();
  recurrences?.cleanup();
  today?.stop();
  assistantProfiles?.cleanup();
  analysis?.cleanup();
  learning?.cleanup();
  library?.cleanup();
  temporaryChat?.cleanup();
  readAloud?.stop();
  workPanel?.cleanup();
  homeRequest++;threadRequest++;modelRequest++;pageGeneration++;
  for(const req of pendingApi)req.abort();
  pendingApi.clear();
  viewPayloads.clear();homeViews.clear();galleryCache=null;
  removePendingTurn();
  for(const url of downloadURLs.keys())URL.revokeObjectURL(url);
  downloadURLs.clear();
  artifactPreviews.clear();
  $('toolDrawer').open=false;
  if($('quickDeck')){
    $('quickDeck').open=false;
    $('quickDeck').hidden=true;
    $('quickDeckForm').reset?.();
    $('quickDeckForm').hidden=true;
    $('quickDeckFollow').hidden=true;
    $('quickDeckReviews').replaceChildren();
    $('quickDeckAudioChoices').replaceChildren();
    quickDeckResult('');
  }
  closePop();
  $('dock').appendChild($('compose'));$('compose').hidden=true;
  $('page').replaceChildren();topicData=[];
  repositoryReviewActions.clear();taskActions.clear();
  syncRepositoryJobStatus();
  syncMobileRunActions();
  clearLiveAnswer();
  for(const id of ['nav','recent','foot','chips','dialogbody','title','model','snack'])$(id).replaceChildren();
  $('snack').hidden=true;
  desktopWindow=desktopReview=desktopAccess=null;
  stopUpload();clearWorkspaceTransferStatus();previews.clear();observer?.disconnect();
  voice.cancel();voice.choices?.close();voice.clearReview?.('voice');
  drafts?.leave();editingDraft=false;resetDraft();
  appearance?.sync(null);
  ticket='';$('shell').hidden=true;
  data=null;syncRestartButton();pcFiles.reset();chatLinks.reset();$('code').value='';
  clearTelemetry();
}
function lock(dropToken=true){
  const previous=data;
  clearWorkspace();
  drafts?.clearSession(previous);
  if(dropToken)preference(authKey,null);
  $('gate').hidden=false;
}
globalThis.addEventListener?.('storage',event=>{
  if(ticket&&event.key===authKey&&event.oldValue===ticket&&event.newValue!==ticket)lock(false);
});
function reloadProject(){
  if(changingProject)return;
  changingProject=true;
  clearWorkspace();
  // Keep the signed-in session and project-scoped drafts. The new home
  // request will obtain the selected project before any message can be sent.
  location.reload();
}
async function api(route,body={},file=null,signal){
  const ending=route==='talk_end';
  if((changingProject&&!ending)||signal?.aborted)throw Error('Request stopped.');
  const w=data?.pc&&data.workspace,session=ticket,req=new AbortController(),stop=()=>req.abort();
  const isConnectionCheck=route==='status'||!localRelay&&['login','home','progress'].includes(route);
  const timeout=isConnectionCheck?setTimeout(stop,10000):null;
  const headers={'X-Relay':'1',Authorization:'Bearer '+session,'Content-Type':file?'application/octet-stream':'application/json'};
  if(w){
    headers['X-Relay-Project']=w.project;
    headers['X-Relay-Version']=String(w.version);
  }
  if(!ending)pendingApi.add(req);
  signal?.addEventListener('abort',stop,{once:true});
  try{
    const r=await fetch('/api/'+route,{method:'POST',credentials:'omit',cache:'no-store',keepalive:ending,signal:req.signal,headers,body:file||JSON.stringify(body)});
    const v=(route==='download'||route==='speak')&&r.ok?await r.blob():await r.json();
    if(req.signal.aborted||ticket!==session)throw Error('Request stopped.');
    if(r.status===401&&route!=='login'){
      const message=localRelay?
        'Your Relay session ended. Enter the connection code from this PC to reconnect.':
        'Your Relay session ended. Open Pair phone on your PC for a new code.';
      const focused=document.activeElement,dialog=$('dialog');
      const focusWasInWorkspace=$('shell').contains(focused)||(dialog.open&&dialog.contains(focused));
      lock();
      $('gateError').textContent=message;
      if(focusWasInWorkspace)$('gateTitle').focus({preventScroll:true});
      throw Error(message);
    }
    if(!r.ok){
      const error=Error(v.error||'Could not complete request.');
      if(route.startsWith('project-handoff/'))error.code=v.code;
      if(route==='system/restart'&&r.status===409)error.activeJobs=v.activeJobs;
      throw error;
    }
    if(w&&route==='spaces'&&['create','select'].includes(body.op)&&(v.project!==w.project||v.version!==w.version))
      reloadProject();
    return v;
  }catch(error){
    if(isConnectionCheck&&ticket===session&&!signal?.aborted&&
       (error.name==='AbortError'||error.name==='TypeError'||error.name==='SyntaxError')){
      throw Error('Could not reach Relay. Check Tailscale and keep Relay and Phone.cmd open on the PC.');
    }
    throw error;
  }finally{
    clearTimeout(timeout);
    signal?.removeEventListener('abort',stop);
    pendingApi.delete(req);
  }
}
async function unlock(code,fromLauncher=false){
  if($('connect').disabled)return;
  $('connect').disabled=true;
  $('gateError').textContent='';
  try{
    // Keep the browser's existing workspace when it opens another QR or launch link.
    // A 401 clears an expired session before the supplied code is redeemed.
    let home;
    if(fromLauncher&&code&&ticket){
      try{home=await api('home')}catch(error){if(ticket)throw error}
    }
    if(code&&!home){ticket=(await api('login',{code})).token;preference(authKey,ticket)}
    if(!ticket)return;
    data=home||await api('home');lastHome=lastGood=Date.now();
    $('shell').classList.toggle('paired',!data.pc);
    syncQuickDeck(data);
    syncRestartButton();
    relayConnection(true);
    appearance?.sync(data);
    const saved=preference(modeKey);
    mode=saved!=='live'&&modeChoices().includes(saved)?saved:'chat';
    option=mode==='comfy'?initialWorkflow(preference(workflowKey)):'';
    $('gate').hidden=true;$('shell').hidden=false;
    renderSidebar();
    await navigate(!today||trayDraftKey||phoneHost||data.featureSetup?'new':'today');if(data.pc){probe()}
    if(trayDraftKey&&data.pc&&!data.offline&&!namedProject()){
      const key=trayDraftKey;
      trayDraftKey=null;
      try{
        const result=await api('tray_draft',{key});
        if(result.draft){
          const previous=$('prompt').value;
          if(!previous.trim())await chooseMode('chat');
          const combined=previous.trimEnd()+(previous.trim()?'\n\n':'')+result.draft;
          if(combined.length>12000)throw Error('The existing draft and command bar text exceed the message limit.');
          $('prompt').value=combined;
          if(result.attachment&&!files.includes(result.attachment)){
            await refresh();
            useFile(result.attachment);
          }
          saveDraft();renderComposer();focusPrompt();
          notify(previous.trim()?'Command bar text added to your draft.':'Review your command bar draft before sending.');
        }
      }catch(error){notify(error.message)}
    }
    relayLifecycle?.resume();
    refreshTelemetry();
    if(data?.pc&&!data.offline&&!namedProject()&&tailnetHost.test(phoneHost||'')){
      phones('https://'+phoneHost);phoneHost=null;
    }
  }catch(e){
    const alert=$('gateError');
    if(alert.textContent!==e.message)alert.textContent=e.message;
  }finally{$('connect').disabled=false}
}
$('unlock').onsubmit=e=>{
  e.preventDefault();
  const input=$('code').value.trim();
  unlock(localRelay?input:input.replace(/[\s-]+/g,''));
};
function syncRestartButton(){
  $('restartRelay').hidden=!(localRelay&&data?.pc===true);
}
async function waitForRelayRestart(instance){
  const deadline=Date.now()+60000;
  while(Date.now()<deadline){
    await new Promise(resolve=>setTimeout(resolve,500));
    try{
      const response=await fetch('/api/health',{cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(2000)});
      if(response.ok){
        const health=await response.json();
        if(typeof health.instance==='string'&&health.instance&&health.instance!==instance)return;
      }
    }catch{/* The old server can disconnect requests as it shuts down. */}
  }
  throw Error('Relay did not reconnect. Check the Relay window, then reload this page.');
}
async function restartRelay(){
  const button=$('restartRelay'), status=$('restartStatus'), shell=$('shell');
  if(button.hidden||button.disabled)return;
  button.disabled=true;
  let reconnected=false;
  try{
    let accepted;
    try{
      accepted=await api('system/restart');
    }catch(error){
      if(!Array.isArray(error.activeJobs)||!error.activeJobs.length)throw error;
      const jobs=error.activeJobs.map(job=>job.mode+' ('+job.state+')').join(', ');
      if(!window.confirm('Restart Relay and interrupt active work? '+jobs))return;
      accepted=await api('system/restart',{force:true});
    }
    status.hidden=false;
    shell.inert=true;
    await waitForRelayRestart(accepted.instance);
    reconnected=true;
  }catch(error){
    notify(error.message);
    return;
  }finally{
    if(!reconnected){
      status.hidden=true;
      shell.inert=false;
      button.disabled=false;
      if(!button.hidden)button.focus();
    }
  }
  window.location.reload();
}
$('restartRelay').onclick=restartRelay;
function relayConnection(connected){
  const status=$('relayConnection');
  const state=connected?'connected':'reconnecting';
  if(status.dataset.state===state)return;
  status.dataset.state=state;
  status.textContent=connected?'Connected to Relay':'Reconnecting to Relay…';
  if(!connected)clearTelemetry();
}
const ORA_MODEL='qwen4-35b-a3b-ora';
const activeModel=()=>data.offline?data.model:(data.primaryModel||telemetryModels?.primaryModel||ORA_MODEL);
function shortModel(){
  if(desktopMode())return data.vision_model||'Automatic vision';
  const current=activeModel();
  return current===ORA_MODEL?'Qwen4 35B Ora':current||'Choose model';
}
const telemetryPill=document.querySelector?.('#telemetry');
let telemetryRequest=null,telemetryCheckedAt=null,telemetryModels=null;
let telemetryMemory=null,telemetryImprovement='';
function telemetryVram(raw){
  if(typeof raw!=='string'||raw.length>900)return null;
  const [header,...rows]=raw.trim().split(/\r?\n/);
  if(header!=='Name, free VRAM, total VRAM, GPU load')return null;
  let used=0,total=0;
  for(const row of rows){
    const fields=/^[^,]+,\s*(\d{1,8}) MiB,\s*(\d{1,8}) MiB,\s*(\d{1,3})\s*%$/.exec(row);
    if(!fields)return null;
    const [,free,capacity,load]=fields.map(Number);
    if(!capacity||free>capacity||load>100)return null;
    used+=capacity-free;total+=capacity;
  }
  if(!total)return null;
  const gb=mib=>(mib/1024).toFixed(1).replace(/\.0$/,'');
  const ratio=used/total;
  const level=ratio<.75?'healthy':ratio<=.90?'elevated':'high';
  return {label:'VRAM '+gb(used)+' / '+gb(total)+' GB',level};
}
function telemetryModel(){
  if(telemetryModels===false)return ['LM Studio offline','LM Studio offline'];
  const list=telemetryModels?.loaded_models;
  if(!Array.isArray(list))return ['LM Studio —','LM Studio status unavailable'];
  const models=list.filter(id=>typeof id==='string'&&id.trim());
  const selected=desktopMode()?data.vision_model:activeModel();
  const model=models.includes(selected)?selected:models.length===1?models[0]:'';
  if(model)return [model.replace(/^.*\//,''),'Loaded in LM Studio: '+model];
  if(models.length>1)return [models.length+' models loaded',models.length+' models loaded in LM Studio'];
  return ['No model loaded','No model loaded in LM Studio'];
}
function renderTelemetry(){
  if(!telemetryPill)return;
  telemetryPill.hidden=!data?.pc||namedProject();
  if(telemetryPill.hidden)return;
  const vram=$('telemetryVram'),model=$('telemetryModel'),worker=$('telemetryWorker');
  const [modelText,modelLabel]=telemetryModel();
  const working=telemetryImprovement==='Improving';
  vram.textContent=telemetryMemory?.label||'VRAM —';
  if(telemetryMemory){
    vram.dataset.level=telemetryMemory.level;
    vram.title=telemetryMemory.level+' VRAM usage';
  }else{
    delete vram.dataset.level;
    vram.title='';
  }
  model.textContent=modelText;model.title=modelLabel;
  worker.hidden=!telemetryImprovement;
  worker.textContent=telemetryImprovement;
  worker.title=working?'Self-improvement worker active':'Idle self-improvement enabled';
  const label=['PC status',telemetryMemory?vram.textContent+' ('+telemetryMemory.level+')':'VRAM unavailable',modelLabel];
  if(telemetryImprovement)label.push(worker.title);
  telemetryPill.setAttribute('aria-label',label.join(', '));
}
function freeVramControl(){
  const available=personalPC();
  const hint=available?'Unloads idle LM Studio models and requests cache cleanup from Relay’s idle media worker. Wait for any work in other LM Studio clients to finish first.':
    data?.offline?'The offline profile keeps its configured models loaded.':'Free VRAM is available in the browser on the Relay PC.';
  return '<div><button type="button" class="secondary" data-do="freeVram" aria-describedby="freeVramHint"'+
    (available?'':' disabled')+'>Free VRAM</button><p id="freeVramHint" class="small">'+esc(hint)+
    '</p><p id="freeVramStatus" class="small" role="status"></p></div>';
}
async function freeVram(button){
  if(!personalPC())return;
  const status=$('freeVramStatus');
  button.disabled=true;
  status.textContent='Freeing idle GPU memory…';
  try{
    const result=await api('free_vram');
    const count=result.modelsUnloaded;
    const messages=[count?count+' LM Studio '+(count===1?'model unloaded.':'models unloaded.'):
      'No LM Studio models unloaded.'];
    if(result.modelError)messages.push('LM Studio could not confirm cleanup for all models.');
    if(result.workerReleaseRequested)messages.push('Idle media worker cleanup requested.');
    if(result.interrupted)messages.push('Cleanup stopped for waiting work.');
    status.textContent=messages.join(' ');
  }catch(error){
    status.textContent=error.message;
  }finally{
    button.disabled=false;
    if(personalPC()){
      clearTelemetry();
      void refreshTelemetry();
      void probe();
    }
  }
}
function clearTelemetry(){
  telemetryRequest?.abort();
  telemetryRequest=telemetryCheckedAt=telemetryModels=null;
  telemetryMemory=null;
  telemetryImprovement='';
  renderTelemetry();
}
async function refreshTelemetry(){
  if(!telemetryPill||!ticket||!data?.pc||namedProject()||document.hidden||
    telemetryRequest||Date.now()-telemetryCheckedAt<8000)return;
  const request=telemetryRequest=new AbortController();
  const improvements=data.sourceImprovements===true&&!data.offline;
  const timeout=setTimeout(()=>request.abort(),5000);
  const read=async route=>{
    try{return await api(route,{op:'status'},null,request.signal)}catch{return null}
  };
  try{
    const [gpu,worker]=await Promise.all([read('gpu'),improvements?read('improvements'):null]);
    if(telemetryRequest!==request)return;
    telemetryMemory=telemetryVram(gpu?.metrics?.['NVIDIA graphics']);
    const working=['generating','testing','restarting'].includes(worker?.state);
    telemetryImprovement=working?'Improving':worker?.automatic===true||worker?.autoApply===true?'Auto-improve':'';
    renderTelemetry();
  }finally{
    clearTimeout(timeout);
    if(telemetryRequest===request){
      telemetryRequest=null;
      telemetryCheckedAt=Date.now();
    }
  }
}
let countSequence=0,lastCount=0;
const validCount=n=>Number.isSafeInteger(n)&&n>=0&&n<=11;
// The home poll and both review panels can finish out of order.
function watchImprovementCount(){
  const seq=++countSequence;
  return count=>{
    if(seq<lastCount||data?.pc!==true||!validCount(count))return;
    lastCount=seq;
    if(count===data.improvementCount)return;
    data.improvementCount=count;
    renderSidebar();
  };
}
function workspaceCategory(name){
  if(/\.(?:jpg|jpeg|png|webp|gif|avif|bmp|mp4|webm|mov|wav|flac|mp3|m4a|ogg)$/i.test(name))return 'media';
  if(/\.(?:3mf|stl|gcode|scad|obj|step|stp|svg)$/i.test(name))return 'cad';
  return 'docs';
}

function shellTimeline(events){
  return events.map(event=>/^Step (\d+) of (\d+) · (.+)$/.exec(event)).filter(Boolean)
    .map(([,index,total,label])=>({index:Number(index),total:Number(total),label}));
}

function shellPrimaryView(view){
  if(view==='today')return 'today';
  return ['files','library','analysis'].includes(view)?'files':view==='settings'?'settings':'chat';
}

const today=typeof setupAssistantCenter==='function'?setupAssistantCenter({api,
  target:()=>{
    $('title').textContent='Today';
    const host=document.createElement('div');host.className='assistant-center';
    $('page').replaceChildren(host);
    if(document.documentElement.dataset.relayLegacyLayout)return host;
    const heading=document.createElement('div');
    heading.dataset.todayHeading='';
    const composer=document.createElement('div');
    composer.className='today-composer';
    const quick=document.createElement('div');
    quick.className='today-quick';
    quick.innerHTML=[
      btn('workspaceStatus','View activity','ListChecks'),
      creativeStudio?.eligible()?btn('creativeStudio','Creative Studio','Sparkles'):'',
      data.pc&&data.workspace?btn('library','Library','BookOpen'):'',
      personalPC()?btn('diagnose','Check PC','Cpu'):btn('deviceConnections','Connections','Link')
    ].join('');
    const content=document.createElement('div');
    content.dataset.todayContent='';
    host.append(heading,composer,quick,content);
    composer.append($('compose'));
    $('compose').hidden=false;
    renderComposer();
    return host;
  },
  greeting:()=>greetingText(),
  health:()=>data?.pc&&!namedProject()&&!data.offline&&telemetryMemory
    ?(Date.now()-telemetryCheckedAt>24000?'Status needs a fresh reading':telemetryMemory.label)
    :'Status unavailable'
}):null;
let workspaceFilter='all';
const workspaceFilters=[['all','All'],['media','Media & Audio'],['cad','3D & CAD'],['docs','Docs & Library']];
function workspaceLinks(){
  return [skills&&!data?.offline?btn('skills','Skills','ListChecks','secondary'):'',
    creativeStudio?.eligible()?btn('creativeStudio','Creative Studio','Image','secondary'):'',
    data?.pc&&data.workspace?btn('mediaGallery','Media gallery','Layers3','secondary'):'',
    library&&data?.pc&&data.workspace?btn('library','Library','BookOpen','secondary'):'',
    data?.pc&&data.workspace&&!data.offline?btn('episodicOpen','Project memory','NotebookText','secondary'):'',
    analysis&&data?.pc&&!namedProject()?btn('analysis','Analyze a file','FileSpreadsheet','secondary'):''].join('');
}
const taskCountText=count=>count?count+' active '+(count===1?'task':'tasks')+'.':'No active tasks.';
function activityMenu(){
  const running=data.items.filter(j=>active(j.state)).length;
  const manage=data.pc&&!data.offline&&!namedProject();
  popup('Activity',`<p id="activityTaskCount" role="status">${taskCountText(running)}</p>
    <div class="stack">${btn('tasks','Tasks','ListChecks','secondary')}${btn('memory','Memory','NotebookText','secondary')}
    ${recurrences&&data.pc&&!namedProject()?btn('recurrences','Schedules','CalendarClock','secondary'):''}
    ${manage?btn('reflexSettings','Event reflexes','Bell','secondary'):''}
    ${creativeStudio?.eligible()?btn('creativeStudio','Creative Studio','Image','secondary'):''}
    ${skills&&!data.offline?btn('skills','Skills','ListChecks','secondary'):''}
    ${data.performanceShared?btn('performanceLab','Performance Lab','Activity','secondary'):''}
    ${!data.pc&&canStartTalk()?btn('talk','Talk with Relay','Mic','secondary'):''}</div>
    <ul id="activityReflexes" class="stack" aria-label="Event notifications" hidden></ul>`,'workspaceStatus');
  renderReflexNotices(data,null);
}
function commandPalette(){
  if(!data||$('dialog').open||voice.active)return false;
  const actions=[['today','Today','CalendarClock'],['new','New chat','SquarePen'],['files','Workspace','FolderClosed'],['settingsSimple','Settings','Settings'],
    ['tasks','Tasks','ListChecks'],['memory','Memory','NotebookText'],['conversationSearch','Search chats','Search'],
    ...(library&&data.pc?[['library','Library','BookOpen']]:[]),
    ...(recurrences&&data.pc&&!namedProject()?[['recurrences','Schedules','CalendarClock']]:[]),
    ...(data.pc&&data.workspace?[['mediaGallery','Media gallery','Layers3']]:[]),
    ...(creativeStudio?.eligible()?[['creativeStudio','Creative Studio','Image']]:[]),
    ...(liveAvailable()?[['seeScreen','See my screen','Monitor']]:[]),
    ...(personalPC()&&!data.offline?[['phone','Pair phone','Smartphone']]:[]),
    ...(canStartTalk()?[['talk','Voice','Mic']]:[])];
  popup('Find an action',`<label>Search actions<input id="commandSearch" type="search" autocomplete="off"></label>
    <div id="commandResults" class="stack">${actions.map(([action,label,icon])=>btn('paletteAction',label,icon,'secondary',action)).join('')}</div>
    <p id="commandEmpty" class="small" role="status" hidden>No actions match.</p>`,'commandPalette');
  const input=$('commandSearch');
  const choices=()=>Array.from($('commandResults').querySelectorAll('button'));
  input.oninput=()=>{
    const query=input.value.trim().toLowerCase(),buttons=choices();
    for(const button of buttons)button.hidden=!button.textContent.toLowerCase().includes(query);
    $('commandEmpty').hidden=buttons.some(button=>!button.hidden);
  };
  input.onkeydown=event=>{
    const match=choices().find(button=>!button.hidden);
    if(match&&event.key==='ArrowDown'){event.preventDefault();match.focus()}
    if(match&&event.key==='Enter'){event.preventDefault();match.click()}
  };
  input.focus();return true;
}
function startTour(){
  popup('What can Relay do?',`<div class="stack">
    <p><strong>Chat</strong> to ask a question, work with a file or get help with your screen.</p>
    <p>Open <strong>Workspace</strong> to find uploads, saved artifacts and the Library.</p>
    <p>Use <strong>Settings</strong> for voice, appearance, phone setup and optional connections.</p>
    <p>Press <kbd>Ctrl+K</kbd> to find an action anywhere in Relay.</p></div>`,'firstTour');
}
async function openStarter(kind){
  if(!data||busy||isUploading||voice.active)return;
  if(kind==='screen'){
    if(!liveAvailable())return notify('See My Screen is available in Personal on your Windows PC.');
    if(!composing())await navigate('new');
    return mode==='live'?pickDesktop():chooseMode('live');
  }
  if(kind==='media'){
    const modes=modeChoices().filter(mode=>mode==='comfy'||mode==='music');
    return modes.length?modesDialog('Make something',modes):notify('Media tools are available in Personal on your PC.');
  }
  const field=$('prompt');
  if(field.value.trim()||files.length)return notify('Your draft is still here. Open a new chat to try a starter.');
  chooseMode('chat');
  if(kind==='write'){
    field.value='Write a short, practical guide to starting a neighborhood pollinator garden. Include a checklist.';
  }else if(kind==='weather'){
    field.value='What is the weather this weekend in ';
  }else if(kind==='health'){
    field.value='Check my PC health.';
  }else if(kind==='photo'){
    field.value='Create a photo of ';
  }else if(kind==='sample'){
    const session=ticket, generation=pageGeneration;
    const response=await fetch('/samples/print-log.csv',{cache:'no-store'});
    if(!response.ok)throw Error('The bundled print log is unavailable.');
    const blob=await response.blob();
    if(ticket!==session||pageGeneration!==generation||field.value.trim()||files.length)return;
    field.value=comparePrompt;
    await uploadFiles([new File([blob],'print-log.csv',{type:'text/csv'})]);
    if(ticket!==session||pageGeneration!==generation)return;
  }else return;
  field.dispatchEvent(new Event('input',{bubbles:true}));focusPrompt();
}
function renderSidebar(){
  if(!data)return;
  let activeJobs=data.items.filter(j=>active(j.state)).length;
  const waiting=data.pc===true&&validCount(data.improvementCount)?data.improvementCount:0;
  const [tasks,filesButton,memoryButton]=[['tasks','ListChecks','Tasks',activeJobs],['files','FolderClosed','Files',0],['memory','NotebookText','Memory',waiting]].map(([v,ic,t,n])=>{
    const label=v==='memory'&&n?` aria-label="Memory, ${n} improvement${n===1?'':'s'} waiting for review"`:'';
    return `<button data-do="${v}" class="${view===v?'active':''}"${label}>${I(ic)}${t}${n?`<span class="count">${n}</span>`:''}</button>`;
  });
  const openNav=Array.from($('nav').querySelectorAll?.('.legacy-navigation')||[],item=>item.open);
  $('nav').innerHTML=`${projectSpaces?.sidebar()||''}<details class="nav-group legacy-navigation" ${openNav[0]?'open':''}>
    <summary>More actions</summary>${tasks}${filesButton}${memoryButton}
    ${drafts&&data.pc&&data.draftScope?btn('drafts','Drafts','FileText',''):''}
    ${conversations?btn('conversationSearch','Search chats','Search',''):''}
  </details>`;
  const status=$('workspaceStatus');
  if(status){status.hidden=false;status.textContent=activeJobs?'Activity · '+activeJobs:'Activity';}
  if(liveDialog==='workspaceStatus'){
    const count=$('activityTaskCount'),text=taskCountText(activeJobs);
    if(count&&count.textContent!==text)count.textContent=text;
  }
  const tools=[
    data.pc&&data.workspace?btn('mediaGallery','Media gallery','Layers3',''):'',
    canStartTalk()?`<button type="button" data-do="talk" title="Start or show the microphone conversation">${$('mic').innerHTML}Talk with Relay</button>`:'',
    library&&data.pc&&data.workspace?btn('library','Library','BookOpen',view==='library'?'active':''):'',
    recurrences&&data.pc&&data.workspace?.project==='owner'?btn('recurrences','Schedules','CalendarClock',view==='recurrences'?'active':''):'',
    analysis&&data.pc&&data.workspace?.project==='owner'?btn('analysis','Analyze & Improve','FileSpreadsheet',view==='analysis'?'active':''):''
  ].join('');
  if(tools)$('nav').insertAdjacentHTML('beforeend',`<details class="nav-group legacy-navigation" ${openNav[1]?'open':''}><summary>PC tools</summary>${tools}</details>`);
  $('recent').innerHTML=data.topics.map(t=>`<button data-do="chat" class="${current===t.topic?'active':''}" data-id="${esc(t.topic)}" title="${esc(t.title)}">${t.pinned?'Pinned · ':''}${esc(t.title)}</button>`).join('')||'<p>Your conversations will appear here.</p>';
  $('foot').innerHTML='<p class="nav-label">System</p>'+(namedProject()?'':(data.pc&&!data.offline?btn('phone','Pair phone','Smartphone',''):'')+btn('diagnose',data.pc?'PC status':'Connection status','Cpu',''))+btn('settingsSimple',data.pc?'Settings':'This device','Settings','');
  $('model').innerHTML=`<span class="dot ${(data.model||desktopMode())&&online!==false?'ok':''}"></span><span class="cut">${esc(online===false?'LM Studio offline':shortModel())}</span>${I('ChevronDown')}`;
  $('model').title=shortModel();
  syncSidebarSelection();
  renderTelemetry();
}
function syncSidebarSelection(){
  const primary=liveDialog==='settings'?'settings':shellPrimaryView(view);
  for(const item of document.querySelectorAll('button[data-shell-view]')){
    item.classList.remove('active');
    if(item.dataset.shellView===primary)item.setAttribute('aria-current','page');
    else item.removeAttribute('aria-current');
  }
  for(const item of document.querySelectorAll('#sidebar button[aria-current="page"]')){
    if(item.dataset.shellView)continue;
    item.classList.remove('active');
    item.removeAttribute('aria-current');
  }
  const selected=view==='chat'
    ?Array.from(document.querySelectorAll('#recent button[data-id]')).find(item=>item.dataset.id===current)
    :document.querySelector?.('#sidebar button[data-do="'+view+'"]');
  if(selected&&!selected.dataset.shellView){
    selected.classList.add('active');
    selected.setAttribute('aria-current','page');
  }
}
function resetDraft(){
  setComposerMinimized(false);
  setComposerTools(false);
  if($('prompt').style)$('prompt').style.height='';
  branchDraft=null;
  capability='';
  ignoreStyle=false;
  copySubmission=null;
  voice.clearReview?.('voice');
  shotFrames.fill('');moviePanelOpen=false;movieQuality=null;movieScore=null;movieVoice='';reuseMovie='';
  musicSeconds='30';musicLyrics='';
  previousSources?.reset();
  files=[];due=0;videoSeconds=0;generateFrame=false;$('prompt').value='';
}
const personalPC=()=>data?.pc===true&&!data.offline&&!namedProject()&&location.hostname==='127.0.0.1';
const autoComfy=()=>personalPC()&&data.autoComfy===true;
const autoRoute=()=>personalPC()&&data.autoRoute===true;
const renderTypes=new Map([['auto-image','Image'],['auto-video','Text to video'],['auto-animate','Image to video'],
  ['auto-movie','Cinematic clip (30s)']]);
const frameImage=name=>/\.(png|jpg|jpeg|webp)$/i.test(name);
const soundtrack=name=>/\.wav$/i.test(name);
const oversizedTrack=f=>soundtrack(f.name)&&f.size>8*1024*1024;
const automaticRender=()=>mode==='comfy'&&autoComfy()&&renderTypes.has(option);
const videoRender=()=>automaticRender()&&['auto-video','auto-animate'].includes(option);
const movieRender=()=>automaticRender()&&option==='auto-movie';
const narratedScore=score=>score==='narrated'||score==='ace-narrated';
const aceScore=score=>score==='ace'||score==='ace-narrated';
const aceLink='<a href="https://acemusic.ai" target="_blank" rel="noopener noreferrer">ACE Music</a>';
const aceSetup='Install ACE Music and set up Flash on this PC. Start its local service or set RELAY_ACE_MUSIC_EXE and restart Relay.';
let musicSeconds='30',musicLyrics='';
const movieFileHint='Choose up to six PNG, JPEG or WebP images and one WAV soundtrack.';
const movieQualities=new Map([
  ['',{label:'Wan 2.2 Standard · 480p · 16 fps',
    hint:'Standard renders each shot at 480p and upscales it for the 720p export.'}],
  ['wan',{label:'Wan 2.2 Cinematic · 720p · 16 fps',
    hint:'Native 720p takes more GPU time. Relay uses 4 steps with compatible adapters installed, otherwise 20.'}],
  ['wan-full',{label:'Wan 2.2 Full · 720p · 16 fps · Very slow',
    hint:'Native 720p with 20 steps per shot and no adapters. Allow much more GPU time.'}],
  ['ltx',{label:'LTX-2.3 Cinematic · 1280 × 704 · 24 fps',
    hint:'Relay creates missing starting images and exports at 720p. '+
      'LTX generates 5 seconds per shot. Each cut is 30 seconds including a 5-second title. '+
      'For a longer trailer, aim for 1 minute and stay under 90 seconds. '+
      'Join two or three cuts in an external editor and keep only the last title for 55 or 80 seconds.'}]
]);
const ltxInstalled=()=>data?.movieDefaultQuality==='ltx';
const savedQuality=quality=>quality==='standard'?'':quality;
const movieVoices=new Map([
  ['qwen','Qwen3-TTS · Dramatic trailer (TTS-Audio-Suite)'],
  ['af_heart','Geeky Kokoro · Heart'],
  ['am_michael','Geeky Kokoro · Michael'],
  ['am_adam','Geeky Kokoro · Adam']
]);
const scoreLabels=new Map([['suspense','Suspense'],['adventure','Adventure'],['drama','Drama']]);
const installedScores=()=>Array.isArray(data?.movieScores)?[...scoreLabels.keys()].filter(key=>data.movieScores.includes(key)):[];
const installedNarrator=()=>movieVoices.has(data?.movieNarrator)?data.movieNarrator:'';
// Only null is a fresh choice. Empty strings select Wan Standard and automatic music or silence.
let shotFrames=Array(6).fill(''),moviePanelOpen=false,movieQuality=null,movieScore=null,movieVoice='',reuseMovie='';
let videoSeconds=0,generateFrame=false;
function recentFrame(){
  if(!autoComfy()||view!=='chat'||!current)return {};
  for(let i=topicData.length-1;i>=0;i--){
    const row=topicData[i];
    if(row.frameEligible===false||(row.topic&&row.topic!==current)||!['done','failed','review'].includes(row.state))continue;
    const images=frameImage(row.output)?[row.output]:row.files.filter(frameImage);
    if(row.removedFrame&&!images.length)return {problem:'The previous image was removed. Choose a first frame.'};
    if(!images.length)continue;
    if(images.length>1)return {problem:'Choose one of the images from this chat.'};
    if(!data.files.some(f=>f.name===images[0]))return {problem:'The last image is unavailable. Choose a first frame.'};
    return {name:images[0]};
  }
  return {};
}
function frameOptions(frame,latest,generate,talk=false){
  const names=data.files.map(f=>f.name).filter(frameImage);
  // A fresh paste may precede the next file listing.
  if(frame&&!names.includes(frame))names.unshift(frame);
  const automatic=latest.problem||(latest.name?'Latest in this chat · '+latest.name:talk?'Use the latest image if available':'');
  const choice=frame||(!generate&&automatic?':chat':'');
  const item=(name,label)=>`<option value="${esc(name)}" ${name===choice?'selected':''}>${esc(label)}</option>`;
  return (automatic?item(':chat',automatic):'')+item('','Generate from my prompt')+names.map(name=>item(name,name)).join('');
}
function videoLength(id,seconds,disabled=false,preview=false){
  return `<label class="render-frame">Video length
    <select id="${id}" ${disabled?'disabled':''}>
      <option value="" ${!seconds?'selected':''}>Use prompt or 5 seconds</option>
      ${preview?`<option value="1" ${seconds===1?'selected':''}>1-second preview</option>`:''}
      <option value="5" ${seconds===5?'selected':''}>5 seconds</option>
      <option value="10" ${seconds===10?'selected':''}>10 seconds</option>
    </select></label>`;
}
const downloadNote='Relay starts ComfyUI on your PC and downloads missing models from Hugging Face (up to 65 GB). Each download is checked against a pinned version.';
const imageEditNote='Image edits save a copy. Relay may search Wikimedia Commons for public subjects you name. Add “local only” to skip that search.';
function toolNotes(){
  const notes=[];
  if(autoRoute())notes.push(imageEditNote,'Auto can send public queries to Bing or Wikipedia and read public HTTPS pages. For papers, Auto searches Europe PMC and reads PubMed Central. Try “Deep research on lunar eclipses.” Office requests can save new files in Relay Files or prepare drafts for review.');
  if(autoComfy())notes.push('Generating new images or videos starts ComfyUI and may download missing pinned models (up to 65 GB).');
  if(autoComfy()&&installedNarrator())notes.push('Auto narrates cinematic clips on this PC. Ask for music only or a silent clip to skip narration.');
  else if(autoComfy()&&installedScores().length)notes.push('Auto uses a matching local score when installed. Attach a WAV or ask for a silent clip to override it.');
  return notes.join(' ');
}
function availableWorkflow(name){
  if(renderTypes.has(name))return autoComfy()?name:'';
  return data.workflows.some(f=>f.name===name)?name:'';
}
function initialWorkflow(name){
  return availableWorkflow(name)||(autoComfy()?'auto-image':'');
}
function canUsePersonalTools(){
  return personalPC()&&!branchDraft&&!due&&!chatLinks.ids().length&&!pcFiles.request().targets.length;
}
function canRoute(){
  return mode==='chat'&&!plainChat&&!capability&&autoRoute()&&canUsePersonalTools();
}
// The normal Personal composer routes each request. A manual choice belongs
// to its chat and never restores a desktop target or grants access.
function rememberOverride(topic){
  if(!topic||!autoRoute()||mode==='live')return;
  const choice=mode==='chat'?(plainChat?plainChatChoice:null):mode;
  preference('relay.override.'+topic,choice);
}
function restoreOverride(topic){
  const saved=topic&&preference('relay.override.'+topic);
  plainChat=saved===plainChatChoice;
  mode=saved!=='live'&&modeChoices().includes(saved)?saved:'chat';
  option=mode==='comfy'?initialWorkflow(preference(workflowKey)):'';
}
function chooseMode(next,workflow,selectedCapability=''){
  const explicitChat=next===plainChatChoice;
  if(explicitChat){
    if(!autoRoute())return;
    next='chat';
  }
  if(!modeChoices().includes(next))return;
  if(next==='music'&&(isUploading||files.length||!canUsePersonalTools()))
    throw Error('Finish uploads and remove files, chat links and scheduled times before creating music.');
  if(next==='desktop'||next==='live')checkDesktopDraft();
  if(desktopWindow&&mode!==next)delete desktopWindow.talk;
  if(next==='live'||mode==='live')desktopWindow=null;
  if(next!=='desktop'&&desktopWindow?.armed){
    if(entireDesktop(desktopWindow))desktopWindow=null;
    else desktopWindow.armed=false;
  }
  mode=next;
  plainChat=explicitChat;
  capability=selectedCapability;
  option=mode==='comfy'?(workflow===undefined?initialWorkflow(preference(workflowKey)):availableWorkflow(workflow)):'';
  if(!movieRender()){
    movieQuality=null;
    movieVoice='';
    reuseMovie='';
    if(movieScore==='narrated'||aceScore(movieScore))movieScore=null;
  }
  if(autoRoute())rememberOverride(current);
  else if(mode!=='live')preference(modeKey,mode);
  if(option)preference(workflowKey,option);
  if(editingDraft)saveDraft();
  renderComposer();
  if(view==='new')renderSetup();
  if(desktopMode()&&!desktopWindow)return pickDesktop();
  if(mode==='comfy'&&!option){comfy();return}
  closePop();focusPrompt()
}
function checkDesktopDraft(){
  if(!data?.pc)throw Error('Use Desktop on this PC.');
  if(isUploading)throw Error('Wait for your upload to finish before choosing Desktop.');
  if(files.length||pcFiles.request().targets.length||chatLinks.ids().length||due)
    throw Error('Remove attachments, linked chats and scheduled times before using Desktop. Your draft is unchanged.');
}
function hasDesktopAccess(){
  return !!(data?.pc&&current&&desktopAccess?.topic===current&&desktopAccess.id===desktopWindow?.id
    &&entireDesktop(desktopAccess)===entireDesktop(desktopWindow));
}
function restoreDesktopAccess(grant){
  const previous=desktopAccess;
  desktopAccess=data?.pc&&current&&grant?.auto===true&&grant.id
    ?{id:grant.id,name:grant.name,topic:current,scope:grant.scope,remembered:grant.remembered===true}:null;
  if(mode==='live'){
    // A different tab's normal Desktop grant cannot become a Live selection.
    if(desktopAccess)desktopWindow=null;
  }else if(desktopAccess&&(!desktopWindow||desktopWindow.bound||desktopWindow.id===grant.id)){
    desktopWindow={...desktopAccess,bound:true,expires:Infinity};
  }else if(previous&&desktopWindow?.id===previous.id){
    if(entireDesktop(desktopWindow))desktopWindow=null;
    else desktopWindow.expires=Date.now()+desktopLifetime;
  }
  if(previous||desktopAccess)renderComposer();
}
async function revokeDesktop(){
  if(!data?.pc||!current||desktopAccess?.topic!==current)return;
  const topic=current;
  await api('desktop_access',{topic,op:'revoke'});
  if(current!==topic||!data?.pc)return;
  threadRequest++; // A thread response started before revocation can contain the old grant.
  restoreDesktopAccess(null);
  await refresh(true);
}
function toggleDesktop(){
  if(mode!=='desktop'||!data?.pc||!desktopWindow||desktopWindow.topic!==current||busy)return;
  if(hasDesktopAccess())return revokeDesktop();
  if(entireDesktop(desktopWindow)){desktopWindow=null;renderComposer();return}
  if(desktopWindow.expires<=Date.now())return pickDesktop();
  desktopWindow.armed=!desktopWindow.armed;
  renderComposer();
}
function desktopRevokeChip(){
  return `<button type="button" class="chip desktop-allowed" data-do="desktopRevoke"
    title="Turn off Desktop access for ${esc(desktopAccess.name)}">${I('Monitor')}${entireDesktop(desktopAccess)?'Entire desktop':'Window access'} · Turn off${I('X')}</button>`;
}
function desktopMethods(topic,currentPicker){
  const load=$('desktopMethods'),clear=$('clearDesktopMethods'),summary=$('methodSummary');
  const grant=desktopAccess.id;
  const currentGrant=()=>currentPicker()&&desktopAccess?.id===grant&&entireDesktop(desktopAccess);
  async function inspect(reset){
    if(!currentGrant()||load.disabled||reset&&clear.hidden)return;
    load.disabled=clear.disabled=true;
    summary.textContent=reset?'Clearing saved methods…':'Checking this chat…';
    try{
      const response=await api('learning',{op:reset?'desktop_clear':'desktop_status',topic});
      if(!currentGrant())return;
      const saved=response.methods||{},lines=[];
      if(response.enabled){
        if(saved.plan==='concise'||saved.plan==='regular')
          lines.push(saved.plan==='concise'?'Try a shorter plan first.':'Try a detailed plan first.');
        for(const [group,name] of [['browser','Browsers'],['editor','Editors'],['other','Other apps']]){
          if(['print','graphics'].includes(saved[group]))lines.push(name+' · '+
            (saved[group]==='graphics'?'Windows Graphics Capture':'PrintWindow'));
        }
      }
      clear.hidden=!lines.length;
      summary.textContent=lines.join('\n')||(!response.enabled?'Learning is off for this chat.':
        reset?'Saved methods cleared. Access is unchanged.':'No recovery methods saved yet.');
    }catch(error){
      if(currentGrant())summary.textContent=error.message;
    }finally{
      load.disabled=clear.disabled=false;
    }
  }
  load.onclick=()=>inspect(false);
  clear.onclick=()=>inspect(true);
}
async function pickDesktop(){
  const live=mode==='live',epoch=data?.desktopEpoch;
  if(!desktopMode()||!data?.pc||busy||(live&&!liveAvailable()))return;
  // Listing windows invalidates the previous list's unused permissions.
  if(desktopWindow&&!desktopWindow.bound){desktopWindow=null;renderComposer()}
  const canSaveNow=current&&topicData.some(j=>j.mode==='desktop'&&!j.desktopLive)&&!topicData.some(j=>active(j.state));
  const canInspect=data.desktopMethods===true&&!live&&current&&desktopAccess?.topic===current&&entireDesktop(desktopAccess);
  const intro=live?`<section class="desktop-entire" id="liveEntireChoice" hidden>
      <button type="button" class="primary" id="liveEntire" disabled>${I('Monitor')}Entire desktop</button>
      <p class="sub">The local vision model can see all visible apps for one task. Guide me only points or answers. Act for me can open, restore and switch apps, click and type.</p>
    </section>
    <p class="live-hint">${I('ScanLine')}<span>You can move the mouse. Clicking, scrolling or typing stops Live Desktop. Press <kbd>${desktopStopKey}</kbd> to stop.</span></p>`:`<section class="desktop-entire">
      <div class="row">${I('Monitor')}<strong>Entire desktop</strong></div>
      <p class="sub">${entireWarning}</p>
      <p class="small">Full access starts when you send and lasts until Relay restarts. Stop with <kbd>${desktopStopKey}</kbd> or the Stop button in Relay.</p>
      <button type="button" class="primary" id="desktopEntire">${I('ShieldCheck')}${entireLabel}</button>
      <div class="desktop-remember">
        <strong>Remember after restart</strong>
        <p class="small">${desktopAccess?.remembered?'Saved':canSaveNow?'Save now':'Save on send'} for this chat and PC sign-in only. Stop, Turn off or signing out clears the permission. Relay never resumes interrupted Desktop tasks.</p>
        ${desktopAccess?.remembered?'':'<button type="button" class="secondary" id="desktopRemember">Allow and remember full access</button>'}
      </div>
      ${canInspect?`<div class="desktop-remember">
        <button type="button" id="desktopMethods" class="secondary mini">What worked in this chat</button>
        <p class="small">Relay can remember which planning or capture method recovered a verified task. It saves no images or inputs as lessons.</p>
        <div id="methodSummary" role="status" class="small"></div>
        <button type="button" id="clearDesktopMethods" class="secondary mini" hidden>Clear saved methods</button>
      </div>`:''}
        </section>
    ${localForm?.button()||''}`;
  popup(live?'Live Desktop':'Desktop access',`${intro}
    <div class="split"><strong>One window</strong>${btn('desktopPicker','Refresh','RefreshCw','secondary mini')}</div>
    ${live?'':'<p class="sub">Keep the app open. Review each step or allow automatic control of that window only.</p>'}
    <div id="desktopWindows" class="list" aria-live="polite"><p class="hint">Looking for windows…</p></div>
    <p class="hint">Relay sends images to the local vision model. Keep passwords and private information out of view.</p>
    <p class="small">${desktopAccess?'A new selection turns off the previous permission.':live?'You have 10 minutes to start. Access ends with this task.':'Manual window selections last 10 minutes. Sending a request renews the selection.'}</p>`,'desktop');
  const list=$('desktopWindows');
  const expires=Date.now()+desktopLifetime;
  const topic=current;
  const currentPicker=()=>liveDialog==='desktop'&&$('desktopWindows')===list&&data?.pc&&current===topic
    &&(live?mode==='live'&&liveAvailable()&&epoch===data.desktopEpoch:mode==='desktop');
  if(canInspect)desktopMethods(topic,currentPicker);
  let selecting=false;
  const select=async choice=>{
    if(!currentPicker()||selecting||busy)return;
    selecting=true;
    if(desktopAccess){
      try{await revokeDesktop()}
      catch(err){selecting=false;if(currentPicker())notify(err.message);return}
      if(!currentPicker())return;
    }
    desktopWindow={...choice,topic,...(live?{epoch,liveKind:'guide'}:{})};
    closePop();renderComposer();focusPrompt();
  };
  // Allow full access even when there are no open windows to list.
  if(!live)$('desktopEntire').onclick=()=>select({name:'Entire desktop',scope:'entire',armed:true,expires:Infinity});
  if(!live&&!desktopAccess?.remembered)$('desktopRemember').onclick=async()=>{
    if(!canSaveNow)return select({name:'Entire desktop',scope:'entire',armed:true,remembered:true,expires:Infinity});
    if(!currentPicker()||selecting||busy)return;
    selecting=true;
    try{
      if(desktopAccess&&!entireDesktop(desktopAccess))await revokeDesktop();
      if(!currentPicker())return;
      await api('desktop_access',{op:'remember',topic,desktopScope:'entire',desktopAuto:true});
      if(!currentPicker())return;
      desktopWindow=null;
      closePop();
      await refresh(true);
      if(current===topic)focusPrompt();
    }catch(err){selecting=false;notify(err.message)}
  };
  try{
    const {windows,liveEntire}=await api('desktop_windows',live?{live:true}:{});
    if(!currentPicker())return;
    if(live){
      const whole=$('liveEntire');
      const offered=typeof liveEntire==='string'&&!!liveEntire.trim();
      $('liveEntireChoice').hidden=whole.disabled=!offered;
      whole.onclick=offered?()=>{
        if(!currentPicker())return;
        if(Date.now()>=expires)return notify('Refresh the list to choose access.');
        return select({id:liveEntire,name:'Entire desktop',scope:'entire',expires});
      }:null;
    }
    list.innerHTML=windows.map((w,i)=>`<button type="button" class="listrow" data-window="${i}">
      ${I('Monitor')}<bdi class="grow">${esc(w.name)}</bdi>${I('ChevronRight')}</button>`).join('')||
      '<p class="hint">No windows available. Open or restore the app, then select Refresh.</p>';
    list.onclick=async e=>{
      const option=e.target.closest('button[data-window]');
      if(!option||!currentPicker()||option.disabled)return;
      if(Date.now()>=expires){notify('Refresh the list to choose a window.');return}
      const choice=windows[Number(option.dataset.window)];
      if(choice?.id)await select({id:choice.id,name:choice.name,expires});
    };
  }catch(e){
    if(currentPicker())list.innerHTML=`<p class="hint" role="alert">${esc(e.message)}</p>`;
  }
}
const isImage=name=>/\.(?:png|jpe?g|webp|gif|bmp)$/i.test(name);
const previews=new Map(),artifactPreviews=new Map();
let observer;
function imagePreview(name,galleryRevision){
  const stamp=data?.files?.find(f=>f.name===name)?.ts;
  const revision=galleryRevision?` data-gallery-revision="${esc(galleryRevision)}"`:'';
  return `<span class="image-preview" data-stamp="${esc(stamp)}" data-preview="${esc(name)}"${revision}>${I('Image')}</span>`;
}
function priorFile(name){
  if(!isImage(name))return btn('download',name,'Paperclip','chip cut',name);
  return `<div class="image-history">
    <button type="button" class="chip image-chip" data-do="download" data-id="${esc(name)}" title="Download ${esc(name)}">${imagePreview(name)}<span class="cut">${esc(name)}</span></button>
    ${mini('reattach','Plus','Reattach '+name+' to your next message',name)}
    ${cropper&&!namedProject()?mini('cropSource','Image','Check image source for '+name,name):''}</div>`;
}
async function showImageSource(name){
  const page=pageGeneration,session=ticket;
  const {details}=await api('crop_source',{name});
  if(page!==pageGeneration||session!==ticket)return;
  const c=details?.crop;
  const description=details?.verified
    ?`<p>From <strong>${esc(details.source)}</strong></p>
      <p class="small">Original ${c.sourceWidth} × ${c.sourceHeight} px · Left ${c.x}, top ${c.y} · Selection ${c.width} × ${c.height} px</p>
      ${btn('download','Download original','Download','secondary',details.source)}`
    :`<p class="small">${esc(details?.reason||'This image has no recorded crop in this workspace.')}</p>`;
  popup('Image source',`<bdi>${esc(name)}</bdi>`+description);
}
async function cropFile(source){
  if(namedProject()||!cropper||!composing()||busy||isUploading||!isImage(source)||!files.includes(source))return;
  const page=pageGeneration,session=ticket,index=files.indexOf(source);
  const isCurrent=()=>ticket===session&&page===pageGeneration&&files[index]===source;
  let result;
  const saved=await cropper.open(source,{isCurrent,submit:async({name,crop,sourceSha256},signal)=>{
    result=await api('save_crop',{name,source,crop,sourceSha256},null,signal);
    if(!result.verified||result.source!==source||result.sourceSha256!==sourceSha256)
      throw Error('The crop could not be verified. Check Relay Files.');
  }});
  if(!saved||!isCurrent())return;
  files[index]=result.name;frameChanged();renderComposer();saveDraft();
  await refresh(true);
  if(ticket===session&&page===pageGeneration&&files.includes(result.name)){
    saveDraft();focusPrompt();notify('Crop attached. The original is still in Relay Files.');
  }
}
async function preview(node){
  const name=node.dataset.preview;
  if(!name||!ticket||!node.isConnected)return;
  delete node.dataset.preview;
  const key=ticket,stamp=data.files.find(f=>f.name===name)?.ts;
  const revision=node.dataset.galleryRevision;
  if(revision){
    const selected=galleryCache;
    const src=await api('thumbnail',{name,galleryRevision:revision}).then(r=>r.src).catch(()=>'');
    if(ticket===key&&node.isConnected&&selected===galleryCache&&liveDialog==='mediaGallery')
      renderPreview(node,src);
    return;
  }
  let cached=previews.get(name);
  if(!cached||(cached.stamp&&stamp&&cached.stamp!==stamp)){
    const result=api('thumbnail',{name}).then(r=>r.src).catch(()=>'');
    cached={stamp,result};
    previews.set(name,cached);
    if(previews.size>48)previews.delete(previews.keys().next().value);
  }
  cached.stamp??=stamp;
  const src=await cached.result;
  if(ticket!==key||!node.isConnected||previews.get(name)!==cached)return;
  renderPreview(node,src);
}
function renderPreview(node,src){
  if(!/^data:image\/(png|jpe?g|webp|gif|bmp);base64,/i.test(src))return;
  const image=document.createElement('img');
  image.addEventListener('load',()=>node.replaceChildren(image),{once:true});
  image.alt='';image.src=src;
}
function showPreviews(){
  if(typeof IntersectionObserver!=='undefined'){
    observer??=new IntersectionObserver(entries=>{
      for(const e of entries)if(e.isIntersecting){observer.unobserve(e.target);showPreview(e.target)}
    });
    observer.disconnect();
  }
  const nodes=[...document.querySelectorAll('[data-preview]'),...document.querySelectorAll('[data-artifact]')];
  for(const node of nodes){
    if(observer)observer.observe(node);else showPreview(node);
  }
}
function showPreview(node){
  if(node.dataset.artifact)void previewArtifact(node);
  else void preview(node);
}
// Reply volume belongs to this browser's audio output. Moving the slider
// should never cancel a preview, send a settings request or restart speech.
function applyReplyVolume(){
  gameTalk?.setVolume?.(replyVolume);
  voicePreview?.setVolume?.(replyVolume);
}
function syncReplyVolume(){
  function sync(where,get){
    const slider=get(where+'Volume');
    if(!slider)return;
    slider.value=String(replyVolume);
    slider.setAttribute('aria-valuetext',replyVolume+'%');
    get(where+'VolumeValue').textContent=replyVolume+'%';
    slider.oninput=()=>{
      const level=Number(slider.value);
      if(Number.isInteger(level)&&level>=0&&level<=100){
        replyVolume=level;
        applyReplyVolume();
        preference(replyVolumeKey,String(level));
      }
      syncReplyVolume();
    };
  }
  if(liveDialog==='settings')sync('settings',$);
  if(talkPanel)sync('talk',talkPanel.get);
}
// Voice, speed and spoken replies use the shared Personal preferences.
let voiceVersion=0,voiceSaving=null;
function voiceControls(where){
  if(!personalPC()||!data.voiceSettings)return '';
  return `<section class="relay-speech" id="${where}Speaker" aria-label="Relay voice">
    ${where==='settings'?`<div class="split">
      <label class="speak-check"><input id="settingsSpoken" type="checkbox" aria-describedby="settingsSpeakHint">Spoken replies</label>
      ${voicePreview?'<button type="button" class="secondary mini" id="voicePreview" aria-pressed="false">Preview voice</button>':''}
    </div>`:''}
    <div class="reply-volume">
      <label for="${where}Volume">Reply volume</label>
      <input id="${where}Volume" type="range" min="0" max="100" step="1">
      <span id="${where}VolumeValue" aria-hidden="true"></span>
    </div>
    <div class="speech-choices">
      <label>Voice<select id="${where}Voice"></select></label>
      <label>Speaking speed<select id="${where}Speed"></select></label>
    </div>
    <p class="small" id="${where}SpeakHint"></p>
    <p id="${where}VoiceNotice" class="small" role="status"></p>
  </section>`;
}
function voiceNotice(message){
  if(liveDialog==='settings'&&$('settingsVoiceNotice'))$('settingsVoiceNotice').textContent=message;
  if(talkPanel?.get('talkVoiceNotice'))talkPanel.get('talkVoiceNotice').textContent=message;
}
function syncVoiceControls(){
  const prefs=personalPC()&&data.voiceSettings;
  function sync(where,get){
    const root=get(where+'Speaker');
    if(!root)return;
    root.hidden=!prefs;
    if(!prefs)return;
    const name=get(where+'Voice'),speed=get(where+'Speed'),spoken=get(where+'Spoken');
    const list=JSON.stringify([prefs.voices,prefs.speeds]);
    if(root.optionsKey!==list){
      root.optionsKey=list;
      name.innerHTML=prefs.voices.map(v=>`<option value="${esc(v.id)}">${esc(v.name)}${v.description?' · '+esc(v.description):''}</option>`).join('');
      speed.innerHTML=prefs.speeds.map(n=>`<option value="${esc(n)}">${esc(n)}×${n===1?' · Normal':''}</option>`).join('');
    }
    const visible=voiceSaving?.patch||prefs;
    name.value=visible.voice??prefs.voice;
    speed.value=String(visible.speed??prefs.speed);
    spoken.checked=(visible.spoken??prefs.spoken)!==false;
    if(where==='talk')get('talkOutput').textContent=spoken.checked?'Voice on':'Text only';
    name.disabled=speed.disabled=spoken.disabled=!!voiceSaving;
    name.onchange=()=>saveVoice({voice:name.value});
    speed.onchange=()=>saveVoice({speed:Number(speed.value)});
    spoken.onchange=()=>saveVoice({spoken:spoken.checked});
    const mic=voice.active||gameTalk?.active;
    if(where==='settings'&&voicePreview){
      const button=get('voicePreview');
      button.disabled=!!(mic||voiceSaving);
      button.onclick=()=>voicePreview.toggle(button);
    }
    get(where+'SpeakHint').textContent=where==='settings'&&mic
      ?'End the microphone session before previewing a voice.'
      :spoken.checked?'Try “Change your voice” or “Talk slower.”':'Text only. You can still speak to Relay.';
  }
  if(liveDialog==='settings')sync('settings',$);
  if(talkPanel)sync('talk',talkPanel.get);
  if(prefs)syncReplyVolume();
}
function receiveVoiceSettings(prefs){
  if(!personalPC()||!prefs)return;
  voiceVersion++;
  data.voiceSettings=prefs;
  gameTalk?.setSpoken?.(prefs.spoken!==false);
  syncVoiceControls();
}
async function saveVoice(patch){
  if(voiceSaving||!personalPC()||!data.voiceSettings)return;
  voicePreview?.stop();
  // Silence an in-progress reply right away. Only unmute on a confirmed save.
  if(patch.spoken===false)gameTalk?.setSpoken?.(false);
  const request=voiceSaving={patch,version:++voiceVersion,epoch:data.desktopEpoch};
  syncVoiceControls();
  voiceNotice('Saving…');
  try{
    const prefs=await api('voice_settings',patch);
    if(voiceVersion===request.version&&data?.desktopEpoch===request.epoch)receiveVoiceSettings(prefs);
    if(voiceSaving===request)voiceNotice('');
  }catch(error){
    if(voiceSaving===request){
      gameTalk?.setSpoken?.(data?.voiceSettings?.spoken!==false);
      voiceNotice(error.message);
    }
  }finally{
    if(voiceSaving===request){
      voiceSaving=null;
      syncVoiceControls();
    }
  }
}

// Talk opens independently of the current chat and never submits its draft.
// Only an explicit change on the panel can grant desktop actions.
let talkPanel=null,instantTalk=false;
function canStartTalk(){
  if(!gameTalk?.startSession||!data)return false;
  if(data.pc)return personalPC()&&data.talkSession===true&&!!data.desktopEpoch;
  return data.pairedTalk===true&&window.isSecureContext&&!!window.AudioWorkletNode&&!!window.AudioContext
    &&typeof navigator.mediaDevices?.getUserMedia==='function';
}
function showInstantTalk(){
  return data?.pc===true&&canStartTalk()&&(!desktopWindow||!$('prompt').value.trim());
}
function talkOption(){
  return canStartTalk()?`<button type="button" class="opt" data-do="talk">
    <span class="tile">${$('mic').innerHTML}</span>
    <span class="grow">Talk with Relay<small>${data.pc?'Start listening now. Ask questions or allow desktop actions.':'Start a foreground microphone conversation.'}</small></span>
    ${I('ChevronRight')}</button>`:'';
}
function publicHTTPS(url){
  if(typeof url!=='string'||url.length>1200||/[\s\\<>"\x00-\x1f\x7f]/.test(url))return;
  // The authority must be the public hostname alone, without credentials or a port.
  const authority=/^https:\/\/([^/?#]+)/i.exec(url)?.[1].toLowerCase();
  if(!authority)return;
  let parsed;
  try{parsed=new URL(url)}catch{return}
  const host=parsed.hostname;
  if(parsed.protocol!=='https:'||authority!==host||
    !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(host)||
    /\.(?:local|localhost|lan|internal|home|corp|intranet|localdomain|ts\.net|onion|arpa|private|nip\.io|sslip\.io|localtest\.me|test|invalid|example)$/.test(host))return;
  return parsed;
}
function webExcerpt({kind,excerpt,accessed}){
  const label=kind==='page'?'Page excerpt':kind==='preview'?'Search preview':'';
  if(!label||typeof excerpt!=='string'||!excerpt.trim())return '';
  const date=typeof accessed==='string'&&/^\d{4}-\d\d-\d\d$/.test(accessed)
    ?` <small>· Accessed ${accessed} UTC</small>`:'';
  // Keep publisher markup, links and instructions inert in both Chat and Talk.
  return `<details><summary>${label}${date}</summary><p dir="auto">${esc(Array.from(excerpt).slice(0,kind==='page'?5200:1250).join(''))}</p></details>`;
}
// Only structured results from Relay become links. Keep prose (including
// any markdown or URLs supplied by the model) as text.
function webResult(answer,sources){
  if(!Array.isArray(sources)||!sources.length)return {answer,links:''};
  const rows=[],references=[];
  for(const [index,item] of sources.slice(0,5).entries()){
    const {title,url}=item||{};
    const parsed=publicHTTPS(url);
    if(!parsed||typeof title!=='string'||!title.trim()||Array.from(title).length>300)continue;
    references.push(`[${index+1}] ${title} — ${url}`);
    rows.push(`<li><a href="${esc(parsed.href)}" target="_blank" rel="noopener noreferrer">
      <b>[${index+1}]</b> <bdi>${esc(title)}</bdi> <small>${esc(parsed.hostname)} ↗</small></a>${webExcerpt(item)}</li>`);
  }
  // Keep the stored and copied answer intact. Hide only the exact duplicate
  // bibliography appended by the server, and only if every link rendered.
  if(rows.length===sources.length&&answer){
    for(const marker of ['\n\nSearch sources\n','\n\n## Search sources\n']){
      const tail=marker+references.join('\n');
      if(answer.endsWith(tail)){answer=answer.slice(0,-tail.length);break}
    }
  }
  return {answer,links:rows.length?`<ul class="web-sources" aria-label="Search sources">${rows.join('')}</ul>`:''};
}
function talkResult({topic,output,sources}){
  const chat=typeof topic==='string'&&topic?btn('chat','Open chat','MessageSquare','secondary mini',topic):'';
  const file=typeof output==='string'&&output?btn('download','Download '+output,'Download','secondary mini',output):'';
  return webResult('',sources).links+(chat||file?`<div class="talk-actions">${chat}${file}</div>`:'');
}
function attachedFrame(){
  return files.length===1&&frameImage(files[0])?files[0]:'';
}
function frameChanged(generate=false){
  generateFrame=generate;
  if(!talkPanel?.video||!autoComfy())return;
  Object.assign(talkPanel.video,{frame:attachedFrame(),generateFrame});
  syncTalkVideo(talkPanel);
}
function syncTalkVideo(panel){
  if(!panel.video||!autoComfy())return;
  const video=panel.video;
  const picker=panel.get('talkFrame');
  const options=frameOptions(video.frame,video.latest,video.generateFrame,true);
  if(panel.frameOptions!==options){
    picker.innerHTML=options;
    panel.frameOptions=options;
  }
  panel.get('talkSeconds').value=String(video.videoSeconds||'');
  const label=video.frame||(video.generateFrame?'Generate first frame':video.latest.problem||video.latest.name);
  panel.get('talkVideoLabel').textContent=['Video',video.videoSeconds&&video.videoSeconds+' seconds',label].filter(Boolean).join(' · ');
}
function setupTalkVideo(panel){
  if(!autoComfy())return;
  // Pin the starting chat as an image source. Navigating to a result or
  // changing this panel's controls never edits another chat's draft.
  const video=panel.video={
    topic:view==='chat'?current:'',latest:recentFrame(),frame:attachedFrame(),
    generateFrame:videoRender()&&option==='auto-animate'&&generateFrame&&!files.length,
    videoSeconds:videoRender()&&videoSeconds!==1?videoSeconds:0
  };
  const frame=panel.get('talkFrame'),duration=panel.get('talkSeconds');
  frame.onchange=()=>{
    if(talkPanel!==panel||!autoComfy())return;
    const name=frame.value;
    if(name&&name!==':chat'&&name!==video.frame&&!data.files.some(f=>f.name===name&&frameImage(name)))return;
    video.frame=name===':chat'?'':name;
    video.generateFrame=name==='';
    syncTalkVideo(panel);
  };
  duration.onchange=()=>{
    if(talkPanel!==panel||!autoComfy()||!['','5','10'].includes(duration.value))return;
    video.videoSeconds=Number(duration.value);
    syncTalkVideo(panel);
  };
  syncTalkVideo(panel);
  const sent={topic:'',frame:'',generateFrame:false,videoSeconds:0};
  return ()=>{
    const changes={};
    if(talkPanel===panel&&autoComfy())for(const key of Object.keys(sent)){
      if(video[key]!==sent[key])changes[key]=sent[key]=video[key];
    }
    return changes;
  };
}
const talkPauseKey='relay.talkPauseSeconds';
function talkPauseSeconds(){
  const value=Number(preference(talkPauseKey));
  return [1,2,3,5].includes(value)?value:2;
}
// Keep one panel and microphone when moving between Relay and a supported
// browser's picture-in-picture window. No transcript is copied into storage.
function mountTalk(){
  let canPin=data.pc&&!!window.documentPictureInPicture?.requestWindow;
  const canOpen=data.pc&&typeof window.open==='function';
  const popTitle=()=>canPin?'Keep Talk above other windows':'Move Talk to a separate window';
  const node=document.createElement('section');
  node.id='talkWidget';
  node.setAttribute('aria-label','Talk with Relay');
  node.innerHTML=`
    <div class="talk-head">
      <div class="talk-drag" id="talkGrip" tabindex="0" role="group" aria-label="Move Talk with Relay using arrow keys" title="Drag or use arrow keys to move">
        <span id="talkIcon" aria-hidden="true">${$('mic').innerHTML}</span>
        <div class="grow"><small id="talkLabel">Talk with Relay</small>
          <strong id="talkPhase" role="status">Connecting…</strong></div>
      </div>
      <button type="button" id="talkPause" class="icon" title="Pause microphone and speech. Tasks continue." aria-label="Pause microphone and speech" disabled>${I('Pause')}</button>
      ${data.pc?'':'<button type="button" id="talkInterrupt" class="icon" title="Interrupt reply" aria-label="Interrupt reply" disabled>'+I('CircleStop')+'</button>'}
      <button type="button" id="talkFold" class="icon" title="Hide captions" aria-label="Hide captions" aria-expanded="true" aria-controls="talkBody">${I('MessageSquare')}</button>
      ${canPin||canOpen?'<button type="button" id="talkPop" title="'+popTitle()+'">Pop out</button>':''}
      <button type="button" id="talkOptions" class="icon" title="Talk settings" aria-label="Talk settings" aria-expanded="false" aria-controls="talkSettings">${I('Settings')}</button>
      <button type="button" class="icon" data-do="endTalk" id="talkEnd" title="End conversation (Esc)" aria-label="End conversation">${I('X')}</button>
    </div>
    <p class="small" id="talkNotice">Allow microphone access if asked.</p>
    <p id="talkTask" role="status" hidden></p>
    <div id="talkSettings" hidden>
      <div class="split">
        ${(data.voiceSettings||!data.pc)?'<label class="speak-check" title="Speak replies"><input id="talkSpoken" type="checkbox" aria-label="Spoken replies"><span id="talkOutput">Voice on</span></label>':'<strong>Talk settings</strong>'}
      </div>
      <label class="talk-delay">Wait for silence
        <select id="talkDelay" disabled>
          <option value="1">1 second</option><option value="2">2 seconds</option>
          <option value="3">3 seconds</option><option value="5">5 seconds</option>
        </select>
      </label>
      ${voiceControls('talk')}
      ${autoComfy()?`<details class="talk-video">
        <summary id="talkVideoLabel">Video</summary>
        <label class="render-frame">First frame<select id="talkFrame"></select></label>
        ${videoLength('talkSeconds',0)}
        <p class="small">Choose a saved image here or paste one into the message box. Changes apply to your next spoken request.</p>
      </details>`:''}
      <div class="talk-access" ${data.pc?'':'hidden'}>
        <label><input type="checkbox" id="talkDesktop" disabled aria-describedby="talkScope">Allow desktop actions for this conversation</label>
        <p class="small" id="talkScope">Relay can see and control every window until you turn this off or end Talk.</p>
        <p class="small" id="talkIdeas" hidden>Clicks and typing can stop a live task. Say “Open Firefox” or “On my desktop, search Google for hiking trails.”</p>
      </div>
      <p class="small">${data.pc?'The mic stays on in the background. Pause silences the mic and replies while tasks continue. Press <kbd>Esc</kbd> to end, or say “stop” while listening.':
        'Talk ends when Relay is hidden or disconnected. Pause silences the microphone and replies. Use Interrupt reply or say “stop” while listening.'}</p>
      <details><summary>${autoRoute()?'Search, downloads and privacy':'Privacy'}</summary>
        <p class="small" id="talkTools">People nearby can give commands and hear replies. ${autoRoute()?'Try “Search the web for lunar eclipses.” '+esc(toolNotes())+' ':''}Task requests and results are saved in chat.</p>
      </details>
    </div>
    <div id="talkBody">
      <div id="talkTurns" tabindex="0" role="log" aria-label="Recent conversation"></div>
    </div>`;
  $('talkDock').appendChild(node);
  const panel=talkPanel={node,desktop:false,get:id=>(panel.pip?.document||document).getElementById(id)};
  const grip=$('talkGrip'),fold=$('talkFold'),body=$('talkBody'),pop=$('talkPop');
  const options=$('talkOptions'),settings=$('talkSettings');
  const pause=$('talkPause'),delay=$('talkDelay');
  delay.value=String(talkPauseSeconds());
  delay.onchange=()=>{
    if(panel!==talkPanel||delay.disabled)return;
    if(gameTalk.setPauseSeconds(Number(delay.value)))preference(talkPauseKey,delay.value);
    else delay.value=String(talkPauseSeconds());
  };
  pause.onclick=()=>{
    if(panel!==talkPanel||pause.disabled)return;
    const next=!panel.paused;
    if(!gameTalk.setPaused(next))return;
    panel.paused=next;
    pause.innerHTML=I(next?'Play':'Pause');
    const label=(next?'Resume':'Pause')+' microphone and speech';
    pause.setAttribute('aria-label',label);
    pause.title=next?label:label+'. Tasks continue.';
  };
  let drag=null;
  function place(left,top){
    if(panel.pip||panel!==talkPanel)return;
    const rect=node.getBoundingClientRect(),margin=8;
    const x=Math.max(margin,Math.min(left??rect.left,window.innerWidth-rect.width-margin));
    const y=Math.max(margin,Math.min(top??rect.top,window.innerHeight-rect.height-margin));
    node.classList.add('talk-positioned');
    node.style.left=Math.round(x)+'px';
    node.style.top=Math.round(y)+'px';
    node.style.right='auto';
  }
  const fit=()=>{if(node.style.left)place()};
  grip.onpointerdown=e=>{
    if(e.button!==0||panel.pip||drag)return;
    const rect=node.getBoundingClientRect();
    grip.setPointerCapture(e.pointerId);
    drag={id:e.pointerId,x:e.clientX-rect.left,y:e.clientY-rect.top};
  };
  grip.onpointermove=e=>{
    if(drag?.id===e.pointerId)place(e.clientX-drag.x,e.clientY-drag.y);
  };
  grip.onpointercancel=grip.onlostpointercapture=grip.onpointerup=()=>{drag=null};
  grip.onkeydown=e=>{
    const direction={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if(!direction||panel.pip)return;
    e.preventDefault();
    const rect=node.getBoundingClientRect(),step=e.shiftKey?48:12;
    place(rect.left+step*direction[0],rect.top+step*direction[1]);
  };
  panel.fold=collapsed=>{
    body.hidden=collapsed;
    fold.setAttribute('aria-expanded',String(!collapsed));
    fold.title=collapsed?'Show captions':'Hide captions';
    fold.setAttribute('aria-label',fold.title);
    if(!panel.pip)fit();
  };
  function showSettings(visible){
    options.setAttribute('aria-expanded',String(visible));
    settings.hidden=!visible;
    if(!panel.pip)fit();
  }
  showSettings(false);
  options.onclick=()=>showSettings(settings.hidden);
  fold.onclick=()=>{
    if(!settings.hidden){showSettings(false);panel.fold(false)}
    else panel.fold(!body.hidden);
  };
  $('talkEnd').onclick=()=>releaseTalk();
  const observer=typeof ResizeObserver==='function'?new ResizeObserver(fit):null;
  observer?.observe(node);
  window.addEventListener('resize',fit);
  panel.cleanup=()=>{
    observer?.disconnect();
    window.removeEventListener?.('resize',fit);
    node.remove();
    panel.pip?.close();
  };
  function dock(){
    const previous=panel.pip;
    panel.pip=null;
    $('talkDock').appendChild(node);
    node.classList.remove('popped','talk-positioned');
    node.style.left=node.style.top=node.style.right='';
    pop.textContent='Pop out';
    pop.title=popTitle();
    showSettings(false);
    grip.tabIndex=0;
    previous.close();
    fit();
    pop.focus();
  }
  // The popped-out log lives in another document. Forward its two buttons
  // to the same handlers as the main page, leaving links to the browser.
  $('talkTurns').onclick=event=>{
    if(!panel.pip||panel!==talkPanel)return;
    const action=event.target.closest('button[data-do]')?.dataset.do;
    if(action!=='chat'&&action!=='download')return;
    event.stopPropagation();
    if(action==='chat'){
      dock();
      window.focus();
    }
    return handleActionClick(event);
  };
  if(pop)pop.onclick=async()=>{
    if(panel!==talkPanel||pop.disabled)return;
    if(panel.pip)return dock();
    pop.disabled=true;
    let pip;
    try{
      if(canPin){
        try{
          pip=await window.documentPictureInPicture.requestWindow({width:336,height:218});
        }catch(error){
          if(!canOpen)throw error;
          // A rejected request can consume the original click. Give window.open
          // a fresh click so the browser can allow the ordinary popup.
          if(panel===talkPanel){
            canPin=false;
            pop.title=popTitle();
            notify('Always-on-top is unavailable. Click Pop out again for a separate window.');
          }
          return;
        }
      }else{
        // A same-origin blank window lets Firefox move the existing node,
        // without starting a second chat, task or microphone stream.
        pip=window.open('about:blank','_blank','popup,width=336,height=218,resizable=yes');
        if(!pip||pip.closed){
          notify('Allow pop-ups for Relay in this browser, then click Pop out again.');
          return;
        }
        pip.opener=null;
      }
      if(panel!==talkPanel)return pip.close();
      const doc=pip.document;
      doc.title='Talk with Relay';
      doc.documentElement.lang='en';
      doc.documentElement.className=document.documentElement.className;
      Object.assign(doc.documentElement.dataset,document.documentElement.dataset);
      for(const href of ['/style.css','/desktop.css','/appearance.css']){
        const link=doc.createElement('link');
        link.rel='stylesheet';
        link.href=new URL(href,location.href).href;
        doc.head.append(link);
      }
      pip.addEventListener('pagehide',()=>{
        if(panel===talkPanel&&panel.pip===pip)releaseTalk();
      });
      pip.addEventListener('keydown',e=>{
        if(e.key==='Escape'&&panel===talkPanel&&panel.pip===pip)releaseTalk();
      });
      doc.body.append(node);
      panel.pip=pip;
      grip.tabIndex=-1;
      node.classList.add('popped');
      pop.textContent='Dock';
      pop.title='Return to Relay';
      showSettings(false);
    }catch{
      pip?.close();
      if(panel===talkPanel)notify('Could not pop out. You can still drag the conversation inside Relay.');
    }finally{
      pop.disabled=false;
      if(panel===talkPanel&&panel.pip)pop.focus();
    }
  };
  syncVoiceControls();
  return panel;
}
function releaseTalk(){
  if(!talkPanel)return;
  const panel=talkPanel;
  talkPanel=null;
  gameTalk.stop();
  panel.cleanup();
  syncVoiceControls();
}
async function startTalk(){
  if(!canStartTalk()||busy||changingProject)return;
  if(talkPanel){
    closePop();
    setSidebarOverlay(false);
    talkPanel.fold(false);
    talkPanel.pip?.focus();
    return;
  }
  if(voice.active||gameTalk.active)throw Error('Finish the current recording or voice conversation first.');
  setSidebarOverlay(false);
  closePop();
  const panel=mountTalk();
  const videoChanges=setupTalkVideo(panel);
  const access=$('talkDesktop'),log=$('talkTurns'),paired=!data.pc;
  const speak=$('talkSpoken'),interrupt=$('talkInterrupt');
  if(paired&&speak){
    speak.checked=true;
    speak.onchange=()=>{
      gameTalk.setSpoken(speak.checked);
      $('talkOutput').textContent=speak.checked?'Voice on':'Text only';
    };
  }
  if(interrupt)interrupt.onclick=()=>gameTalk.interruptTalk();
  let started=false;
  access.checked=false;
  access.disabled=true;
  const currentPanel=()=>talkPanel===panel;
  const phases={waiting:'Connecting…',listening:'Listening',paused:'Paused',transcribing:'Transcribing…',thinking:'Thinking…',speaking:'Speaking',rearming:'Finishing reply…'};
  function update(event){
    if(!currentPanel())return;
    const $=panel.get;
    if(event.voiceSettings)receiveVoiceSettings(event.voiceSettings);
    if(typeof event.voicing==='boolean'||event.status==='paused'||event.desktop===false)
      $('talkIcon').setAttribute('data-voicing',String(event.voicing===true));
    if(phases[event.status]){
      $('talkPhase').textContent=phases[event.status];
      $('talkIcon').setAttribute('data-state',event.status);
    }
    if(event.status||event.message){
      const note=event.message||'';
      // The status line already covers normal transitions.
      $('talkNotice').textContent=note;
      $('talkNotice').hidden=!note||['Connecting to Relay…','Transcribing on this PC…','Microphone and speech paused.','Wait for Listening before speaking.'].includes(note);
    }
    if(event.user||event.reply){
      // Append in place so follow-ups leave existing links and focus intact.
      if(!started){log.replaceChildren();started=true}
      const label=event.user?'You':'Relay';
      log.insertAdjacentHTML('beforeend',`<div class="talk-caption ${event.user?'from-user':'from-relay'}"><p><strong>${label}</strong>${esc(event.user||event.reply)}</p>${event.reply?talkResult(event):''}</div>`);
      if(log.childElementCount>8)log.firstElementChild.remove();
      // Start a long result at the answer, above its list of sources.
      if(!log.matches(':focus-within'))log.scrollTop=log.lastElementChild.offsetTop;
      if(panel.video&&event.output&&frameImage(event.output)){
        panel.video.latest={name:event.output};
        syncTalkVideo(panel);
      }
    }
    if(event.state){
      const stage=event.paused?'Paused · Say “resume” to continue.':event.state==='listening'?'':event.stage||'Working…';
      if($('talkTask').textContent!==stage)$('talkTask').textContent=stage;
      $('talkTask').hidden=!stage;
    }
    if(typeof event.desktop==='boolean'){
      panel.desktop=access.checked=event.desktop;
      $('talkLabel').textContent=panel.desktop?'Desktop allowed':'Talk with Relay';
      $('talkIdeas').hidden=!panel.desktop;
    }
  }
  function finish(reason){
    if(!currentPanel())return;
    releaseTalk();
    if(reason)notify(reason);
    tick(0);
  }
  access.onchange=async()=>{
    if(!currentPanel()||access.disabled)return;
    const enable=access.checked;
    access.checked=panel.desktop;
    access.disabled=true;
    try{update(await gameTalk.setDesktop(enable))}
    catch(error){if(currentPanel())notify(error.message)}
    finally{if(currentPanel())access.disabled=false}
  };
  try{
    await gameTalk.startSession({desktop:false,paired,spoken:data.voiceSettings?.spoken!==false,
      pauseSeconds:talkPauseSeconds(),onUpdate:update,onEnd:finish,videoChanges});
    if(currentPanel()){
      access.disabled=paired;
      panel.get('talkDelay').disabled=panel.get('talkPause').disabled=false;
      if(interrupt)interrupt.disabled=false;
    }
  }catch(error){
    if(currentPanel()){
      releaseTalk();
      notify(error.message);
    }
  }
}

// With a typed task, microphone opt-in remains scoped to just that job.
function canTalk(){
  return !!gameTalk&&data?.pc===true&&data.desktopTalk===true&&!!data.desktopEpoch&&
    !data.offline&&!namedProject()&&location.hostname==='127.0.0.1';
}
const gameTalkOnly=()=>!!gameTalk&&liveAvailable()&&data.desktopTalk===undefined&&data.liveGameVoice===true;
const talkHelp='Ask “What are you doing?” or “What’s next?” Say “pause”, “resume” or “stop”.';
function talkComposer(){
  instantTalk=showInstantTalk();
  if(instantTalk){
    if(desktopWindow)delete desktopWindow.talk;
    $('chips').insertAdjacentHTML('beforeend',`<button type="button" data-do="talk" class="chip" ${busy?'disabled':''}>${$('mic').innerHTML}Talk with Relay</button>`);
    return;
  }
  if(!desktopWindow||!canTalk())return;
  const enabled=desktopWindow.talk===true;
  const game=mode==='live'&&desktopWindow.gameOffer==='offer';
  const hint=enabled
    ?'Your mic stays on for this task, even in the background. People nearby can give commands and hear spoken replies.'
    :'Ask questions and hear replies while Relay works. Speech stays on this PC.';
  $('chips').insertAdjacentHTML('beforeend',`<div class="live-options">
    <div class="live-switch"><button type="button" data-do="desktopTalk" aria-pressed="${enabled}" ${busy?'disabled':''}>
      ${$('mic').innerHTML}Talk with Relay · ${enabled?'On':'Off'}</button></div>
    <p class="small">${hint}${game?' Keep the full 2048 board visible in a separate Firefox window. You can also say “up”, “down”, “left” or “right”.':''}</p>
  </div>`);
}
function gameOffer(value=$('prompt').value){
  if(mode!=='live'||desktopWindow?.liveKind!=='act'||!(canTalk()||gameTalkOnly()))return '';
  const prompt=value.trim().replace(/\s+/g,' ');
  if(!prompt)return 'hint';
  const play=/^(?:please )?(?:(?:open|start|launch|switch to) (?:mozilla )?firefox(?:,? (?:and |then |and then )?|[.:] ))?play (?:the (?:game )?)?2048(?: (?:in|on) (?:mozilla )?firefox)?(?: (?:automatically|on (?:your|its) own|by yourself|for me))?(?: (?:until|till) (?:the )?(?:(?:game|it) (?:is )?over|you (?:lose|win)|no moves (?:remain|are left)))?[.!]?$/i;
  return play.test(prompt)?'offer':/\b2048\b/.test(prompt)?'hint':'';
}
const gameCommands='Say “pause”, “resume”, “stop”, “status”, “why”, “up”, “down”, “left” or “right”.';
function liveComposer(){
  const acting=desktopWindow?.liveKind==='act',entire=entireDesktop(desktopWindow);
  const kind=(value,icon,label)=>`<button type="button" data-do="liveKind" data-id="${value}"
    aria-pressed="${desktopWindow.liveKind===value}" ${busy?'disabled':''}>${I(icon)}${label}</button>`;
  $('startLive').textContent=!desktopWindow?'Choose access':acting?'Start control':'Start guide';
  $('startLive').disabled=busy||isUploading||!liveAvailable();
  $('prompt').placeholder=entire?(acting?'Say or type what to do across apps…':'Say or type what to find on your desktop…'):
    acting?'Say or type what to do in this window…':'Say or type what to find in this window…';
  $('below').textContent='Mouse movement is fine. Click, scroll, type or press '+desktopStopKey+' to stop.';
  if(!desktopWindow)return;
  desktopWindow.gameOffer=gameOffer();
  if(desktopWindow.gameOffer!=='offer')desktopWindow.gameTalk=false;
  $('chips').insertAdjacentHTML('beforeend',`<div class="live-options">
    <div class="live-switch" role="group" aria-label="Live Desktop task">
      ${kind('guide','Eye','Guide me')}${kind('act','Play','Act for me')}
    </div>
    <p role="status" class="small${acting?' live-warning':''}">${entire?(acting?
      'The model sees all visible apps. Relay can open, restore and switch apps, click and type without asking for this task. Mistakes can submit forms or change files.':
      'The model sees all visible apps for one task. Relay only points or answers. You do the clicking and typing.'):acting?
      'Relay can click and type without asking for this task. Mistakes can submit forms or change files.':
      'Relay can read the window and point to a control. You do the clicking and typing.'}</p>
  </div>`);
  // Keep the earlier game-only controls for a server without desktop talk.
  if(!gameTalkOnly())return;
  if(desktopWindow.gameOffer==='hint')
    $('chips').insertAdjacentHTML('beforeend','<p class="small">For optional voice controls, try “Play 2048 in Firefox until game over”.</p>');
  if(desktopWindow.gameOffer==='offer')$('chips').insertAdjacentHTML('beforeend',`<div class="live-options">
    <p class="small">Have the full board visible in a separate Firefox window. Relay uses the arrow keys until a win or game over.</p>
    <div class="live-switch"><button type="button" data-do="gameTalk" aria-pressed="${!!desktopWindow.gameTalk}" ${busy?'disabled':''}>
      ${$('mic').innerHTML}2048 voice controls · ${desktopWindow.gameTalk?'On':'Off'}</button></div>
    <p class="small">${desktopWindow.gameTalk?'Start control turns on the mic, even in the background, for this game only. '+gameCommands:
      'Optional. Control this game with your voice while Firefox is active. Speech stays on this PC.'}</p>
  </div>`);
}
// Attachments occupy the first free shot. Removing a file clears all references
// to it without moving the remaining shots or replacing a repeated selection.
function syncMovieFiles(){
  const images=files.filter(frameImage),tracks=files.filter(soundtrack);
  shotFrames=shotFrames.map(name=>images.includes(name)?name:'');
  if(tracks.length>1||images.length>shotFrames.length||images.length+tracks.length!==files.length)return movieFileHint;
  for(const image of images){
    if(shotFrames.includes(image))continue;
    const empty=shotFrames.indexOf('');
    if(empty===-1)return 'All six shots have a starting image. Remove an attachment or change a shot first.';
    shotFrames[empty]=image;
  }
  return '';
}
function finishedMovie(job){
  return job.mode==='comfy'&&job.option==='auto-movie'&&job.state==='done'&&!job.branched&&
    /^[a-f0-9]{24}$/.test(job.id)&&job.output==='Relay-render-'+job.id+'.mp4';
}
function finishedMusic(job){
  return job.mode==='music'&&job.state==='done'&&!job.branched&&!job.removedMedia&&
    /^[a-f0-9]{24}$/.test(job.id)&&job.output==='Relay-music-'+job.id+'.wav';
}
function finishedMasteredAudio(job){
  return job.state==='done'&&!job.branched&&!job.removedMedia&&
    /^Relay-mastered(?: \(\d+\))?\.wav$/i.test(job.output);
}
function canCopyStoryboard(job){
  return personalPC()&&finishedMovie(job)&&typeof job.storyboard==='string'&&!!job.storyboard.trim();
}
function previousMovie(){
  if(!movieRender()||view!=='chat'||!current)return '';
  for(let i=topicData.length-1;i>=0;i--){
    const row=topicData[i];
    if(row.topic===current&&!row.removedMedia&&finishedMovie(row))
      return (savedQuality(row.movieQuality)??'')===movieQuality?row.id:'';
  }
  return '';
}
function musicNotice(movie=false){
  const ready=data.aceMusic===true;
  const intro=movie?'A new instrumental for this clip':'Local music generation';
  return `<p class="small music-notice">${intro} with ${aceLink} ·
    <a href="https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE" target="_blank" rel="noopener noreferrer">Model terms</a><br>
    ${ready?'ACE Music also saves prompts and tracks in its local library.':
      aceSetup+' <a href="https://github.com/ACE-Music/ACE-Music-V1-Flash#install" target="_blank" rel="noopener noreferrer">Setup guide</a>'}</p>`;
}
function musicOptions(){
  $('chips').insertAdjacentHTML('beforeend',`
    <div class="music-options">
      <label>Length in seconds<input type="number" id="musicSeconds" min="5" max="600" step="1" required
        aria-describedby="musicRange" ${busy?'disabled':''}></label>
      <small id="musicRange">5–600 seconds</small>
      <label>Lyrics (optional)<textarea id="musicLyrics" maxlength="6000" rows="2"
        placeholder="Leave blank for an instrumental" ${busy?'disabled':''}></textarea></label>
    </div>${musicNotice()}`);
  const length=$('musicSeconds'),lyrics=$('musicLyrics');
  length.value=musicSeconds;
  lyrics.value=musicLyrics;
  length.oninput=()=>{if(!busy&&mode==='music'&&length===$('musicSeconds'))musicSeconds=length.value};
  lyrics.oninput=()=>{if(!busy&&mode==='music'&&lyrics===$('musicLyrics'))musicLyrics=lyrics.value};
}
function movieOptions(){
  if(movieQuality===null)movieQuality=ltxInstalled()?'ltx':'';
  const previous=previousMovie();
  if(reuseMovie!==previous)reuseMovie='';
  const problem=syncMovieFiles();
  if(problem){
    $('chips').insertAdjacentHTML('beforeend','<p class="small live-warning">'+esc(problem)+'</p>');
    return;
  }
  const names=[...new Set([...data.files.filter(f=>!oversizedTrack(f)).map(f=>f.name),...files])];
  const track=files.find(soundtrack)||'';
  const ltx=movieQuality==='ltx';
  const scores=installedScores();
  const sound=scores.length?[['','Automatic score'],...scores.map(key=>[key,scoreLabels.get(key)]),['silent','Silent']]:[['','Silent']];
  sound.push(['narrated','Local narration + music'],['ace','ACE Music · New instrumental'],
    ['ace-narrated','ACE Music · New instrumental + local narration']);
  if(track)movieScore='';
  else if(movieScore===null)movieScore=installedNarrator()?'narrated':'';
  else if(!sound.some(([key])=>key===movieScore))movieScore=scores.length?'silent':'';
  if(!narratedScore(movieScore))movieVoice='';
  else if(!movieVoice)movieVoice=installedNarrator()||'qwen';
  const choicesFor=allowed=>names.filter(allowed).map(name=>[name,name]);
  const images=choicesFor(frameImage);
  const select=(id,label,selected,choices)=>`<label class="render-frame">${label}
    <select id="${id}" ${busy?'disabled':''}>
      ${choices.map(([value,text])=>
        `<option value="${esc(value)}" ${value===selected?'selected':''}>${esc(text)}</option>`).join('')}
    </select></label>`;
  $('chips').insertAdjacentHTML('beforeend',`
    ${select('renderMovieQuality','Video quality',movieQuality,[...movieQualities].map(([key,item])=>[key,item.label]))}
    <p class="small">${movieQualities.get(movieQuality).hint}</p>
    ${select('renderSoundtrack','Soundtrack',track||movieScore,[...sound,...choicesFor(soundtrack)])}
    ${aceScore(movieScore)?musicNotice(true):''}
    ${narratedScore(movieScore)?`
      ${select('renderMovieVoice','Narrator',movieVoice,[...movieVoices])}
      <p class="small">${aceScore(movieScore)?'Relay lowers the generated score under the narration.':scores.length?
      'Relay mixes the PC voice with an installed instrumental.':
      'No instrumental is installed, so you’ll hear the PC voice alone.'} Nothing is uploaded for audio.</p>`:''}
    <details id="movieShots" class="talk-video" ${moviePanelOpen?'open':''}>
      <summary>Shot references (${shotFrames.filter(Boolean).length}/6) and storyboard</summary>
      ${previous?`<label class="speak-check"><input type="checkbox" id="reuseMovie" ${reuseMovie?'checked':''} ${busy?'disabled':''}>
        Reuse matching shots from the previous movie in this chat</label>`:''}
      <p class="small">From a story, Relay creates starting images and carries a returning character forward from earlier footage. Choose an image to override a shot.</p>
      ${shotFrames.map((name,i)=>select('movieShot'+i,i===5?'Shot 6 (optional)':'Shot '+(i+1),name,
        [['',ltx?'Automatic starting image':'Use prompt'],...images])).join('')}
      <p class="small">To skip automatic planning and set the exact shot order, write one line per field. Use
        <code>Title: …</code>, <code>Premise: …</code> and <code>Shot 1: …</code> through <code>Shot 5: …</code>.</p>
      <p class="small">Add a <code>Shot 6: …</code> line for a montage. Shots 5 and 6 then play for 2.5 seconds each before the title. The clip stays 30 seconds long.</p>
    </details>`);
  const panel=$('movieShots');
  panel.ontoggle=()=>{if(panel===$('movieShots'))moviePanelOpen=panel.open};
  const quality=$('renderMovieQuality');
  quality.onchange=()=>{
    if(busy||!movieRender()||quality!==$('renderMovieQuality')||!movieQualities.has(quality.value))return;
    movieQuality=quality.value;
    moviePanelOpen=panel.open;
    saveDraft();renderComposer();$('renderMovieQuality')?.focus();
  };
  if(narratedScore(movieScore)){
    const narrator=$('renderMovieVoice');
    narrator.onchange=()=>{
      if(busy||!movieRender()||!narratedScore(movieScore)||narrator!==$('renderMovieVoice')||
        !movieVoices.has(narrator.value))return;
      movieVoice=narrator.value;
      saveDraft();
    };
  }
  if(previous){
    const reuse=$('reuseMovie');
    reuse.onchange=()=>{
      if(!busy&&reuse===$('reuseMovie')&&previous===previousMovie())reuseMovie=reuse.checked?previous:'';
    };
  }
  function bind(id,index){
    const picker=$(id);
    const audio=index===undefined;
    const allowed=audio?soundtrack:frameImage;
    picker.onchange=()=>{
      if(busy||!movieRender()||picker!==$(id))return;
      const choice=picker.value;
      const score=audio&&sound.some(([key])=>key===choice);
      const name=score?'':choice;
      if(name&&(!allowed(name)||!names.includes(name)))
        return notify('Choose a file from Relay Files.');
      if(audio)movieScore=score?choice:'';
      else shotFrames[index]=name;
      files=[...new Set([...shotFrames,audio?name:track].filter(Boolean))];
      moviePanelOpen=panel.open;
      frameChanged();saveDraft();renderComposer();$(id)?.focus();
    };
  }
  bind('renderSoundtrack');
  shotFrames.forEach((_,i)=>bind('movieShot'+i,i));
}
function renderOptions(){
  const custom=option&&!renderTypes.has(option);
  const choices=[...renderTypes].map(([key,label])=>`<button type="button" data-do="renderType" data-id="${key}"
    aria-pressed="${option===key}" ${busy?'disabled':''}>${label}</button>`).join('');
  $('chips').insertAdjacentHTML('beforeend',`<div class="render-choices" role="group" aria-label="ComfyUI creation type">
    ${choices}<button type="button" data-do="customWorkflow" aria-pressed="${!!custom}" aria-haspopup="dialog"
      ${busy?'disabled':''}>${esc(custom?option:'Custom workflow')}${I('ChevronDown')}</button></div>`);
  if(option==='auto-movie')return movieOptions();
  if(!videoRender())return;
  $('chips').insertAdjacentHTML('beforeend',videoLength('renderSeconds',videoSeconds,busy,true));
  const duration=$('renderSeconds');
  duration.onchange=()=>{
    if(busy||!videoRender()||duration!==$('renderSeconds')||!['','1','5','10'].includes(duration.value))return;
    videoSeconds=Number(duration.value);
    if(talkPanel?.video){
      talkPanel.video.videoSeconds=videoSeconds===1?0:videoSeconds;
      syncTalkVideo(talkPanel);
    }
  };
  if(option!=='auto-animate')return;
  if(files.length>1||files.some(f=>!frameImage(f))){
    $('chips').insertAdjacentHTML('beforeend','<p class="small live-warning">Keep one PNG, JPEG or WebP, or remove attachments to choose a first frame.</p>');
    return;
  }
  const latest=recentFrame();
  $('chips').insertAdjacentHTML('beforeend',`<label class="render-frame">First frame
    <select id="renderFrame" ${busy?'disabled':''}>${frameOptions(files[0],latest,generateFrame)}</select>
    </label>`);
  const picker=$('renderFrame');
  picker.onchange=()=>{
    if(busy||!autoComfy()||mode!=='comfy'||option!=='auto-animate'||picker!==$('renderFrame'))return;
    const name=picker.value;
    if(name&&name!==':chat'&&!data.files.some(f=>f.name===name&&frameImage(f.name)))return notify('Choose an image from Relay Files.');
    files=name&&name!==':chat'?[name]:[];
    frameChanged(name==='');
    saveDraft();renderComposer();focusPrompt();
  };
}
const quickToolPrompts=new Map([
  ['maker','Inspect this 3D print (.3mf or .gcode). Report the material, estimated print time and cost.'],
  ['svg','Convert the attached photo to SVG for 3D printing.'],
  ['stl','Convert the attached photo to STL for 3D printing.'],
  ['diagram','Make an architecture diagram: [Client -> Relay -> Local service]'],
  ['organize','Preview a cleanup of this folder: "[folder path]"'],
  ['health','Check system health.'],
  ['refine','Refine this prompt: [request]'],
  ['pdf','Extract the attached PDF as Markdown.'],
  ['video','Extract the video transcript from [video URL]'],
  ['api','Check the local API for LM Studio.'],
  ['mesh','Inspect the attached STL or 3MF mesh for holes and non-manifold edges.'],
  ['barcode','Make a QR code for [text or URL].']
]);
function filterQuickTools(){
  const query=$('quickSearch').value.trim().toLowerCase();
  let matches=0;
  for(const button of $('quickTools').querySelectorAll('button')){
    button.hidden=!button.textContent.toLowerCase().includes(query);
    if(!button.hidden)matches++;
  }
  $('quickEmpty').hidden=matches>0;
}
function openQuickTools(){
  const drawer=$('toolDrawer');
  if(!composing()||drawer.hidden||busy||isUploading||voice.active||$('dialog').open)return false;
  $('quickSearch').value='';
  filterQuickTools();
  drawer.open=true;
  $('quickSearch').focus();
  return true;
}
function fillQuickTool(id){
  const template=quickToolPrompts.get(id),drawer=$('toolDrawer');
  if(!template||drawer.hidden||busy||isUploading||voice.active)return;
  const field=$('prompt'),draft=field.value;
  const value=template+(draft?'\n\n'+draft:'');
  if(value.length>field.maxLength)return notify('Shorten your draft before adding a template.');
  if(mode!=='chat'||plainChat||capability)chooseMode('chat');
  field.value=value;
  field.dispatchEvent(new Event('input',{bubbles:true}));
  drawer.open=false;
  field.focus();
  const placeholder=/\[[^\]]+\]/.exec(template);
  field.setSelectionRange(placeholder?.index??template.length,
    placeholder?placeholder.index+placeholder[0].length:template.length);
  if(id==='maker')notify('Attach a .3mf or .gcode file, or quote its filename from Files.');
  if(id==='svg'||id==='stl'||id==='pdf')notify('Attach the source file before sending.');
}
$('quickSearch').addEventListener('input',filterQuickTools);
$('toolDrawer').addEventListener('toggle',()=>{
  if(!$('toolDrawer').open){
    $('quickSearch').value='';
    filterQuickTools();
  }
});
function renderComposer(){
  const desktop=desktopMode(),live=mode==='live';
  const screenShortcut=$('showScreen'),voiceShortcut=$('showVoice');
  if(screenShortcut)screenShortcut.hidden=!liveAvailable()||desktop||!!branchDraft;
  if(voiceShortcut)voiceShortcut.hidden=!canStartTalk();
  const named=namedProject();
  const drawer=$('toolDrawer');
  drawer.hidden=!personalPC()||desktop||live||!canUsePersonalTools();
  if(drawer.hidden)drawer.open=false;
  $('quickTools').disabled=busy||isUploading;
  $('mode').hidden=$('clock').hidden=named;
  if(named)$('pcAccess').hidden=$('chatAccess').hidden=true;
  $('shell').classList.toggle('desktop-mode',desktop);
  $('shell').classList.toggle('live-mode',live);
  $('shell').classList.toggle('music-mode',mode==='music');
  $('send').hidden=live;
  $('startLive').hidden=!live;
  $('mic').title=data.pc?'Dictate in English · hold Ctrl+Shift+Space in the prompt to talk':'Dictate in English · transcribed on your PC';
  const micUnavailable=!data.pc&&(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder!=='function');
  $('mic').hidden=micUnavailable;
  $('composerDictation').hidden=micUnavailable;
  if(voice.active) setComposerMinimized(false);
  sizeMobilePrompt();
  $('micFallback').hidden=!micUnavailable;
  const screenshot=$('captureScreen');
  if(screenshot){
    screenshot.hidden=desktop||mode==='music'||!!branchDraft;
    screenshot.disabled=busy||isUploading||!!screenCapture;
  }
  const automatic=canRoute();
  $('mode').innerHTML=automatic?I('Layers3')+'Auto':I(modes[mode][1])+modes[mode][0]+I('ChevronDown');
  $('mode').title=automatic?'Relay chooses tools for each request. Open Talk or choose a tool.':'Choose how Relay handles requests';
  $('chips').innerHTML=files.map((f,i)=>`<button class="chip${isImage(f)?' image-chip':''}" data-do="detach" data-id="${i}" title="Remove ${esc(f)}" aria-label="Remove attachment ${esc(f)}">${isImage(f)?imagePreview(f):I('Paperclip')}<span class="cut">${esc(f)}</span>${I('X')}</button>`+
    (cropper&&!named&&isImage(f)?btn('crop','Crop '+f,'Image','chip cut',f):'')).join('')+(due?btn('unschedule',when(due),'X','chip'):'')+(mode==='comfy'&&!autoComfy()?btn('comfy',option||'Choose workflow','Image','chip'):'');
  if(mode==='comfy'&&autoComfy())renderOptions();
  if(capability)$('chips').insertAdjacentHTML('afterbegin',
    btn('clearCapability',capabilities[capability].label,'X','chip capability-chip'));
  if(mode==='music'||mode==='comfy'&&automaticRender())$('chips').insertAdjacentHTML('afterbegin',
    btn('exitStudio','Exit studio mode','X','chip studio-exit'));
  if(mode==='music')musicOptions();
  $('chips').insertAdjacentHTML('beforeend',chatLinks.chips()+pcFiles.chips()+(assistantProfiles?.badge()||''));
  if(typeof ocrReading==='function')ocrReading();
  for(const name of ['mode','linkChats','pcAccess','chatAccess','clock'])$(name).disabled=!!branchDraft;
  if(branchDraft){
    const from=data.topics.find(t=>t.topic===branchDraft.topic)?.title||'earlier chat';
    $('chips').insertAdjacentHTML('beforeend',btn('detachBranch','Remove history · '+from,'X','chip cut'));
  }
  const style=data.replyStyle;
  if(data.pc&&style&&['chat','agent'].includes(mode)&&
      (style.profile!=='default'||[style.tone,style.length,style.style].some(v=>v!=='auto'))){
    $('chips').insertAdjacentHTML('beforeend',btn('ignoreStyle',ignoreStyle?'Using defaults · Undo':'Skip reply style once','SlidersHorizontal','chip'));
  }
  if(offerCalculation()){
    $('chips').insertAdjacentHTML('beforeend',btn('compareLog','Compare print log percentages','FileChartColumn','chip'));
  }
  if(offerWorkbook()){
    $('chips').insertAdjacentHTML('beforeend',btn('printLog','Calculate print log differences','FileSpreadsheet','chip'));
  }
  if(offerDocument()){
    $('chips').insertAdjacentHTML('beforeend',btn('saveDocument','Create and save a copy',modes[mode][1],'chip'));
  }
  if(desktop){
    if(desktopWindow&&desktopWindow.expires<=Date.now())desktopWindow=null;
    if(live&&(!liveAvailable()||desktopWindow?.epoch!==data.desktopEpoch))desktopWindow=null;
    if(!live||desktopWindow)$('chips').insertAdjacentHTML('beforeend',`<button class="chip desktop-chip" type="button" data-do="desktopPicker" aria-haspopup="dialog">
      ${I('Monitor')}<bdi class="cut">${esc(desktopWindow?.name||'Choose desktop access')}</bdi>${I('ChevronDown')}</button>`);
    if(desktopWindow&&data.pc&&!live){
      const enabled=hasDesktopAccess()||desktopWindow.armed===true;
      const label=entireDesktop(desktopWindow)?'Full access · Turn off':enabled?'Window access · Turn off':'Allow this window for this chat';
      $('chips').insertAdjacentHTML('beforeend',`<button type="button" class="chip desktop-toggle${enabled?' desktop-allowed':''}"
        data-do="desktopToggle" aria-pressed="${enabled}" ${busy?'disabled':''}>${I('ShieldCheck')}${label}</button>`);
    }
  }
  if(desktopAccess&&(!desktop||!hasDesktopAccess()))$('chips').insertAdjacentHTML('beforeend',desktopRevokeChip());
  showPreviews();
  $('below').textContent=mode==='comfy'?'Review the prompt before it runs.':pcFiles.auto?'Files save automatically in this chat.':mode==='agent'?'Review changes before they run.':(['docx','xlsx','pptx'].includes(mode)?'Review your draft before saving.':'');
  $('send').disabled=busy||isUploading||!!visiblePendingTurn()?.topic;
  if(offerWorkbook())$('below').textContent='Print logs with Part, Planned_g and Used_g can be saved as a verified copy.';
  if(data.pc&&['docx','pptx'].includes(mode)){
    $('below').textContent=offerDocument()?'Send drafts for review. Create and save writes a new copy in Relay Files.':'Send drafts for review.';
  }
  $('clock').classList.toggle('activebtn',!!due);
  if(named)$('below').textContent='Chat can read files you attach here. Choose Personal for PC tools.';
  if(branchDraft)$('below').textContent='New text-only Chat. Includes up to four earlier replies. No access carries over.';
  $('prompt').placeholder=mode==='agent'?'Describe a task for your PC…':mode==='chat'?'Ask Relay...':mode==='comfy'?'Describe the scene to render…':'Describe what to create…';
  if(automaticRender()){
    $('clock').disabled=true;
    $('linkChats').disabled=!chatLinks.ids().length;
    const movie=option==='auto-movie';
    const guidance=movie&&narratedScore(movieScore)?'Paste a story or screenplay. For a numbered storyboard, Relay narrates the premise. ':
      movie?'Paste a story or screenplay for five shots and a title card. Select Local narration + music for voice-over. '+
      (installedScores().length?'Automatic score uses the local library. You can also choose Silent or attach one WAV up to 8 MB. ':
        'You can also attach one WAV up to 8 MB. '):
      videoRender()?'For a single silent shot, describe one scene and one movement. ':'';
    $('below').textContent=guidance+(movie&&movieQuality==='ltx'?
      (ltxInstalled()?'':'Install the LTX-2.3 model files before sending. ')+
      'Relay starts ComfyUI on this PC. '+
      'To create missing starting images, Relay may download up to 36 GB of Wan models from Hugging Face.':downloadNote);
    $('prompt').placeholder=movie?'Describe the story for a 30-second cinematic clip…':
      option==='auto-image'?'Describe the image to create…':option==='auto-video'?
      'Describe the scene and camera movement…':files.length||(!generateFrame&&recentFrame().name)?'How should this image move?':'Describe the first frame and how it should move…';
  }
  if(mode==='music'){
    for(const id of ['clock','linkChats','pcAccess','chatAccess'])$(id).disabled=true;
    $('prompt').placeholder='Describe the genre, mood, instruments and tempo…';
    $('below').textContent='Relay saves a WAV in Files. Browser drafts keep only the description.';
  }
  if((mode==='music'||movieRender()&&aceScore(movieScore))&&data.aceMusic!==true)$('send').disabled=true;
  if(canRoute()){
    $('prompt').placeholder=matchMedia('(max-width:640px)').matches?'Ask Relay...':autoComfy()?'Ask a question, search the web, create a document, image or video…':'Ask a question, search the web or create a document…';
    $('below').textContent=[$('below').textContent,toolNotes()].filter(Boolean).join(' ');
  }else if(mode==='chat'&&autoRoute()&&pcFiles.request().targets.length){
    $('below').textContent=[$('below').textContent,'Chat will use the selected PC files. Detach them to enable automatic tools.'].filter(Boolean).join(' ');
  }else if(['chat','agent'].includes(mode)&&canUsePersonalTools()){
    $('below').textContent=[$('below').textContent,imageEditNote].filter(Boolean).join(' ');
  }
  if(live)liveComposer();
  else if(desktop){
    $('below').textContent=!desktopWindow?'Choose the entire desktop or a single window.':
      entireDesktop(desktopWindow)?(desktopWindow.remembered
        ?(desktopWindow.armed?'Full access will be saved when you send.':'Full access saved for this chat after restart.')
        :'Full access for this chat. Relay can open and switch apps.')+' Stop or '+desktopStopKey+' turns it off.':
      hasDesktopAccess()||desktopWindow.armed
        ?'This window only. Keep it active. Stop or '+desktopStopKey+' ends automatic control.'
        :'You review each step. '+desktopWarning;
    $('prompt').placeholder=desktopWindow&&!entireDesktop(desktopWindow)?'What should Relay do in this window?':'What should Relay do on your desktop?';
  }
  if(desktop)talkComposer();
  updatePromptSuggestion(true);
  const guidance=$('composeGuidance'),toggle=$('capabilitiesToggle');
  const collapsible=['new','chat','today'].includes(view)&&!branchDraft&&(!!capability||
    mode==='chat'&&!pcFiles.auto&&canUsePersonalTools());
  const below=$('below');
  if(capability)below.textContent=[capabilities[capability].hint,below.textContent].filter(Boolean).join(' ');
  if(collapsible)below.insertAdjacentHTML('afterbegin',`<div class="capability-pills">${capabilityButtons()}</div>`);
  if(!collapsible||toggle.hidden||capability)guidance.open=!collapsible||!!capability;
  toggle.hidden=!collapsible;
  guidance.hidden=!collapsible&&!below.textContent;
  renderSidebar()
}
function greetingText(){
  let hour=new Date().getHours(),greeting=hour<12?'Good morning':hour<18?'Good afternoon':'Good evening';
  return greeting+(data.pc&&data.displayName?', '+data.displayName:'')+'.';
}
function hero(){
  $('title').textContent='New chat';
  const starters=[['write','FileText','Research & write','Start a practical guide.'],
    ...(data.pc?[
      ...(liveAvailable()?[['screen','Monitor','See my screen & guide me','Choose a window for Relay to see.']]:[]),
      ['media','Image','Make an image, video, or song','Choose what you want to make.']]:[
      ['weather','Sun','Check the weather','Get a forecast for a city or ZIP code.'],
      ['photo','Image','Create a photo','Describe a new image to make on the PC.'],
      ['health','Cpu','Check PC health','Check that this device is connected to Relay.']]),
    ['sample','FileSpreadsheet','Check a sample file or 3D print','Try a bundled print log.']];
  const shortcuts=!data.pc?
    [['create','FileText','Create a document'],['analyze','FileChartColumn','Analyze a file']]:namedProject()?
    [['analyze','FileChartColumn','Analyze a file'],['memory','NotebookText','Review notes']]:
    [['create','FileText','Create a document'],['analyze','FileChartColumn','Analyze a file'],['pc','Monitor','Run a PC task'],
     ...(modeChoices().includes('comfy')?[['comfy','Layers3','Use ComfyUI']]:[]),
     ...(personalPC()?[['music','Play','Create music']]:[]),
     ...(connections?.coding?.()?[['connections','Code2','Code & Self-Improve','code']]:[])];
  $('page').innerHTML=`<section class="welcome wrapbox first-home"><header class="first-welcome"><h1 id="greeting">${esc(greetingText())}</h1>
    <p>Ask a question, attach a file, or try one of the ideas below.</p></header><div id="slot"></div>
    <div id="setup"></div><div class="starter-grid">${starters.map(([key,icon,title,hint])=>
      `<button type="button" data-do="starter" data-id="${key}" class="starter-card">${tile(icon,'blue')}<span><strong>${title}</strong><small>${hint}</small></span></button>`).join('')}</div>
    <div class="starter-footer">${btn('firstTour','What can Relay do?','CircleHelp','secondary mini')}
      ${btn('commandPalette','Find an action','Search','secondary mini')}</div>
    <details class="starter-more"><summary>More ways to start</summary>
      <div class="starter-grid">${shortcuts.map(([action,icon,label,id])=>btn(action,label,icon,'idea',id)).join('')}</div>
    </details></section>`;
  $('slot').replaceWith($('compose'));$('compose').hidden=false;renderComposer();renderSetup();
}
function renderSetup(){
  if(!$('setup'))return;
  if(automaticRender()||mode==='music'){$('setup').innerHTML='';return}
  const needsModel=!desktopMode()&&!data.model;
  const wizard=data.featureSetup?`<div class="setup">${I('Layers3')}<div class="grow"><strong>Set up Relay</strong><p>Start with Core Base or choose an optional pack.</p></div>${btn('featurePacks','Start setup','ArrowRight','primary')}</div>`:'';
  $('setup').innerHTML=wizard+((needsModel||online===false)?`<div class="setup">${I('Unplug')}<div class="grow"><strong>${needsModel?'Connect your local model':'Reconnect LM Studio'}</strong><p>${data.pc?'Start the server in LM Studio’s Developer tab, then choose your model.':'Choose a model in Settings on your PC.'}</p></div>${data.pc?btn('settingsAdvanced','Connect','ArrowRight','primary'):''}</div>`:'');
}
function screen(title,sub,action,content){
  $('title').textContent=title;
  const compact=view==='memory'||view==='recurrences';
  $('page').innerHTML=`<section class="wrapbox screen${compact?' compact-page '+view+'-page':''}"><div class="split section-head"><div><div class="page-heading"><h1>${title}</h1>${compact?'<span class="page-help"></span>':''}</div><p class="sub">${sub}</p></div>${action}</div>${content}</section>`;
  if(!compact)return;
  const page=$('page');
  const help=page.querySelector?.('.page-help');
  if(view==='memory'){
    help?.insertAdjacentHTML('beforeend',infoDisclosure('Memory help','Save preferences you want Relay to use. Keep passwords and sensitive details out of notes.'));
    page.querySelector?.('.space-memory > .hint')?.remove();
    const explanation=$('space-explain');
    if(explanation)explanation.textContent='Applies to new requests.';
  }else{
    help?.insertAdjacentHTML('beforeend',infoDisclosure('Schedules help','Keep Relay running in Personal. Signing out removes these schedules.'));
    page.querySelector?.('#recurrencePanel > .rec-head:first-child p.small')?.remove();
    for(const [id,label,tip] of [
      ['recText','Chat schedule limits','Each run starts a text-only chat without notes, files or tools.'],
      ['recCopy','Workbook schedule requirements','Use a CSV or XLSX with Part, Planned_g and Used_g. Relay verifies a separate copy with Extra_g.']
    ]){
      const note=page.querySelector?.('#'+id+' > p.small:not([id])');
      if(note)note.outerHTML=infoDisclosure(label,tip);
    }
  }
}
function infoDisclosure(label,content){
  return content?`<details class="info-disclosure"><summary aria-label="${esc(label)}" title="${esc(label)}">ⓘ</summary><div class="info-content">${content}</div></details>`:'';
}
function cachedHomeView(id,inputs,render){
  // Keep parsed DOM for repeat visits. Home remains the source of truth.
  const page=$('page'),key=JSON.stringify(inputs),cached=homeViews.get(id);
  if(cached?.node&&cached.key===key){
    if(page.firstChild!==cached.node)page.replaceChildren(cached.node);
    $('title').textContent=cached.title;
    return;
  }
  render();
  homeViews.set(id,{key,node:page.firstChild,title:$('title').textContent});
}
function tasks(){
  cachedHomeView('tasks',[data.items,filter,namedProject()],renderTasks);
}
function renderTasks(){
  const j=data.items.filter(j=>filter==='All'||(filter==='Review'&&j.state==='review')||(filter==='Active'&&active(j.state))||(filter==='Finished'&&!active(j.state)));
  let tabs=`<div class="tabs">${['All','Active','Review','Finished'].map(t=>btn('filter',t,'',filter===t?'active':'',t)).join('')}</div>`;
  let results=j.map(x=>`<button class="listrow" data-do="chat" data-id="${x.topic}">${tile(modes[x.mode][1])}<div class="grow"><p class="cut">${esc(x.prompt)}</p><small>${modes[x.mode][0]} · ${when(x.due)}</small></div>${badge(x)}${I('ChevronRight')}</button>`).join('');
  const named=namedProject();
  screen('Tasks',named?'Chat activity in this project.':'Chats and scheduled work run one at a time on your PC.',
    btn(named?'new':'pc',named?'New chat':'New task','Plus','primary'),tabs+(results?'<div class="list">'+results+'</div>':
      empty('ListChecks','No tasks here',named?'Start a chat to get started.':'Choose New task to get started.')));
}
function deletableFile(row){
  return data?.pc===true&&!namedProject()&&location.hostname==='127.0.0.1'&&
    typeof row?.mediaVersion==='string'&&!!row.mediaVersion.trim()&&typeof row.name==='string'&&
    !/^[.]|[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]/.test(row.name);
}
function fileRows(picking=false,rows=data.files){
  return rows.length?'<div class="list">'+rows.map(f=>`<div class="listrow"${!picking&&data?.workspace?.project==='owner'?` data-workspace-revision="${esc(f.workspaceRevision||'')}"`:''}>${isImage(f.name)?imagePreview(f.name):tile(/(csv|xlsx|tsv)$/i.test(f.name)?'FileSpreadsheet':soundtrack(f.name)?'Play':'FileText','blue')}<div class="grow"><p class="cut" title="${esc(f.name)}">${esc(f.name)}</p><small>${(f.size/1024).toFixed(1)} KB · ${when(f.ts)}</small></div>
    ${oversizedTrack(f)?'<small>Over 8 MB · Download only</small>':mini('use',files.includes(f.name)&&picking?'Check':'Plus','Attach '+f.name+' to chat',f.name,'',picking?files.includes(f.name):undefined)}
    ${!picking&&meshArtifact(f.name)?mini('inspectMesh','Layers3','Inspect 3D: '+f.name,f.name):''}
    ${!picking?mini('download','Download','Download '+f.name,f.name):''}
    ${!picking&&deletableFile(f)?mini('deleteMedia','Trash2','Delete '+f.name+' from Relay Files',f.name,'danger'):''}
    ${!picking&&namedProject()&&f.id?mini('removeFile','Trash2','Remove '+f.name+' from this project',f.id):''}</div>`).join('')+'</div>':
    empty('FolderClosed','No files yet',namedProject()?'Upload a file for use in this project.':'Upload a trusted file or save a draft from a chat.')
}
const galleryKinds=[
  ['images','Images','Image'],['video','Videos and movies','Video'],
  ['audio','Music and audio','Play'],['printing','Print Studio and meshes','Layers3'],
  ['office','Office exports','FileText']
];
let galleryCache=null,galleryRequest=0;
const galleryURLs=new Set();
function closeGallery(){
  galleryRequest++;
  for(const player of $('galleryGrid')?.querySelectorAll?.('audio,video')||[]){
    player.pause();
    player.removeAttribute('src');
    player.load();
  }
  for(const url of galleryURLs)URL.revokeObjectURL(url);
  galleryURLs.clear();
}
const validGalleryRevision=value=>typeof value==='string'&&/^[0-9a-f]{64}$/.test(value);
function galleryRows(items,personal){
  const groups=new Map(galleryKinds.map(([kind])=>[kind,[]]));
  for(const [index,item] of items.entries()){
    const group=groups.get(item.kind);
    if(!group)continue;
    const player=item.kind==='audio'||item.kind==='video';
    const revision=personal?item.downloadRevision:undefined;
    const media=item.kind==='images'&&(!personal||validGalleryRevision(revision))
      ?imagePreview(item.name,revision):I(galleryKinds.find(row=>row[0]===item.kind)[2]);
    const download=btn('galleryDownload','Download','Download','secondary mini',String(index));
    const remix=item.size>8*1024*1024&&item.kind!=='video'?'':btn('galleryRemix','Remix / Chain','ArrowRight','mini',String(index));
    group.push(`<article class="gallery-card"><div class="gallery-art">${media}</div>
      <div class="gallery-meta"><bdi class="cut" title="${esc(item.name)}">${esc(item.name)}</bdi>
      <small>${(item.size/1024).toFixed(0)} KB</small></div>
      ${player?`<div class="gallery-player">${btn('galleryPreview','Preview','Play','mini',String(index))}</div>`:''}
      <div class="gallery-actions">${download}${remix}</div></article>`);
  }
  return galleryKinds.flatMap(([kind,label])=>{
    const cards=groups.get(kind);
    return cards.length?[`<section aria-label="${label}"><h3>${label}</h3><div class="gallery-cards">${cards.join('')}</div></section>`]:[];
  }).join('')||'<p class="small">No media or exports saved in this project.</p>';
}
function drawGallery(snapshot){
  const switcher=btn('spacePicker','Switch project','ChevronDown','secondary mini');
  popup('Media gallery',`<div id="galleryGrid"><div class="split"><strong>${esc(snapshot.project.name)}</strong>${switcher}</div>${snapshot.html}</div>`,'mediaGallery');
  showPreviews();
}
const galleryIdentity=file=>JSON.stringify([file.id??null,file.name,file.size,file.ts]);
const galleryRevision=file=>JSON.stringify([galleryIdentity(file),file.mediaVersion??null]);
async function openGallery(){
  if(!data?.pc||!data.workspace)return;
  const scope=data.draftScope,revision=data.workspace.version,project=data.workspace.project;
  const displayed=new Map(data.files.map(file=>[galleryIdentity(file),galleryRevision(file)]));
  const inventory=JSON.stringify([...displayed.values()]);
  if(galleryCache?.scope===scope&&galleryCache.key===inventory&&Date.now()-galleryCache.at<15000)
    return drawGallery(galleryCache);
  popup('Media gallery','<p id="galleryGrid" role="status">Loading project media…</p>','mediaGallery');
  const seq=++galleryRequest;
  const snapshot=await api('media_gallery');
  if(seq!==galleryRequest||liveDialog!=='mediaGallery'||scope!==data.draftScope||
     snapshot.project.id!==project||snapshot.project.version!==revision)return;
  galleryCache={...snapshot,scope,key:inventory,displayed,at:Date.now(),html:galleryRows(snapshot.items,project==='owner')};
  drawGallery(galleryCache);
}
async function galleryAction(action,index,button){
  if(liveDialog!=='mediaGallery'||galleryCache?.scope!==data?.draftScope)return;
  const selected=galleryCache,item=selected.items[Number(index)],seq=galleryRequest,session=ticket;
  if(!item)return;
  const scope=selected.scope,identity=galleryIdentity(item),expected=selected.displayed.get(identity);
  const active=()=>ticket===session&&seq===galleryRequest&&selected===galleryCache&&liveDialog==='mediaGallery'&&
    scope===data?.draftScope&&selected.project.id===data?.workspace?.project&&selected.project.version===data?.workspace?.version;
  const changed=()=>{galleryCache=null;notify('This file changed or is unavailable. Reopen the gallery and select it again.')};
  const current=()=>{
    if(!active())return false;
    if(expected&&data.files.some(file=>galleryIdentity(file)===identity&&galleryRevision(file)===expected))return true;
    changed();return false;
  };
  const requireRevision=selected.project.id==='owner'&&(action!=='galleryRemix'||item.kind==='video');
  const revision=requireRevision?item.downloadRevision:undefined;
  if(!current())return;
  if(requireRevision&&!validGalleryRevision(revision))return changed();
  const fresh=await api('media_gallery');
  if(!current())return;
  if(fresh.project.id!==selected.project.id||fresh.project.version!==selected.project.version||
     !fresh.items.some(file=>galleryIdentity(file)===identity&&(!requireRevision||file.downloadRevision===revision)))
    return changed();
  const transfer=request=>request.catch(error=>{
    if(active()){galleryCache=null;throw error}
  });
  if(action==='galleryDownload')return transfer(download(item.name,{id:item.id,current,galleryRevision:revision}));
  if(action==='galleryPreview'||item.kind==='video'){
    const blob=await transfer(api('download',{name:item.name,id:item.id,...(revision?{galleryRevision:revision}:{})}));
    if(!current())return;
    const mime=item.kind==='video'?('video/'+(item.name.toLowerCase().endsWith('.webm')?'webm':'mp4')):
      (item.name.toLowerCase().endsWith('.mp3')?'audio/mpeg':'audio/wav');
    if(action==='galleryPreview'){
      const tag=document.createElement(item.kind==='video'?'video':'audio');
      tag.controls=true;tag.preload='metadata';tag.playsInline=true;
      tag.setAttribute('aria-label',item.name);
      const url=URL.createObjectURL(new Blob([blob],{type:mime}));
      galleryURLs.add(url);
      tag.src=url;
      button.parentNode.replaceChildren(tag);
      return;
    }
    await navigate('new');
    if(scope!==data?.draftScope)return;
    chooseMode('chat');
    videoFrame?.open(new File([blob],item.name,{type:mime}));
    return;
  }
  await navigate('new');
  if(scope!==data?.draftScope)return;
  chooseMode('chat');
  if(!files.includes(item.name))useFile(item.name);
  if(!$('prompt').value.trim()){
    const draftsByKind={audio:'Analyze the loudness of this track.',images:'Revise this image: ',
      printing:item.name.endsWith('.json')?'Summarize the findings in the attached report.':'Check this attached model for P1S fit.',
      office:'Summarize this document.'};
    $('prompt').value=draftsByKind[item.kind]||'';
    saveDraft();
  }
  focusPrompt();
}
function filePage(){
  cachedHomeView('files',[data.files,data.pc,data.folder,namedProject(),workspaceFilter,canOpenProjectHandoff()],renderFilePage);
  showPreviews();
}
function renderFilePage(){
  const displayed=data.files.filter(file=>workspaceFilter==='all'||workspaceCategory(file.name)===workspaceFilter);
  const filters=workspaceFilters.map(([key,label])=>`<button type="button" class="secondary mini" data-do="workspaceFilter"
    data-id="${key}" aria-pressed="${workspaceFilter===key}">${label}</button>`).join('');
  const handoff = canOpenProjectHandoff()?btn('projectHandoff','Project Handoff','','secondary'):'';
  screen('Workspace','Find files, saved copies and media for this workspace.',
    btn('upload','Upload','Upload','primary')+handoff,
    `<div class="stack"><div class="workspace-filters" role="group" aria-label="Filter workspace files">${filters}</div>
    <div class="workspace-links">${workspaceLinks()}</div>${fileRows(false,displayed)}</div>`);
}
function episodicWorkspace(){
  const session=ticket,revision=data?.workspace?.version,selected=data?.workspace?.project;
  popup('Project memory',`<form class="stack" id="episodeSearch">
    <label>Subject, project, or material<input id="episodeQuery" maxlength="200" placeholder="Search or leave blank for recent activity"></label>
    ${selected==='owner'?'<label><input id="episodeCross" type="checkbox"> Include other projects</label>':''}
    <div class="split"><button type="submit" class="primary">Search</button>
      ${btn('episodicPrint','Record print outcome','Layers3','secondary')}
      ${selected==='owner'?btn('episodicSettings','Memory settings','Settings','secondary'):''}</div>
    <div class="stack" id="episodeMatches" aria-live="polite"></div>
  </form>`,'episodicWorkspace');
  const form=$('episodeSearch'),results=$('episodeMatches');
  let serial=0;
  form.onsubmit=async event=>{
    event.preventDefault();
    const request=++serial;
    results.textContent='Checking local receipts…';
    try{
      const {matches}=await api('episodic_memory',{op:'search',query:$('episodeQuery').value,
        cross_project:$('episodeCross')?.checked===true});
      if(session!==ticket||revision!==data?.workspace?.version||!form.isConnected||request!==serial)return;
      results.innerHTML=matches.length?matches.map(item=>{
        const title=item.kind==='print'?item.label:item.title;
        const temperatures=[['nozzle_c','Nozzle'],['bed_c','Bed']].filter(([key])=>Number.isFinite(item[key]))
          .map(([key,label])=>label+' '+item[key]+' °C');
        const print=[item.material,item.outcome,...temperatures].filter(Boolean).join(' · ');
        const source=item.kind==='print'?item.source+' · Receipt '+item.id:'Chat receipt '+item.id;
        const links=(item.sources||[]).map(link=>`<li><a href="${esc(link.url)}" target="_blank"
          rel="noopener noreferrer">${esc(link.title)}</a> · ${esc(link.kind)}</li>`).join('');
        const libraryLinks=(item.library||[]).map(ref=>`<li>Library receipt · ${esc(ref.name)}</li>`).join('');
        const same=item.project===selected;
        return `<section class="card stack"><div><strong>${esc(title)}</strong>
          <p class="small">${esc(item.projectName)} · ${when(item.date)} · ${esc(source)}</p></div>
          ${print?'<p>'+esc(print)+'</p>':''}
          ${item.notes||item.excerpt?'<p>'+esc(item.notes||item.excerpt)+'</p>':''}
          ${item.artifact&&!same?'<p>Verified file · '+esc(item.artifact)+'</p>':''}
          ${links||libraryLinks?'<ul>'+links+libraryLinks+'</ul>':''}
          ${same&&item.topic?btn('chat','Open chat','MessageSquare','secondary mini',item.topic):''}
          ${same&&item.artifact?btn('download','Download verified file','Download','secondary mini',item.artifact):''}
        </section>`;
      }).join(''):'<p>No matches in the selected project scope.</p>';
    }catch(error){if(form.isConnected&&request===serial)results.textContent=error.message}
  };
}
function episodicPrintForm(){
  popup('Record print outcome',`<form class="stack" id="episodePrint">
    <label>Print name<input name="label" maxlength="100" required></label>
    <label>Filament or material<input name="material" maxlength="40" required></label>
    <label>Nozzle in °C<input name="nozzle_c" type="number" min="1" max="300" step="any"></label>
    <label>Bed in °C<input name="bed_c" type="number" min="1" max="120" step="any"></label>
    <label>Outcome<select name="outcome"><option value="passed">Passed</option><option value="failed">Failed</option><option value="untested">Untested</option></select></label>
    <label>Notes<textarea name="notes" maxlength="600"></textarea></label>
    <button class="primary" type="submit">Save print receipt</button>
  </form>`,'episodicPrint');
  const form=$('episodePrint');
  form.onsubmit=async event=>{
    event.preventDefault();
    const submit=form.querySelector('button[type=submit]');
    if(submit.disabled)return;
    submit.disabled=true;
    try{
      const fields=Object.fromEntries(new FormData(form));
      for(const key of ['nozzle_c','bed_c'])fields[key]=fields[key]?Number(fields[key]):null;
      await api('episodic_memory',{op:'print',...fields});
      if(form.isConnected){episodicWorkspace();notify('Print receipt saved.')}
    }catch(error){notify(error.message)}
    finally{submit.disabled=false}
  };
}
async function episodicSettings(){
  const session=ticket,revision=data?.workspace?.version;
  const config=await api('episodic_memory',{op:'settings'});
  if(session!==ticket||revision!==data?.workspace?.version||namedProject())return;
  popup('Episodic memory',`<form class="stack" id="episodeSettings">
    <p>Keep local references to eligible chats, files, research and print receipts. Pause keeps receipts available for search. Excluding a project removes its saved references.</p>
    <label>Collection<select name="state">${[['off','Off'],['on','On'],['paused','Paused']].map(([id,label])=>
      '<option value="'+id+'"'+(config.state===id?' selected':'')+'>'+label+'</option>').join('')}</select></label>
    <label><input name="cross_project" type="checkbox" ${config.cross_project?'checked':''}> Allow cross-project recall in Personal</label>
    <fieldset><legend>Exclude projects</legend>${config.projects.map(project=>
      `<label><input type="checkbox" name="excluded" value="${esc(project.id)}" ${config.excluded.includes(project.id)?'checked':''}> ${esc(project.name)}</label>`).join('')}</fieldset>
    <div class="split">${btn('episodicClear','Clear saved receipts…','Trash2','secondary mini')}
      <button type="submit" class="primary">Save memory settings</button></div>
  </form>`,'episodicSettings');
  const form=$('episodeSettings');
  form.onsubmit=async event=>{
    event.preventDefault();
    const fields=new FormData(form), submit=form.querySelector('button[type=submit]');
    if(submit.disabled)return;
    submit.disabled=true;
    try{
      await api('episodic_memory',{op:'save',state:fields.get('state'),cross_project:fields.has('cross_project'),
        excluded:fields.getAll('excluded')});
      if(form.isConnected){closePop();notify('Episodic memory settings saved.')}
    }catch(error){notify(error.message)}
    finally{submit.disabled=false}
  };
}
function forgetFile(name){
  previews.delete(name);
  artifactPreviews.delete(name);
  if(renderName===name)closePop();
  for(const [url,file] of downloadURLs){
    if(file===name){downloadURLs.delete(url);URL.revokeObjectURL(url)}
  }
  if(files.includes(name)){
    files=files.filter(f=>f!==name);
    if(editingDraft)saveDraft();
    if(view==='chat'||view==='new')renderComposer();
  }
  if(!talkPanel)return;
  for(const button of talkPanel.get('talkTurns').querySelectorAll('button[data-do="download"]')){
    if(button.dataset.id===name)button.remove();
  }
  const video=talkPanel.video;
  if(!video)return;
  if(video.frame===name)video.frame='';
  if(video.latest.name===name)video.latest={problem:'The previous image was removed. Choose a first frame.'};
  syncTalkVideo(talkPanel);
}
async function deleteMedia(name,confirm){
  if(view!=='files'||!data?.pc||namedProject())return;
  const row=data.files.find(f=>f.name===name);
  if(!confirm){
    if(!deletableFile(row))return;
    popup('Delete this file?',`<p>Permanently delete <bdi>${esc(name)}</bdi> from Relay Files?</p>
      <p class="small">Only this saved copy will be deleted. Chat text stays in your history.</p>`+
      btn('close','Cancel')+btn('confirmDeleteMedia','Delete permanently','Trash2','secondary danger',name),'deleteMedia');
    removal={name,version:row.mediaVersion,scope:data.draftScope};
    return;
  }
  const chosen=removal;
  if(liveDialog!=='deleteMedia'||!$('dialog').open||!chosen||chosen.name!==name||chosen.scope!==data.draftScope||chosen.pending)return;
  if(!deletableFile(row)||row.mediaVersion!==chosen.version){
    closePop();
    notify('The file changed or is no longer available. Check Files and choose it again.');
    return;
  }
  chosen.pending=true;
  const session=ticket;
  let error='';
  try{
    await api('delete_media',{name,version:chosen.version});
    // Drop the confirmed version immediately, even if the next refresh fails.
    data.files=data.files.filter(f=>f.name!==name||f.mediaVersion!==chosen.version);
    forgetFile(name);
    if(view==='files')filePage();
  }catch(e){error=e.message}
  if(ticket!==session||!data)return;
  if(removal===chosen)closePop();
  try{await refresh(true)}
  catch{error||='File deleted. Reopen Files to refresh the list.'}
  if(ticket===session&&data)notify(error||'Deleted '+name+' from Relay Files.');
}
async function removeProjectFile(id,confirm){
  if(!namedProject()||view!=='files')return;
  const row=data.files.find(f=>f.id===id&&id);
  if(!row)throw Error('Refresh Files and check this attachment again.');
  if(!confirm){
    popup('Remove this project file?',`<p>Remove <bdi>${esc(row.name)}</bdi> from this project? This cannot be undone. Existing chat text stays in history, but the attachment will no longer be available.</p>`+
      btn('confirmRemoveFile','Remove file','Trash2','secondary danger',id)+btn('close','Cancel'),'removeFile');
    removal={id,name:row.name,scope:data.draftScope};
    return;
  }
  if(liveDialog!=='removeFile'||removal?.id!==id||removal.name!==row.name||removal.scope!==data.draftScope)return;
  const chosen=removal;
  await api('remove_file',{name:chosen.name,id});
  previews.delete(chosen.name);
  if(removal===chosen)closePop();
  await refresh(true);
}
function memory(){
  if(projectSpaces?.memory()){
    assistantProfiles?.mount();
    // Code review stays in Analysis. Memory mounts the scoped evidence summary.
    const panel=$('learningPanel');
    if(panel)panel.hidden=true;
    learning?.mount({evidenceOnly:true});
    return;
  }
  let rows=data.notes.map(n=>`<div class="listrow"><p>${esc(n.value)}</p>${data.pc?mini('forget','Trash2','Remove memory',n.id):''}</div>`).join('');
  screen('Memory','Saved notes',data.pc?btn('remember','Add note','Plus','primary'):'',
    (rows?'<div class="list memory-notes">'+rows+'</div>':empty('NotebookText','What should Relay remember?','Save preferences like “Use inches and millimeters for 3D printing.”'))+
    (!data.pc?'<section id="pairedVaultPanel" aria-label="Shared project knowledge"></section>':''));
  if(!data.pc&&typeof mountKnowledgeVault==='function')mountKnowledgeVault($('pairedVaultPanel'),true);
}
function mountAnalysisImprovements(){
  const screen=$('page').querySelector('.screen');
  if(!learning||!screen||$('learningPanel'))return;
  screen.insertAdjacentHTML('beforeend','<div class="stack"><section id="learningPanel"></section></div>');
  learning.mount();
}
function rich(s){
  return typeof formatMessage==='function'?formatMessage(s):esc(s);
}
function streamingAnswer(answer){
  if(!answer)return '';
  // Preview open fences with the same formatter used for the finished reply.
  // Add a temporary closing fence and keep the received text intact.
  const lines=answer.replace(/\r\n?/g,'\n').split('\n');
  let fence='';
  for(const line of lines){
    const marker=/^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
    if(!marker)continue;
    if(!fence)fence=marker[1];
    else if(marker[1][0]===fence[0]&&marker[1].length>=fence.length&&!marker[2].trim())fence='';
  }
  if(fence){
    const tail=lines.at(-1).trim();
    if(tail&&fence.startsWith(tail))lines.pop();
    return rich(lines.concat(fence).join('\n'));
  }
  while(lines.length&&!lines.at(-1).trim())lines.pop();
  const last=lines.at(-1)||'',before=lines.at(-2)||'';
  // Wait for a data row before rendering a table. Hide a separator in flight.
  if(before.includes('|')&&/^\s*\|?[\s|:-]+$/.test(last))lines.splice(-2);
  else if(/^\s*\|/.test(last)||last.includes('|')){
    const separator=/^\s*\|?\s*:?-{3,}:?\s*\|[\s|:-]+$/;
    let row=lines.length-2;
    while(row>=0&&lines[row].includes('|')&&!separator.test(lines[row]))row--;
    if(separator.test(lines[row]||'')){
      const columns=line=>line.trim().replace(/^\||\|$/g,'').split(/(?<!\\)\|/).length;
      if(columns(last)!==columns(lines[row]))lines.pop();
      if(lines.length===row+1)lines.splice(row-1);
    }else if(/^\s*\|/.test(last))lines.pop();
  }else if(/^\s*(?:[#*~`>-]+|\d+[.)])\s*$/.test(last))lines.pop();
  // Preview emphasis as soon as its content arrives.
  const end=lines.length-1,tail=lines[end]||'';
  const visible=tail.replace(/`[^`]*`/g,'');
  const markers=visible.match(/(?<![\\*])\*\*(?!\*)/g);
  if(markers?.length%2){
    if(/(?:^|\s)\*\*\S/.test(visible))lines[end]=tail.replace(/(?<!\*)\*$/,'').trimEnd()+'**';
    else if(visible.endsWith('**'))lines[end]=tail.slice(0,-2).trimEnd();
  }else if(/\s\*$/.test(visible))lines[end]=tail.slice(0,-1).trimEnd();
  return lines.length?rich(lines.join('\n')):'';
}
// Keep unchanged Markdown nodes mounted, including code scroll positions and controls.
function patchAnswerNodes(parent,preview){
  let node=parent.firstChild;
  for(const next of Array.from(preview.childNodes)){
    if(!node){parent.append(next);continue}
    const following=node.nextSibling;
    if(!node.isEqualNode(next)){
      if(node.nodeType===Node.TEXT_NODE&&next.nodeType===Node.TEXT_NODE){
        if(next.data.startsWith(node.data))node.appendData(next.data.slice(node.length));
        else node.data=next.data;
      }else if(node.nodeType===Node.ELEMENT_NODE&&node.nodeName===next.nodeName){
        for(const name of node.getAttributeNames()){
          if(!next.hasAttribute(name))node.removeAttribute(name);
        }
        for(const {name,value} of next.attributes){
          if(node.getAttribute(name)!==value)node.setAttribute(name,value);
        }
        patchAnswerNodes(node,next);
      }else node.replaceWith(next);
    }
    node=following;
  }
  while(node){
    const following=node.nextSibling;
    node.remove();
    node=following;
  }
}
let liveAnswerStream=null;
const canPatchAnswer=()=>typeof HTMLTemplateElement==='function';
function clearLiveAnswer(){liveAnswerStream=null}
function paintLiveAnswer(stream,format=streamingAnswer){
  const page=$('page'),bottom=page.scrollHeight-page.scrollTop-page.clientHeight<110;
  const preview=document.createElement('template');
  preview.innerHTML=format(stream.answer);
  patchAnswerNodes(stream.element,preview.content);
  measureHelpPaint(topicData.at(-1),stream.element);
  if(bottom)page.scrollTop=page.scrollHeight;
}
function syncLiveAnswer(job){
  if(!canPatchAnswer())return;
  const element=$('liveAnswer');
  if(!element||!streaming(job)){clearLiveAnswer();return}
  const answer=job.answer||'';
  const stream=liveAnswerStream;
  if(stream?.id===job.id&&stream.element===element&&stream.answer===answer)return;
  liveAnswerStream={id:job.id,element,answer};
  paintLiveAnswer(liveAnswerStream,job.terminalProgress?rich:streamingAnswer);
}
function flushLiveAnswer(id,answer){
  const stream=liveAnswerStream;
  if(!stream||stream.id!==id||stream.element!==$('liveAnswer'))return;
  if(typeof answer==='string')stream.answer=answer;
  paintLiveAnswer(stream,rich);
}
function desktopStep(job){
  const p=job.plan;
  if(!data.pc||!p?.reviewId||!/^data:image\/jpeg;base64,[A-Za-z0-9+/]+=*$/.test(p.preview||'')){
    desktopReview=null;
    return `<p class="err">The preview is unavailable. Stop and request a new step.</p>${btn('decline','Stop','CircleStop','secondary danger',job.id)}`;
  }
  // A progress refresh can re-render the same review. Corrections belong only to this step.
  if(desktopReview?.reviewId!==p.reviewId||desktopReview.id!==job.id)
    desktopReview={id:job.id,reviewId:p.reviewId,point:p.point,applying:false};
  const point=desktopReview.point;
  const sight='M-17 0h12 M5 0h12 M0 -17v12 M0 5v12 M-10 0a10 10 0 1 0 20 0a10 10 0 1 0 -20 0';
  return `<section class="approval card stack desktop-review" aria-label="Review desktop step">
    <div class="row">${I('ShieldCheck')}<h3>Step ${esc(p.step)} of up to 8 · <bdi>${esc(p.name)}</bdi></h3></div>
    <p class="sub">${esc(p.explanation)}</p>
    <pre>${esc(p.content)}</pre>
    <div id="desktopPreview" ${point?'tabindex="0" role="group" aria-label="Adjust the target" aria-describedby="desktopHelp"':''}>
      <img id="desktopImage" alt="Window preview of ${esc(p.name)}" draggable="false" src="${p.preview}">
      ${point?`<svg class="desktop-overlay" aria-hidden="true">
        <svg id="desktopAim" x="${point[0]/10}%" y="${point[1]/10}%">
          <path d="${sight}" stroke="white" stroke-width="5"/><path d="${sight}" stroke="#b41c24" stroke-width="2.5"/>
          <circle r="2.4" fill="#b41c24" stroke="white"/>
        </svg></svg>`:''}
    </div>
    ${point?`<div class="desktop-position">
      <div class="split"><strong role="status" id="desktopCoords"></strong><button class="secondary mini" id="desktopReset" type="button">Reset</button></div>
      <p class="small" id="desktopHelp">Click the preview to move the target, or focus it and use the arrow keys. Hold Shift for larger steps.</p>
    </div>`:''}
    <p class="sub">Choose Apply step, then switch to this window within <strong>15 seconds</strong> and leave it active. Relay will recheck the window and propose the next step if needed. Reviews expire in 10 minutes.</p>
    <div class="row">
      <button type="button" class="primary" id="desktopApply" disabled>${I('Check')}Apply step</button>
      ${btn('decline','Stop','CircleStop','secondary danger',job.id)}
    </div>
    <div class="desktop-opt-in">
      <strong>Apply and continue automatically</strong>
      <p class="small">Choose one window or the entire desktop. ${entireWarning} Stop with <kbd>${desktopStopKey}</kbd> or the Stop button.</p>
      <div class="row wrap">
        <button type="button" class="secondary" id="desktopAllow" disabled>${I('ShieldCheck')}Allow this window for this chat</button>
        <button type="button" class="secondary" id="desktopAllowEntire" disabled>${I('Monitor')}${entireLabel}</button>
      </div>
    </div>
    <p id="desktopStatus" role="status" class="small"></p>
  </section>`;
}
function bindDesktopStep(job){
  const state=desktopReview;
  if(!state)return;
  const image=$('desktopImage'),preview=$('desktopPreview'),apply=$('desktopApply'),allow=$('desktopAllow'),entire=$('desktopAllowEntire'),status=$('desktopStatus');
  const valid=()=>desktopReview===state&&apply===$('desktopApply')&&data?.pc;
  const update=()=>{
    if(!valid())return;
    entire.disabled=allow.disabled=apply.disabled=state.applying||!image.naturalWidth;
    status.textContent=state.applying?'Switch to the chosen window now.':!image.complete?'Loading preview…':
      !image.naturalWidth?'The preview could not load. Stop and request a new step.':'';
  };
  image.onload=()=>{
    update();
    if(valid())apply.closest?.('.desktop-review')?.scrollIntoView({block:'nearest'});
  };
  image.onerror=update;
  update();
  if(state.point){
    const clamp=n=>Math.max(0,Math.min(1000,Math.round(n)));
    const move=([x,y])=>{
      if(!valid()||state.applying)return;
      state.point=[clamp(x),clamp(y)];
      const [left,top]=state.point.map(n=>n/10+'%');
      $('desktopAim').setAttribute('x',left);
      $('desktopAim').setAttribute('y',top);
      $('desktopCoords').textContent=left+' across, '+top+' down';
      $('desktopReset').disabled=state.point.every((n,i)=>n===job.plan.point[i]);
    };
    move(state.point);
    $('desktopReset').onclick=()=>move(job.plan.point);
    preview.onclick=event=>{
      const box=image.getBoundingClientRect();
      if(box.width&&box.height&&image.naturalWidth)
        move([1000*(event.clientX-box.left)/box.width,1000*(event.clientY-box.top)/box.height]);
    };
    preview.onkeydown=event=>{
      const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];
      if(!delta||event.altKey||event.ctrlKey||event.metaKey)return;
      event.preventDefault();
      move(state.point.map((n,i)=>n+delta[i]*(event.shiftKey?10:1)));
    };
  }
  const approve=async scope=>{
    if(!valid()||apply.disabled||state.applying)return;
    state.applying=true;update();
    try{
      await api('action',{action:'approve',id:state.id,reviewId:state.reviewId,point:state.point,
        ...(scope?{desktopAuto:true}:{}),...(scope==='entire'?{desktopScope:'entire'}:{})});
      await refresh(true);
      tick(0);
    }catch(e){
      if(valid()){state.applying=false;update();status.textContent=e.message}
    }
  };
  apply.onclick=()=>approve();
  allow.onclick=()=>approve('window');
  entire.onclick=()=>approve('entire');
}
function repositoryReviewState(id){
  if(repositoryReviewActions.has(id))return repositoryReviewActions.get(id);
  try{return globalThis.sessionStorage?.getItem('relay.repositoryReview.'+id)?'uncertain':''}
  catch{return ''}
}
function setRepositoryReviewState(id,state){
  if(state)repositoryReviewActions.set(id,state);
  else repositoryReviewActions.delete(id);
  try{
    const key='relay.repositoryReview.'+id;
    if(state)globalThis.sessionStorage?.setItem(key,'1');
    else globalThis.sessionStorage?.removeItem(key);
  }catch{}
}
async function actOnRepositoryReview(id,action,button){
  const job=topicData.find(j=>j.id===id&&j.mode==='code');
  if(!data?.pc||data.offline||namedProject()||view!=='chat'||!current||job?.state!=='review'||job.plan?.kind!=='repository')return;
  const state=repositoryReviewState(id);
  if(action?state:state!=='uncertain')return;

  const session=ticket,topic=current,page=pageGeneration;
  const visible=()=>session===ticket&&topic===current&&page===pageGeneration&&view==='chat';
  if(document.activeElement===button)$('page').focus({preventScroll:true});
  setRepositoryReviewState(id,action||'checking');
  renderChat();
  if(action){
    try{await api('action',{action,allowChat:false,id})}
    catch{/* Keep decisions locked until the task outcome is known. */}
  }
  if(session!==ticket)return;
  setRepositoryReviewState(id,'checking');
  if(visible()){
    renderChat();
    try{await updateChat(true,true)}
    catch{/* A missing readback leaves the task in an uncertain state. */}
  }
  if(session!==ticket)return;
  if(repositoryReviewState(id))setRepositoryReviewState(id,'uncertain');
  if(visible())renderChat();
  tick(0);
}
function syncRepositoryJobStatus(job){
  const status=$('repositoryJobStatus');
  if(!status)return;
  const message=job?.mode!=='code'||!data?.pc?'':
    job.state==='failed'?'Code task failed.'+(job.error?' '+job.error:''):
    job.state==='cancelled'?'Code task stopped.':
    job.state==='done'?'Code changes saved.':
    job.state==='applying'?'Saving code changes.':
    job.state==='review'?'Code changes ready for review.':'';
  if(status.textContent!==message)status.textContent=message;
}
function review(j){
  if(j.mode==='desktop')return desktopStep(j);
  if(j.mode==='code'){
    const p=j.plan;
    if(!data.pc||p?.kind!=='repository')return '<p class="hint">Review this change in the original PC session.</p>';
    const state=repositoryReviewState(j.id),pending=state==='approve'||state==='decline';
    return `<section class="approval card stack pc-review" aria-label="Review code change">
      <div class="row">${I('Code2')}<h3>${p.operation==='Edit'?'Edit':'Create'} <bdi>${esc(p.path)}</bdi>?</h3></div>
      <p class="small">${p.test?'Tested with <bdi>'+esc(p.test)+'</bdi>.':'Only syntax was checked. Review the behavior before using this code.'}
        ${p.operation==='Edit'?'Relay backs up the original before saving.':''}</p>
      <pre tabindex="0" aria-label="Proposed changes" dir="ltr">${esc(p.diff)}</pre>
      <details><summary>Proposed file</summary><pre tabindex="0" dir="ltr">${esc(p.content)}</pre></details>
      ${state?'<p class="small" role="status">'+(state==='uncertain'?
        'The review outcome is unconfirmed. Check the task status before starting another coding request.':
        state==='approve'?'Saving changes…':state==='decline'?'Declining changes…':'Checking the task status…')+'</p>':''}
      ${!state||pending?`<fieldset class="row wrap" aria-label="Review decisions"${pending?' disabled':''}>
        ${btn('repositoryApprove','Save changes','Check','primary',j.id)}${btn('repositoryDecline','Decline changes','','secondary',j.id)}
      </fieldset>`:state==='uncertain'?btn('repositoryReviewStatus','Check task status','RefreshCw','secondary',j.id):''}
    </section>`;
  }
  const p=j.plan;if(!p)return '';
  if(p.kind==='pc_write')return pcFiles.review(j);
  return `<div class="approval card stack"><div class="row">${I('ShieldCheck')}<h3>${p.kind==='write_file'?'Create':p.kind==='open_app'?'Open':'Queue'} ${esc(p.name)}?</h3></div>
   <p class="sub">${p.kind==='write_file'?'This creates a new file in Relay Files. Existing copies keep their names.':p.kind==='comfy'?'Run your trusted workflow on the PC with this text in node '+esc(p.node)+'. Check GPU memory before approving.':'Review the action before it runs on your PC.'}</p>
   <pre>${esc(p.content)}</pre><div class="row">${btn('approve',p.kind==='write_file'?(j.mode==='pptx'?'Save without activating supplied links':'Approve & save'):p.kind==='comfy'?'Approve & queue':'Approve & open','Check','primary',j.id)}${j.canReviewPresentationLinks?btn('reviewPresentationLinks','Review supplied links','Link','secondary',j.id):''}${btn('decline','Decline','','secondary',j.id)}</div>
   ${p.kind==='write_file'&&data.pc&&!pcFiles.auto?`<div class="pc-always"><p class="small">Allow automatic writes in this chat, including writable PC locations. Send in Word and Slides still creates a draft for review. Untrusted content could cause unwanted changes.</p>${btn('allowChat','Save & allow writes for this chat','Pencil','secondary',j.id)}</div>`:''}</div>`
}
async function reviewPresentationLinks(id,button){
  const job=topicData.find(item=>item.id===id);
  if(!data?.pc||namedProject()||!job?.canReviewPresentationLinks)return;
  const session=ticket,topic=current,scope=data.workspace?.version;
  const sameScope=()=>data?.pc&&!namedProject()&&ticket===session&&current===topic&&data.workspace?.version===scope;
  button.disabled=true;
  const review=await api('action',{action:'review_presentation_links',id,version:job.modified});
  if(!sameScope()||!button.isConnected)return;
  if(review.id!==id||review.version!==job.modified||!Array.isArray(review.urls))throw Error('Review the current presentation draft again.');
  if(!review.urls.length){
    popup('Supplied links','<p>No eligible HTTPS URLs were found in the attached sources.</p>');
    return;
  }
  popup('Approve supplied links',`<p>Activate these exact URLs in the reviewed presentation. Relay does not open them.</p>
    <pre aria-label="Supplied URLs">${esc(review.urls.join('\n'))}</pre>
    <form id="presentationLinkConfirmation"><button type="submit" class="primary">Approve listed links &amp; save</button></form>`,
    'presentationLinks');
  const form=$('presentationLinkConfirmation');
  form.onsubmit=async event=>{
    event.preventDefault();
    const apply=form.querySelector('button');
    if(apply.disabled||!form.isConnected||liveDialog!=='presentationLinks'||!sameScope())return;
    apply.disabled=true;
    try{
      await api('action',{action:'approve_presentation_links',id,reviewId:review.reviewId});
      if(form.isConnected)closePop();
      if(sameScope())await refresh(true);
    }catch(error){
      if(form.isConnected)$('msg').textContent=error.message;
    }
  };
}
const streaming=job=>job?.state==='running'||job?.state==='queued';
const canSteer=job=>job?.state==='running'&&!['desktop','code'].includes(job.mode)&&job.can_steer===true;
function elapsed(seconds){
  const n=Math.max(0,Math.floor(seconds||0));
  return Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
}
const desktopPaused=job=>job?.mode==='desktop'&&job.state==='running'&&job.desktopPaused===true;
function stage(job){
  if(job.terminalProgress&&Object.hasOwn(statusLabel,job.terminalProgress))
    return statusLabel[job.terminalProgress]+' · Refreshing task details…';
  if(homeTaskChanged(job))return 'Task status changed. Refreshing details…';
  if(desktopPaused(job)){
    if(!liveJob(job))return 'Paused · Choose Resume task or Stop';
    return gameTalk?.id===job.id?'Paused · Say “resume” or use Stop':'Paused · Voice is off. Use Stop to end this task.';
  }
  if(job.state==='queued'&&job.due>Date.now()/1000+1)return 'Scheduled for '+when(job.due);
  return job.stage||(job.state==='queued'?'Waiting in the queue':job.answer?'Writing response':'Starting');
}
function desktopProgress(job){
  let part='',plan='',event='',checkpoint='';
  for(const message of job.events){
    if(/^Part \d+ of \d+$/.test(message)){part=message;plan=event=checkpoint=''}
    else if(/^(Plan|Revised plan) · /.test(message)){plan=message;event=''}
    else if(message.startsWith('Progress check · ')){checkpoint=message;event=''}
    else event=message;
  }
  return {part,plan,event,checkpoint};
}
const liveJob=job=>job?.mode==='desktop'&&job.desktopLive===true;
function liveStatus(job){
  return `<div class="live-status">
    <div class="row">${I(job.desktopGuide?'Eye':'Play')}<strong>${job.desktopGuide?'Guide me':'Act for me'}</strong>
      <bdi class="cut">${esc(job.desktopScope==='entire'?'Entire desktop':job.liveWindow||'Selected window')}</bdi></div>
    <p>Mouse movement is fine. Click, scroll, type or press <kbd>${desktopStopKey}</kbd> to stop.
      ${job.desktopGuide?'Relay will only point or answer.':'Check the result before starting another task.'}</p>
  </div>`;
}
function talkStatus(job){
  if(!gameTalk?.id||job.id!==gameTalk.id)return '';
  const help=canTalk()?talkHelp+(job.liveGame?' You can also say a direction.':'')+
    ' Relay listens between spoken replies. For a faster stop, use the Stop button.':gameCommands;
  return `<div class="live-status">
    <div class="live-options">
      <button type="button" id="gameTalkOff" class="secondary mini" data-do="gameTalkOff" data-id="${esc(job.id)}">${$('mic').innerHTML}${canTalk()?'End conversation':'Turn mic off'}</button>
      <p role="status" id="gameTalkState">${esc(gameTalk.message)}</p>
    </div><p id="gameTalkHelp">${help}</p>
  </div>`;
}
function nextDictation(job){
  if(!liveAvailable()||!liveJob(job)||job!==topicData.at(-1)||
    (active(job.state)&&taskActionState('cancel',job.id)))return '';
  const label=active(job.state)?'Stop & dictate':'Dictate next';
  return `<button type="button" class="secondary mini" data-do="liveDictate" data-id="${esc(job.id)}"
    title="Dictate a new instruction on this PC. Review it before starting another task.">${$('mic').innerHTML}${esc(label)}</button>`;
}
async function dictateNextLive(id){
  const page=pageGeneration,job=topicData.at(-1);
  if(!liveAvailable()||view!=='chat'||!liveJob(job)||job.id!==id||voice.active||busy)return;
  gameTalk?.stop();
  if(active(job.state)){
    // A physical click can cancel the job before Relay receives the request.
    // Re-read even after a lost response. A server-confirmed end must precede recording.
    if(streaming(job))await actOnTask('cancel',id,undefined,{dictate:true});
    else{
      try{await api('action',{action:'cancel',id})}catch{ /* checked below */ }
      await refresh(true);
    }
  }
  const latest=topicData.at(-1);
  if(page!==pageGeneration||!liveAvailable()||document.hidden||busy||!liveJob(latest)||latest.id!==id)return;
  if(!['done','failed','cancelled'].includes(latest.state))throw Error('Task still active. Stop it before dictating.');
  if(!composing()||editingDraft||$('prompt').value||desktopAccess||branchDraft)
    throw Error('Review your draft and window access before dictating another task.');
  checkDesktopDraft();
  mode='live';option='';desktopWindow=null;
  renderComposer();
  await voice.start($('prompt'),$('promptTools'));
}
function taskActionState(action,id){
  const state=taskActions.get(action+':'+id);
  if(state||action!=='retry')return state;
  try{if(globalThis.sessionStorage?.getItem('relay.taskRetry.'+id))return {phase:'uncertain'}}
  catch{}
}
function rememberRetry(id,pending){
  try{
    const store=globalThis.sessionStorage,key='relay.taskRetry.'+id;
    if(pending)store?.setItem(key,'1');
    else store?.removeItem(key);
  }catch{}
}
function homeTaskChanged(job){
  return streaming(job)&&(Boolean(job.terminalProgress)||data?.items.some(item=>item.id===job.id&&item.topic===current&&
    item.modified>=job.modified&&!streaming(item)));
}
function stopTaskState(job){
  if(!streaming(job))return '';
  return homeTaskChanged(job)?'refreshing':taskActionState('cancel',job.id)?.phase||'';
}
function stopTaskButton(job,classes){
  const state=stopTaskState(job);
  if(!state)return btn('cancel','Stop','CircleStop',classes,job.id);
  const notice=state==='pending'?'Sending Stop…':state==='accepted'?'Stop accepted. Checking task status…':
    state==='refreshing'?'Task status changed. Refreshing details…':'Stop unconfirmed. Checking task status…';
  return '<span role="status">'+esc(notice)+'</span>'+
    (state==='pending'?'':btn('checkTaskStatus','Check task status','RefreshCw',
      classes.includes('docked-action')?'secondary mini docked-action':'secondary mini',job.id));
}
function reconcileTaskActions(jobs,read){
  for(const job of jobs){
    const retry=taskActionState('retry',job.id);
    if(retry&&retry.phase!=='pending'&&(streaming(job)||job.state==='done'||
      (retry.phase==='accepted'&&!retry.topic&&job.modified>retry.modified))){
      taskActions.delete('retry:'+job.id);
      rememberRetry(job.id,false);
    }
    const stop=taskActionState('cancel',job.id);
    if(stop&&stop.phase!=='pending'&&(!active(job.state)||
      (read>stop.readAfter&&streaming(job)&&(stop.phase==='uncertain'||stop.dictate))))
      taskActions.delete('cancel:'+job.id);
  }
}
async function actOnTask(action,id,button,{dictate=false}={}){
  const job=topicData.find(item=>item.id===id);
  if(!job||view!=='chat'||taskActionState(action,id))return;
  if(action==='retry'?!['failed','cancelled'].includes(job.state):!streaming(job)||homeTaskChanged(job))return;

  const session=ticket,topic=current,page=pageGeneration;
  const visible=()=>session===ticket&&topic===current&&page===pageGeneration&&view==='chat';
  const canFollow=()=>visible()&&!$('prompt').value.trim()&&!files.length&&
    !chatLinks.ids().length&&!(pcFiles.request().targets||[]).length&&!branchDraft&&!due;
  const state={phase:'pending',modified:job.modified,dictate};
  taskActions.set(action+':'+id,state);
  if(action==='retry')rememberRetry(id,true);
  else{
    flushLiveAnswer(id);
    if(id===gameTalk?.id)gameTalk.stop();
  }
  if(button&&document.activeElement===button)$('page').focus({preventScroll:true});
  renderChat();

  let result;
  const request=button?{action,allowChat:false,id}:{action,id};
  try{result=await api('action',request)}
  catch(error){state.error=error.message}
  if(session!==ticket)return;
  state.phase=result?'accepted':'uncertain';
  state.topic=result?.topic;
  state.readAfter=threadRequest;
  if(result&&action==='retry')rememberRetry(id,false);
  if(visible()){
    renderChat();
    try{await refresh(true,Boolean(result?.topic&&canFollow()))}
    catch{/* Preserve the action outcome when task readback is unavailable. */}
    if(result?.topic&&canFollow())await navigate('chat',result.topic);
    else if(visible()&&action==='cancel'&&!result&&!taskActionState('cancel',id)&&
      topicData.at(-1)?.id===id&&streaming(topicData.at(-1)))
      notify('Stop was not confirmed. The task is still active.');
  }
  tick(0);
}
let mobileRunActions=null;
function syncMobileRunActions(job,stop=''){
  if(!streaming(job)){
    mobileRunActions?.bar.remove();
    mobileRunActions=null;
    return;
  }
  if(mobileRunActions?.id!==job.id||mobileRunActions.stop!==stop){
    mobileRunActions?.bar.remove();
    const bar=document.createElement('div');
    bar.id='mobileRunActions';
    bar.role='group';
    bar.ariaLabel='Current task actions';
    bar.innerHTML=`<span class="cut" id="mobileRunStage" aria-hidden="true"></span><button type="button" class="secondary mini" id="mobileSteerJob" data-do="steer" data-id="${esc(job.id)}">${I('SlidersHorizontal')}Steer</button>`+
      (stop==='pending'?'<span>Sending Stop…</span>':stop?
        btn('checkTaskStatus','Check status','RefreshCw','secondary mini',job.id):
        btn('cancel','Stop','CircleStop','secondary mini danger',job.id));
    $('dock').appendChild(bar);
    mobileRunActions={id:job.id,stop,bar};
  }
  $('mobileSteerJob').hidden=!canSteer(job);
  $('mobileRunStage').textContent=stage(job);
}
function movieProgress(job){
  const shot=job.shotProgress;
  if(!job.movieDraft&&!shot)return '';
  const eta=shot?.eta>0?' · About '+elapsed(shot.eta)+' for the remaining shots':'';
  return `<div class="stack movie-progress">${job.movieDraft?
    btn('playRender','Play 15-second storyboard','Play','secondary mini',job.movieDraft):''}
    ${shot?`<label>Shots checked · ${shot.complete} of ${shot.total}${eta}
      <progress value="${shot.complete}" max="${shot.total}"></progress></label>`:''}</div>`;
}
function runningResponse(job){
  const desktop=job.mode==='desktop';
  const {part,plan,event,checkpoint}=desktop?desktopProgress(job):{event:job.events.at(-1)};
  return `<div id="liveAnswer" class="prose reply-prose">${canPatchAnswer()?'':streamingAnswer(job.answer)}</div>
    <section class="run-info${job.mode==='chat'?' response-progress':''}" aria-label="Task progress">
      ${liveJob(job)?liveStatus(job):job.mode==='desktop'&&desktopAccess?`<div class="desktop-live"><strong>${entireDesktop(desktopAccess)?'Full access':'Window access'}</strong>
        <bdi class="cut">${esc(desktopAccess.name)}</bdi>
        <span>Stop or <kbd>${desktopStopKey}</kbd> ends the task and turns off automatic control.</span></div>`:''}
      ${desktop?talkStatus(job):''}
      ${movieProgress(job)}
      <div class="run-summary">
        <span id="runTime" aria-label="Elapsed time" ${job.state==='running'?'':'hidden'}>${elapsed(job.elapsed)}</span>
        <div class="run-actions">
          <button type="button" class="secondary mini docked-action" id="steerJob" data-do="steer" data-id="${esc(job.id)}" ${canSteer(job)?'':'hidden'}>${I('SlidersHorizontal')}Steer</button>
          ${desktop&&!liveJob(job)?`<button type="button" class="secondary mini" id="desktopResume" data-do="desktopResume" data-id="${esc(job.id)}" ${desktopPaused(job)?'':'hidden'}>${I('Play')}Resume task</button>`:''}
          ${stopTaskState(job)?'':nextDictation(job)}
          ${stopTaskButton(job,'secondary mini danger docked-action')}
        </div>
      </div>
      ${desktop?`<div id="desktopPart" class="small" ${part?'':'hidden'}>${esc(part)}</div>
        <div id="desktopCheckpoint" class="small" ${checkpoint?'':'hidden'}>${esc(checkpoint)}</div>
        <details class="desktop-plan" id="desktopPlan" ${plan?'':'hidden'}>
          <summary>Task plan</summary><div id="desktopGoals">${esc(plan)}</div>
        </details>`:''}
      <div class="run-event" id="runEvent" ${event?'':'hidden'}>${I('CheckCheck')}<span id="lastEvent">${esc(event)}</span></div>
      <div class="small cut" id="runModel">${esc(job.model)}</div>
    </section>`;
}
function showProgress(job,update){
  // A pause is transient. An omitted flag on the next heartbeat clears it.
  if(job.mode==='desktop')job.desktopPaused=update.desktopPaused===true;
  if((update.comfyReceipt&&JSON.stringify(update.comfyReceipt)!==JSON.stringify(job.comfyReceipt))||
     (update.movieDraft&&update.movieDraft!==job.movieDraft)||
     (update.shotProgress&&JSON.stringify(update.shotProgress)!==JSON.stringify(job.shotProgress))){
    Object.assign(job,update);renderChat();return;
  }
  const page=$('page'),bottom=page.scrollHeight-page.scrollTop-page.clientHeight<110;
  const text=(id,value)=>{if($(id).textContent!==value)$(id).textContent=value};
  const previousAnswer=job.answer;
  Object.assign(job,update);
  if(job.answer!==previousAnswer){
    if(canPatchAnswer())syncLiveAnswer(job);
    else{
      $('liveAnswer').innerHTML=streamingAnswer(job.answer);
      measureHelpPaint(job,$('liveAnswer'));
    }
  }
  text('runStage',stage(job));
  if(mobileRunActions?.id===job.id)text('mobileRunStage',stage(job));
  text('runTime',elapsed(job.elapsed));
  $('runTime').hidden=job.state!=='running';
  text('runModel',job.model||'');
  updateJumpLatest();
  let event=job.events.at(-1)||'';
  if(job.mode==='desktop'){
    if(!liveJob(job))$('desktopResume').hidden=!desktopPaused(job);
    const progress=desktopProgress(job);
    text('desktopPart',progress.part);
    $('desktopPart').hidden=!progress.part;
    text('desktopCheckpoint',progress.checkpoint);
    $('desktopCheckpoint').hidden=!progress.checkpoint;
    text('desktopGoals',progress.plan);
    $('desktopPlan').hidden=!progress.plan;
    event=progress.event;
  }
  text('lastEvent',event);
  $('runEvent').hidden=!event;
  $('steerJob').hidden=!canSteer(job);
  syncMobileRunActions(job,stopTaskState(job));
  if(bottom)page.scrollTop=page.scrollHeight;
}
function steerJob(id){
  const job=topicData.at(-1);
  if(job?.id!==id||!canSteer(job))throw Error('This task is no longer accepting guidance.');
  popup('Steer this task',`<p class="sub">Restart the current response with your new direction. Relay keeps completed tool results. You can steer up to six times per task.</p>
    <label>New instructions<textarea id="steerText" maxlength="2000" rows="5" placeholder="Focus on the last three months and show totals."></textarea></label>
    <label id="steerOverflow" hidden>The transcript would exceed the 2,000-character limit. Copy the part you want to keep.
      <textarea id="steerTranscript" readonly rows="4"></textarea>
    </label>
    <div class="voice-review" id="steerReview" hidden>
      <span id="steerLabel" role="status"></span><button type="button" id="steerRestore" class="mini">Use original</button>
      <button type="button" id="steerRemove" class="mini">Remove dictation</button>
      <textarea id="steerAlternate" rows="3" aria-label="Alternate guidance" readonly hidden></textarea>
    </div>
    <div id="steerTools" class="row wrap">
      <div class="voice-picker">
        <button type="button" id="steerMic" data-do="dictateSteer" class="icon light" title="Dictate in English · transcribed on this PC" aria-label="Dictate guidance">${$('mic').innerHTML}</button>
        <select id="steerVoiceChoice" aria-label="Guidance dictation mode"></select>
      </div>
      <div class="grow"></div>
      ${btn('close','Cancel')}${btn('sendSteer','Send guidance','Send','primary',id)}
    </div>`,'steer');
  if(data.pc)$('steerMic').title='Dictate guidance · hold Ctrl+Shift+Space in the guidance box to talk';
  voice.choices?.bind($('steerVoiceChoice'));
  $('steerText').focus();
}
async function sendGuidance(id){
  if(voice.active)return;
  const input=$('steerText'),text=input.value.trim(),job=topicData.at(-1);
  if(!text||text.length>2000)throw Error('Enter instructions up to 2,000 characters.');
  if(job?.id!==id||!canSteer(job))throw Error('This task is no longer accepting guidance. Copy your instructions to send them as a new message.');
  input.readOnly=true;
  try{await api('steer',{id,text})}
  finally{input.readOnly=false}
  if(input===$('steerText')&&liveDialog==='steer'){
    closePop();notify('Guidance sent.');
  }
  tick(0);
}
function imageEditResult(job){
  if(!job.imageEdit||job.state!=='done'||!frameImage(job.output))return '';
  return `<section class="render-receipt" aria-label="Edited copy">
    <div class="rr-heading"><strong>Edited copy</strong><span>Saved in Relay Files</span></div>
    <div class="render-output">
      <span class="render-thumb" role="img" aria-label="Edited image preview">${imagePreview(job.output)}</span>
      <div><bdi>${esc(job.output)}</bdi>${btn('download','Download edited image','Download','secondary',job.output)}</div>
    </div></section>`;
}
const plainRegeneration=job=>job?.canReview===true&&job.state==='done'&&job.mode==='chat'&&
  !job.profileTurn&&!job.recurring&&!job.branched&&!job.routedCapability&&!job.output&&!job.sources?.length&&!job.events?.length;
async function regenerateReply(id){
  const job=topicData.find(item=>item.id===id);
  if(!plainRegeneration(job)||busy||isUploading||voice.active)return;
  if($('prompt').value.trim()||files.length||chatLinks.ids().length||pcFiles.request().targets.length)
    throw Error('Finish your current draft before regenerating a reply.');
  const session=ticket;
  await navigate('new');
  if(session!==ticket||view!=='new')return;
  await submit({mode:'chat',prompt:job.prompt});
}
function retryButton(job,last){
  if(plainRegeneration(job)&&job===last&&personalPC())
    return btn('regenerate','Regenerate','RefreshCw','secondary mini',job.id);
  if(['desktop','code'].includes(job.mode)||job.branched||job.recurring||job.profileTurn||job.comfyReceipt||
     !['failed','cancelled'].includes(job.state))return '';
  if(job.removedMedia||(job.imageEdit&&job!==last))return '';
  const state=taskActionState('retry',job.id);
  if(state){
    const message=state.phase==='pending'?'Requesting retry…':state.phase==='accepted'?
      'Retry accepted. Open Tasks to see its status.':'Retry unconfirmed. Check Tasks before starting another run.';
    return '<span role="status">'+esc(message+(state.error?' '+state.error:''))+'</span>'+
      (state.phase==='pending'?'':btn('checkTaskStatus','Check task status','RefreshCw','secondary mini',job.id));
  }
  if(job.mode==='music')return personalPC()&&job.canRetryMusic?btn('retry','Retry music','RefreshCw','secondary mini',job.id):'';
  if(job.mode==='comfy'&&job.option==='auto-movie')
    return personalPC()?btn('retry','Resume movie','RefreshCw','secondary mini',job.id):'';
  const label=job.imageEdit?'Retry image edit':job.workbook||job.documentCopy?'Resume verified copy':'Retry in new chat';
  return btn('retry',label,'RefreshCw','secondary mini',job.id);
}
const artifactKind=name=>/^Relay-outline(?: \(\d+\))?\.svg$/i.test(name)?'outline':
  /^Relay-diagram(?: \(\d+\))?\.html$/i.test(name)?'diagram':'';
function officeArtifact(name){
  const suffix=typeof name==='string'&&/\.(docx|xlsx|pptx)$/i.exec(name);
  return suffix&&({docx:'Word document',xlsx:'Excel workbook',pptx:'PowerPoint deck'})[suffix[1].toLowerCase()];
}
const svgNamespace='http://www.w3.org/2000/svg';
function safeOutline(raw){
  if(/<!DOCTYPE|<!ENTITY/i.test(raw))throw Error('Invalid SVG');
  const root=new DOMParser().parseFromString(raw,'image/svg+xml').documentElement;
  if(root.localName!=='svg'||root.namespaceURI!==svgNamespace)throw Error('Invalid SVG');
  const number='(?:\\d+(?:\\.\\d+)?(?:e[+-]?\\d+)?)';
  const size=new RegExp('^'+number+'mm$','i');
  const box=new RegExp('^0 0 '+number+' '+number+'$','i');
  const [width,height,viewBox]=['width','height','viewBox'].map(key=>root.getAttribute(key)||'');
  if(!size.test(width)||!size.test(height)||!box.test(viewBox)||!root.children.length||root.children.length>256)
    throw Error('Unsupported SVG geometry');
  const paths=Array.from(root.children,path=>{
    const d=path.getAttribute('d')||'',fill=path.getAttribute('fill')||'';
    if(path.localName!=='path'||path.namespaceURI!==svgNamespace||
       !/^#[0-9a-f]{6}$/i.test(fill)||!/^M[MLZ0-9eE+.,\s-]+$/.test(d))throw Error('Unsupported SVG path');
    return '<path fill="'+fill+'" fill-rule="nonzero" d="'+d+'"/>';
  });
  return '<svg xmlns="'+svgNamespace+'" width="'+width+'" height="'+height+'" viewBox="'+viewBox+'">'+paths.join('')+'</svg>';
}
function diagramSvg(html){
  // Read the saved source as text. The chat never mounts the HTML or executes its scripts.
  const raw=/<pre><code id="source">([\s\S]*?)<\/code><\/pre>/.exec(html)?.[1];
  if(!raw||raw.length>65536)throw Error('Unsupported diagram');
  const entities={'&amp;':'&','&lt;':'<','&gt;':'>','&quot;':'"','&#39;':"'"};
  let lines=raw.replace(/&(?:amp|lt|gt|quot|#39);/g,value=>entities[value]).trim().split(/\r?\n/).map(line=>line.trim());
  if(lines[0]==='---'){
    const closing=lines.indexOf('---',1);
    if(closing<0)throw Error('Unsupported diagram');
    lines=lines.slice(closing+1);
  }
  lines=lines.filter(line=>line&&!line.startsWith('%%'));
  const direction=/^(?:flowchart|graph) (LR|RL|TD|TB|BT);?$/.exec(lines.shift())?.[1];
  if(!direction)throw Error('Unsupported diagram');
  const label=text=>text.trim().replace(/^"(.*)"$/,'$1')
    .replace(/#([0-9]{1,3});/g,(_,code)=>String.fromCharCode(Number(code)));
  const nodes=new Map(),edges=[],groups=[];
  function node(text){
    const match=/^([a-z_][a-z0-9_-]*)(?:\[([^\]]*)\]|\{([^}]*)\}|\(([^)]*)\))?$/i.exec(text.trim());
    if(!match)throw Error('Unsupported diagram node');
    const [,id,box,decision,round]=match;
    const caption=box??decision??round;
    const existing=nodes.get(id);
    if(caption!==undefined||!existing)
      nodes.set(id,{label:label(caption??id),group:groups.at(-1)??existing?.group??''});
    return id;
  }
  for(const line of lines){
    const section=/^subgraph (?:[a-z_][a-z0-9_-]*\[([^\]]*)\]|(.+))$/i.exec(line);
    if(section){
      groups.push(label(section[1]??section[2]));
    }else if(line==='end'){
      if(!groups.length)throw Error('Unsupported diagram group');
      groups.pop();
    }else{
      const parts=line.split(/\s*-->(?:\|([^|]*)\|)?\s*/);
      let from=node(parts[0]);
      for(let i=1;i<parts.length;i+=2){
        const to=node(parts[i+1]);
        edges.push({from,to,label:label(parts[i]??'')});
        from=to;
      }
    }
    if(nodes.size>60||edges.length>120)throw Error('Diagram is too large');
  }
  if(!nodes.size||groups.length)throw Error('Incomplete diagram');
  const remaining=new Set(nodes.keys()),layers=[];
  while(remaining.size){
    const ready=[...remaining].filter(id=>!edges.some(e=>e.to===id&&e.from!==id&&remaining.has(e.from)));
    const layer=ready.length?ready:[[...remaining][0]];
    layers.push(layer);
    for(const id of layer)remaining.delete(id);
  }
  if(direction==='RL'||direction==='BT')layers.reverse();
  const horizontal=/^[LR]/.test(direction),boxW=192,boxH=66,stepX=252,stepY=115,pad=36;
  const across=Math.max(...layers.map(layer=>layer.length));
  const cols=horizontal?layers.length:across,rows=horizontal?across:layers.length;
  layers.forEach((layer,i)=>layer.forEach((id,j)=>{
    const offset=j+(across-layer.length)/2;
    Object.assign(nodes.get(id),{x:pad+(horizontal?i:offset)*stepX,y:pad+(horizontal?offset:i)*stepY});
  }));
  const width=(cols-1)*stepX+boxW+pad*2,height=(rows-1)*stepY+boxH+pad*2;
  const short=text=>{
    const chars=Array.from(text);
    return chars.length>26?chars.slice(0,25).join('')+'…':text;
  };
  const wires=edges.map(e=>{
    const a=nodes.get(e.from),b=nodes.get(e.to),h=a.y===b.y||(horizontal&&a.x!==b.x);
    if(a===b){
      const x=a.x+boxW,y=a.y+boxH/2;
      return '<path d="M '+x+' '+(y-10)+' q 38 -26 24 17 q -5 12 -24 4" marker-end="url(#tip)"><title>'+
        esc(e.label||a.label)+'</title></path>';
    }
    const right=a.x<b.x,down=a.y<b.y;
    const x1=a.x+(h?(right?boxW:0):boxW/2),x2=b.x+(h?(right?0:boxW):boxW/2);
    const y1=a.y+(h?boxH/2:(down?boxH:0)),y2=b.y+(h?boxH/2:(down?0:boxH));
    const mx=(x1+x2)/2,my=(y1+y2)/2;
    const curve=h?[mx,y1,mx,y2]:[x1,my,x2,my];
    return '<path d="M '+x1+' '+y1+' C '+curve.join(' ')+' '+x2+' '+y2+'" marker-end="url(#tip)"/>'+
      (e.label?'<text x="'+mx+'" y="'+(my-6)+'" text-anchor="middle" fill="#294c42" stroke="white" stroke-width="3" paint-order="stroke"><title>'+
        esc(e.label)+'</title>'+esc(short(e.label))+'</text>':'');
  });
  const boxes=[...nodes.values()].map(({x,y,label,group})=>'<g transform="translate('+x+' '+y+')">'+
    '<title>'+esc(group?group+' / '+label:label)+'</title><rect width="'+boxW+'" height="'+boxH+'" rx="10" fill="#eaf3ec" stroke="#729386"/>'+
    '<text x="'+boxW/2+'" y="'+(group?30:38)+'" text-anchor="middle" fill="#183b32" font-size="14">'+esc(short(label))+'</text>'+
    (group?'<text x="'+boxW/2+'" y="48" text-anchor="middle" fill="#395c50">'+esc(short(group))+'</text>':'')+'</g>');
  return '<svg xmlns="'+svgNamespace+'" width="'+width+'" height="'+height+'" viewBox="0 0 '+width+' '+height+
    '" font-family="system-ui,sans-serif" font-size="11"><title>Architecture diagram</title>'+
    '<defs><marker id="tip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'+
    '<path d="M 0 0 L 10 5 L 0 10 Z" fill="#4b7063"/></marker></defs>'+
    '<rect width="100%" height="100%" fill="white"/><g fill="none" stroke="#4b7063" stroke-width="1.5">'+wires.join('')+
    '</g>'+boxes.join('')+'</svg>';
}
function meshArtifact(name){return typeof name==='string'&&/\.(stl|3mf)$/i.test(name)}
function artifactCard(job){
  if(job.state==='done'&&meshArtifact(job.output)){
    return `<section class="artifact-card" aria-label="3D model"><div class="artifact-title">3D model</div>
      <bdi class="artifact-filename">${esc(job.output)}</bdi><footer>
      ${btn('inspectMesh','Inspect in Canvas','Layers3','secondary mini',job.output)}
      ${btn('download','Download model','Download','secondary mini',job.output)}</footer></section>`;
  }
  const kind=job.state==='done'&&artifactKind(job.output);
  if(!kind){
    const office=job.state==='done'&&officeArtifact(job.output);
    if(!office)return '';
    const preview=job.answer?.trim();
    const action=job.outputReceipt?btn('downloadReceipt','Download '+office,'Download','secondary mini',job.id)
      :btn('download','Download '+office,'Download','secondary mini',job.output);
    return `<section class="artifact-card" aria-label="${office} file">
      <div class="artifact-title">${office}</div><bdi class="artifact-filename">${esc(job.output)}</bdi>
      ${preview?`<details class="artifact-text"><summary>Preview response</summary><p>${esc(preview.slice(0,600))}</p></details>`:''}
      <footer>${action}</footer></section>`;
  }
  const label=kind==='diagram'?'Architecture diagram':'SVG outline';
  return '<section class="artifact-card" aria-label="'+label+'"><div class="artifact-title">'+label+'</div>'+
    '<div class="artifact-preview" tabindex="0" role="region" aria-label="'+label+' preview" data-artifact="'+
    esc(job.output)+'"><p class="small">Loading preview…</p></div>'+
    '<footer><a hidden>Download SVG</a>'+
    (kind==='diagram'?btn('download','Download HTML','Download','secondary mini',job.output):'')+
    '</footer></section>';
}
async function previewArtifact(node){
  if(node.dataset.loading)return;
  node.dataset.loading='1';
  const name=node.dataset.artifact,kind=artifactKind(name);
  let pending=artifactPreviews.get(name);
  if(!pending){
    pending=(async()=>{
      const file=await api('download',{name});
      if(file.size>8*1024*1024)throw Error('Preview is too large');
      const raw=await file.text();
      return kind==='diagram'?diagramSvg(raw):safeOutline(raw);
    })();
    artifactPreviews.set(name,pending);
    if(artifactPreviews.size>24)artifactPreviews.delete(artifactPreviews.keys().next().value);
  }
  try{
    const svg=await pending;
    if(!node.isConnected)return;
    const img=document.createElement('img');
    img.alt=kind==='diagram'?'Architecture diagram':'3D print outline';
    if(kind==='diagram')img.className='artifact-diagram';
    img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
    const download=node.parentElement.querySelector('a');
    download.href=img.src;
    download.download=name.replace(/\.html$/i,'.svg');
    download.hidden=false;
    node.replaceChildren(img);
  }catch{
    if(artifactPreviews.get(name)===pending)artifactPreviews.delete(name);
    node.textContent='Preview unavailable.';
  }
}
function outputButton(job){
  if(!job.output||job.comfyReceipt||job.imageEdit||
      job.state==='done'&&(artifactKind(job.output)||officeArtifact(job.output)))return '';
  if(job.mode==='music'){
    if(!personalPC()||!finishedMusic(job))return '';
    return btn('playMusic','Play music','Play','secondary',job.output)+
      btn('download','Download WAV','Download','secondary',job.output)+aceLink;
  }
  if(personalPC()&&finishedMasteredAudio(job)){
    return btn('playAudio','Play audio','Play','secondary',job.output)+
      btn('download','Download WAV','Download','secondary',job.output);
  }
  if(job.state==='done'&&/^Relay-(qr-code|barcode)(?: \(\d+\))?\.png$/i.test(job.output)){
    const label=job.output.startsWith('Relay-qr-code')?'QR code':'Barcode';
    return `<section class="artifact-card" aria-label="${label}"><div class="artifact-title">${label}</div>
      <div class="artifact-preview">${imagePreview(job.output)}</div>
      <footer>${btn('download','Download PNG','Download','secondary mini',job.output)}</footer></section>`;
  }
  const media=job.mode==='comfy'&&job.state==='done';
  if(job.option==='auto-movie'){
    if(!finishedMovie(job)||!personalPC())return '';
    return btn('playRender','Play clip','Play','secondary',job.output)+
      (canCopyStoryboard(job)?btn('copyStoryboard','Copy storyboard','Copy','secondary',job.id):'')+
      btn('download','Download video','Download','secondary',job.output)+(job.movieAce?aceLink:'');
  }
  if(media&&/\.mp4$/i.test(job.output))return (personalPC()&&/^Relay-render-[a-f0-9]{24}\.mp4$/.test(job.output)
    ?btn('playRender','Play video','Play','secondary',job.output):'')+
    btn('download','Download video · '+job.output,'Download','secondary cut',job.output);
  if((media||job.toolResult==='public_photo')&&frameImage(job.output))return `<button type="button" class="chip image-chip" data-do="download" data-id="${esc(job.output)}">
    ${imagePreview(job.output)}<span class="cut">Download image · ${esc(job.output)}</span>${I('Download')}</button>`;
  return btn('download',job.toolResult?'Download file':job.output,'Download','secondary cut',job.output);
}
function outputCard(job){
  const actions=outputButton(job);
  if(!actions||job.state!=='done'||actions.startsWith('<section'))return actions;
  return `<section class="artifact-card" aria-label="Result file">
    <div class="artifact-title">Result file</div><bdi class="artifact-filename">${esc(job.output)}</bdi>
    <footer>${actions}</footer></section>`;
}
let pendingTurn=null,helpPaint=null;
function measureHelpPaint(job,element){
  const sample=helpPaint;
  if(!sample||sample.id!==job?.id||!job.capabilityHelp||!job.answer?.trim()||!element?.textContent.trim())return;
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
    if(helpPaint!==sample||!element.isConnected)return;
    helpPaint=null;
    performance.clearMeasures('relay-help-submit-to-visible');
    performance.measure('relay-help-submit-to-visible',{start:sample.start,end:performance.now()});
  }));
}
function visiblePendingTurn(){
  const turn=pendingTurn;
  if(turn?.session===ticket&&turn.page===pageGeneration&&view==='chat')return turn;
}
function paintPendingTurn(){
  const turn=visiblePendingTurn();
  if(!turn)return;
  if(turn.topic===current&&(turn.id?topicData.some(job=>job.id===turn.id):turn.topic&&topicData.length)){
    removePendingTurn(turn);
    return;
  }
  const page=$('page'),section=page.querySelector?.('.messages');
  if(turn.node.isConnected)return;
  (section||page).appendChild(turn.node);
  page.scrollTop=page.scrollHeight;
}
function pendingStatus(turn,message,error=false){
  turn.node.innerHTML=`<div class="mine"><div class="bubble prose" dir="auto">${esc(turn.prompt)}</div></div>
    <div class="speaker"><img alt="" src="/logo.svg"><strong class="assistant-name">${esc(data?.identity?.alias||'Relay')}</strong>
    ${error?'':`<span class="thinking" role="status"><span class="thinking-dots" aria-hidden="true"><i></i><i></i><i></i></span>
    ${esc(message)}</span>`}</div>${error?`<p class="err" role="alert">${esc(message)}</p>`:''}`;
}
function showPendingTurn(prompt,kind){
  if(!['new','chat','today'].includes(view))return;
  removePendingTurn();
  if(view!=='chat'){
    $('dock').appendChild($('compose'));
    $('page').replaceChildren();
    $('title').textContent='Chat';
    view='chat';
    syncSidebarSelection();
  }
  const node=document.createElement('section');
  node.className='pending-turn';
  const turn=pendingTurn={node,prompt,page:pageGeneration,session:ticket};
  pendingStatus(turn,due?'Scheduling…':kind==='chat'?'Thinking…':'Sending…');
  paintPendingTurn();
  return turn;
}
function removePendingTurn(turn=pendingTurn){
  if(!turn||turn!==pendingTurn)return;
  pendingTurn=null;
  turn.node.remove();
}
function responseDetails(job){
  if(job.state!=='done')return '';
  const model=typeof job.model==='string'&&job.model.trim();
  const hasElapsed=Number.isFinite(job.elapsed)&&job.elapsed>=0;
  const estimate=job.modified-Math.max(job.created,job.due||0);
  const seconds=hasElapsed?job.elapsed:estimate;
  const timed=Number.isFinite(seconds)&&seconds>=0;
  if(!model&&!timed)return '';
  const duration=timed?(seconds<1?'<1 s':seconds<60?`${Math.round(seconds*10)/10} s`:elapsed(seconds)):'Unavailable';
  const label=timed&&!hasElapsed?'Approx. duration':'Duration';
  return `<details class="response-details"><summary>Under the Hood</summary><div>
    <span>Model <bdi>${esc(model||'Unavailable')}</bdi></span><span>${label} ${esc(duration)}</span></div></details>`;
}
function pipelineTimeline(job){
  const steps=shellTimeline(job.events||[]);
  if(!steps.length)return '';
  return `<details class="pipeline"><summary>Task progress · ${steps.at(-1).index} of ${steps.at(-1).total}</summary>
    <ol>${steps.map((step,index)=>`<li>${esc(step.label)}${index===steps.length-1&&streaming(job)?' · Working':''}</li>`).join('')}</ol></details>`;
}
const toolFollowups={
  pc_health:[
    ['Explain these readings','Explain what the current PC health readings mean in everyday terms.'],
    ['What should I check first?','Which reading in this PC health snapshot should I check first, and why?']
  ],
  service_probe:[
    ['Explain the status','Explain what this local service status means.'],
    ['Suggest a read-only check','What is a safe read-only check I can do next for this service?']
  ],
  utility:[
    ['Summarize the result','Summarize the result above and highlight anything I should review.'],
    ['What can I do next?','Based on this result, what are my next options? Explain them before taking any action.']
  ],
  file:[
    ['Explain the file','Explain what the result file contains and how I can use it.'],
    ['Review the result','What should I verify before using this result file?']
  ]
};
function followUpOptions(job){
  if(job?.state!=='done'||job.removedMedia||!job.answer?.trim())return [];
  if(job.toolResult==='music_style'&&job.prompt?.trim()){
    const brief=job.prompt.trim();
    return [
      ['Generate an audio track with ACE Music','Generate an original audio track with ACE Music using this style: '+brief],
      ['Write lyrics','Write lyrics only for an original song using this style: '+brief],
      ['Refine this prompt','Refine this prompt: '+brief]
    ];
  }
  const group=job.toolResult==='utility'&&job.output?'file':job.toolResult;
  return toolFollowups[group]||[];
}
function currentFollowUp(){
  if(view==='chat'&&mode==='chat'&&!branchDraft)return followUpOptions(topicData.at(-1))[0]?.[1]||'';
  return '';
}
let basePromptPlaceholder;
function updatePromptSuggestion(reset=false){
  const field=$('prompt'),suggestion=currentFollowUp();
  if(suggestion){
    if(reset||basePromptPlaceholder===undefined)basePromptPlaceholder=field.placeholder;
    field.placeholder=suggestion;
    field.setAttribute('aria-describedby','promptSuggestionHelp');
  }else if(basePromptPlaceholder!==undefined){
    if(!reset)field.placeholder=basePromptPlaceholder;
    basePromptPlaceholder=undefined;
    field.removeAttribute('aria-describedby');
  }
}
function acceptFollowUp(prompt){
  const field=$('prompt');
  if(!prompt||field.value)return false;
  field.value=prompt;
  field.dispatchEvent(new Event('input'));
  field.focus();
  return true;
}
function responseNextSteps(job){
  if(job.state!=='done'||!job.answer?.trim()||job.removedMedia)return '';
  const draft=data.pc&&data.documentCopies&&job.canExport!==false?'Turn into Word or Slides':'';
  const options=mode==='chat'&&!branchDraft&&job===topicData.at(-1)?followUpOptions(job):[];
  const suggested=options.map(([label],index)=>
    btn('toolFollowUp',label,'','secondary mini follow-up-pill',String(index))).join('');
  const next=suggested+(workPanel?.button(job,{draft})||'')+(readAloud?.button(job)||'')+
    (skills&&data.pc&&job.canTeachSkill?btn('teachSkill','Save as skill','ListChecks','secondary mini',job.id):'');
  return next?`<div class="response-next" aria-label="Next steps">${next}</div>`:'';
}
function renderChat(){
  const page=$('page'),bottom=page.scrollHeight-page.scrollTop-page.clientHeight<110;
  const last=topicData.at(-1);
  for(const job of topicData){
    if(job.mode==='code'&&['done','failed','cancelled'].includes(job.state)&&repositoryReviewState(job.id))
      setRepositoryReviewState(job.id,'');
  }
  syncRepositoryJobStatus(last);
  $('title').textContent=data.topics.find(t=>t.topic===current)?.title||topicData[0]?.prompt||'Chat';
  const rows=topicData.map(j=>{
    const show=j.answer&&j.answer!==j.plan?.content,running=j===last&&streaming(j);
    const {answer,links}=webResult(j.answer,j.sources);
    const quality=movieQualities.get(savedQuality(j.movieQuality));
    const duration=j.mode!=='comfy'?'':j.option==='auto-movie'?' · Cinematic clip (30s)'+
      (quality?' · '+quality.label:''):
      [5,10].includes(j.videoSeconds)?' · '+j.videoSeconds+' seconds':
      (j.videoSeconds===1||['auto-video','auto-animate'].includes(j.option))?' · 1-second preview':'';
    const name=liveJob(j)?'Live Desktop · '+(j.desktopGuide?'Guide me':'Act for me'):modes[j.mode][0]+duration;
    const secondary=(!running?conversations?.actions(j)||'':'');
    const next=responseNextSteps(j);
    const html=`<div class="message"><div class="mine"><div class="context">${j.branched?'Branch · ':''}${name} · ${when(j.created)}</div><div class="bubble prose">${esc(j.prompt)}</div>${j.files.map(priorFile).join('')}${chatLinks.badges(j)}${(j.targets||[]).map(f=>`<span class="chip cut">${I('HardDrive')}${esc(f.path)}</span>`).join('')}</div>
     <div class="speaker"><img alt="" src="/logo.svg"><strong class="assistant-name">${esc(data?.identity?.alias||'Relay')}</strong>${running?`<span class="run-stage">${I('LoaderCircle','spin')}<span id="runStage" role="status">${esc(stage(j))}</span></span>`:j.state!=='done'?badge(j):''}</div>
     ${j.removedMedia?'<p class="small">File removed from Relay Files.</p>':''}
     ${typeof renderReceipt==='function'&&!(j.removedMedia&&!j.output)?renderReceipt(j):''}
     ${pipelineTimeline(j)}
     ${!running&&j.movieDraft?movieProgress({...j,shotProgress:null}):''}
     ${running?runningResponse(j):`
     <div class="events">${j.events.filter(e=>!/^Step \d+ of \d+ · /.test(e)).map(e=>`<div>${I('CheckCheck')}${esc(e)}</div>`).join('')}</div>
     ${show?`<div class="prose reply-prose">${rich(answer)}
       ${['personal','project','paired','offline'].includes(j.capabilityGuide)?
          `<p><a href="/guide/${j.capabilityGuide}" target="_blank" rel="noopener">Open capability guide</a></p>`:''}</div>`:''}
     ${imageEditResult(j)}
     ${artifactCard(j)}${j.state==='done'?outputCard(j):''}
     ${j.mode==='code'&&j.state==='done'&&j.codeDiff?`<details><summary>Saved changes</summary><pre tabindex="0" dir="ltr">${esc(j.codeDiff)}</pre></details>`:''}
     ${links}
     ${typeof renderEvidence==='function'?renderEvidence(j):''}
     ${j.repairGoal?btn('repositoryJournal','Open repair journal','FileText','secondary mini',j.id):j.state==='review'?review(j):''}
     ${j.state==='applying'?`<div class="pending">${I('LoaderCircle','spin')}${j.mode==='desktop'?'Activate the selected window within 15 seconds to apply this step.':'Applying your approved action'}</div>`:''}
     ${j.error?`<p class="err">${esc(j.error)}</p>`:''}
     ${nextDictation(j)}
     <div class="actions">${j.comfyReceipt&&streaming(j)?stopTaskButton(j,'secondary mini danger'):''}${j.state==='done'?'':outputButton(j)}${j.answer&&j.state!=='running'&&j.state!=='review'?mini('copy','Copy','Copy answer',j.id):''}${j.mode!=='desktop'&&j.state==='review'&&j.plan?mini('copy','Copy','Copy preview',j.id):''}${j.state==='done'&&j.toolResult==='watch_draft'?btn('watchDraft','Review watch','CalendarClock','secondary mini',j.id):''}${retryButton(j,last)}${next?'':readAloud?.button(j)||''}${workPanel?.button(j,{canvasAction:!next})||''}</div>${next}`}
     ${responseDetails(j)}
     ${secondary?actionDisclosure('More response actions',secondary):''}</div>`;
    return {id:j.id,html};
  });
  const chatActions=(last&&conversations?btn('conversationManage','Manage chat','Ellipsis','mini small',current):'')+
    (last&&data.pc&&!active(last.state)?btn('delete','Delete chat','Trash2','mini small'):'');
  const tail=`${desktopAccess&&last&&active(last.state)&&last.mode!=='desktop'?desktopRevokeChip():''}
  ${chatActions?actionDisclosure('Chat actions',chatActions):''}`;
  if(typeof mountMessages==='function')mountMessages(page,rows,tail);
  else page.innerHTML=`<section class="messages wrapbox">${rows.map(r=>r.html).join('')}${tail}</section>`;
  syncLiveAnswer(last);
  measureHelpPaint(last,page.querySelector?.('.message:last-of-type .reply-prose'));
  updatePromptSuggestion();
  const awaiting=visiblePendingTurn()?.topic;
  paintPendingTurn();
  if(awaiting&&!visiblePendingTurn())renderComposer();
  readAloud?.sync();
  workPanel?.sync();workPanel?.observe(last);
  $('compose').hidden=last&&active(last.state);
  syncMobileRunActions(last,stopTaskState(last));
  if(last?.state==='review'&&last.plan?.kind==='desktop')bindDesktopStep(last);
  else desktopReview=null;
  showPreviews();
  if(forcedBottom||bottom){page.scrollTop=page.scrollHeight;forcedBottom=false}
  updateJumpLatest();
}
function updateJumpLatest(){
  const page=$('page');
  const jump=$('jumpLatest');
  jump.hidden=view!=='chat'||!(page.scrollHeight-page.scrollTop-page.clientHeight>=150);
  if(!jump.hidden&&$('dock').offsetHeight)jump.style.setProperty('--jump-bottom',($('dock').offsetHeight+12)+'px');
}
$('page').addEventListener('scroll',updateJumpLatest,{passive:true});
$('chatEndFocus').addEventListener('blur',event=>{event.currentTarget.hidden=true});
$('jumpLatest').addEventListener('click',event=>{
  const page=$('page');
  page.scrollTop=page.scrollHeight;
  if(document.activeElement===event.currentTarget){
    const end=$('chatEndFocus');
    end.hidden=false;
    end.focus({preventScroll:true});
  }
  updateJumpLatest();
});
function actionDisclosure(label,content){
  return `<details class="message-actions"><summary>${label}</summary><div class="actions">${content}</div></details>`;
}

const narrowLayout=matchMedia('(max-width:900px)');
let sidebarOverlay=false;
function setSidebarOverlay(open){
  if(open===sidebarOverlay)return;
  sidebarOverlay=open;
  $('shell').classList.toggle('opened',open);
  $('mainView').inert=open;
  $('hamburger').setAttribute('aria-expanded',String(open));
  if(!$('dialog').open)$(open||!narrowLayout.matches?'sidebarClose':'hamburger').focus();
}
function toggleSidebar(){
  if(narrowLayout.matches)return setSidebarOverlay(!sidebarOverlay);
  const collapsed=$('shell').classList.toggle('compact');
  $('hamburger').setAttribute('aria-expanded',String(!collapsed));
  $(collapsed?'hamburger':'sidebarClose').focus();
}
narrowLayout.addEventListener?.('change',()=>{
  $('shell').classList.remove('compact');
  setSidebarOverlay(false);
  $('hamburger').setAttribute('aria-expanded',String(!narrowLayout.matches));
  if(narrowLayout.matches&&$('sidebar').contains(document.activeElement))$('hamburger').focus();
});
globalThis.window?.addEventListener?.('keydown',event=>{
  if(event.defaultPrevented||event.isComposing)return;
  const palette=(event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k';
  const slash=event.key==='/'&&!event.target?.closest?.('input,textarea,select,[contenteditable]');
  if((palette&&commandPalette())||(slash&&openQuickTools())){
    event.preventDefault();
    return;
  }
  if(event.key==='Escape'&&!event.isComposing&&!event.defaultPrevented){
    if(talkPanel){
      event.preventDefault();
      releaseTalk();
      return;
    }
    if(gameTalk?.id&&gameTalk.id===currentWork()?.id){
      event.preventDefault();
      void actOnTask('cancel',gameTalk.id);
      return;
    }
  }
  if(event.key==='Escape'&&!$('dialog').open&&!sidebarOverlay){
    if($('toolDrawer').open){
      event.preventDefault();
      $('toolDrawer').open=false;
      $('toolDrawer').querySelector('summary')?.focus();
      return;
    }
    const job=topicData.at(-1);
    if(view==='chat'&&streaming(job)&&!['desktop','code'].includes(job.mode)){
      event.preventDefault();
      void actOnTask('cancel',job.id);
      return;
    }
  }
  if(!sidebarOverlay||event.key!=='Escape'||event.defaultPrevented||event.isComposing||$('dialog').open)return;
  event.preventDefault();
  setSidebarOverlay(false);
},true);
async function showRepositoryJob({id,topic}){
  if(!id||!topic||(current&&current!==topic))throw Error('Check Tasks for the result of this request.');
  const session=ticket;
  closePop();
  try{
    // A code request uses a separate form. Keep the unsent prompt and its
    // attachments when the draft's folder permissions move to the new chat.
    if(!current)await navigate('chat',topic,true);
    if(session===ticket&&current===topic)await refresh(true);
  }catch{
    if(session===ticket)notify('Code request accepted. Check Tasks when Relay reconnects.');
  }finally{tick(0)}
}
async function navigate(v,topic='',preserve=false,gameId=null){
  if(!talkPanel&&(!gameId||gameTalk?.id!==gameId))gameTalk?.stop();
  codeCheck?.cleanup();
  recurrences?.cleanup();
  assistantProfiles?.cleanup();
  analysis?.cleanup();
  learning?.cleanup();
  library?.cleanup();
  temporaryChat?.cleanup();
  readAloud?.stop();
  workPanel?.close(false);
  pageGeneration++;
  if(v==='chat'&&pendingTurn?.topic===topic&&pendingTurn.session===ticket)pendingTurn.page=pageGeneration;
  else removePendingTurn();
  drafts?.leave();editingDraft=false;
  threadRequest++;
  desktopReview=null;
  if(mode==='live'||v!=='chat'||desktopWindow?.topic!==topic)desktopWindow=null;
  if(v!=='chat'||desktopAccess?.topic!==topic)desktopAccess=null;
  stopScreenCapture();
  stopUpload();clearWorkspaceTransferStatus();
  voice.cancel();voice.choices?.close();
  closePop();setSidebarOverlay(false);
  $('dock').appendChild($('compose'));$('compose').hidden=true;
  if(!preserve)resetDraft();
  if(autoRoute()&&!preserve&&(v==='new'||v==='today'||(v==='chat'&&topic!==current&&!gameId)))restoreOverride(v==='chat'?topic:'');
  if(view==='chat'||view==='new')$('page').replaceChildren();
  clearLiveAnswer();
  view=v;current=topic;topicData=[];version='';forcedBottom=true;
  syncRepositoryJobStatus();
  syncMobileRunActions();
  if(!preserve){chatLinks.reset();pcFiles.reset()}
  $('page').scrollTop=0;
  updateJumpLatest();
  $('composeGuidance').open=false;
  syncSidebarSelection();
  if(v==='new')hero();
  if(v==='today'){
    if(!preserve){mode='chat';option='';plainChat=false}
    void today?.mount();
  }
  if(v==='tasks')tasks();
  if(v==='files'){filePage();tick(0)}
  if(v==='memory')memory();
  const module={library,recurrences,analysis}[v];
  if(module){
    const generation=pageGeneration;
    Promise.resolve(module.mount()).then(()=>{
      if(v==='analysis'&&generation===pageGeneration)mountAnalysisImprovements();
    }).catch(error=>{
      if(generation===pageGeneration)notify(error.message);
    });
  }
  if(['today','tasks','memory','library','recurrences','analysis'].includes(v)&&Date.now()-lastHome>1000)tick(0);
  if(v==='chat'){
    $('title').textContent='Chat';renderComposer();
    if(visiblePendingTurn())$('compose').hidden=false;
    paintPendingTurn();
    await updateChat(true,preserve);
    if(currentWork())tick(0);
  }
}
async function updateChat(force=false,preserve=false){
  if(!data||view!=='chat'||!current)return;
  const req=current;
  const stamp=data.items.filter(x=>x.topic===current).map(x=>x.modified).join('|');
  if(!force&&version===stamp&&stamp)return;
  const seq=++threadRequest;
  const result=await api('thread',{topic:req});
  if(view!=='chat'||current!==req||seq!==threadRequest)return;
  if(!result.messages.length){
    if(!topicData.length&&!visiblePendingTurn())$('page').textContent='This chat is unavailable.';
    return;
  }
  if(!topicData.length&&!preserve)chatLinks.restore(result.links);
  pcFiles.restore(result.access);
  restoreDesktopAccess(result.desktopAccess);
  topicData=result.messages;version=stamp;
  reconcileTaskActions(topicData,seq);
  if(automaticRender()&&['auto-animate','auto-movie'].includes(option))renderComposer();
  if(!talkPanel)gameTalk?.sync(topicData.at(-1));
  renderChat()
}
const quickDeckLabels = {macro:'Saved macro name', layout:'Saved workspace preset name',
  audio:'Exact playback device name', announce:'Announcement text'};

function quickDeckResult(message){
  const status=$('quickDeckStatus');
  status.textContent=message;
  status.hidden=!message;
}
function quickDeckInput(kind){
  if(!Object.hasOwn(quickDeckLabels,kind))return;
  const form=$('quickDeckForm');
  form.dataset.kind=kind;
  $('quickDeckLabel').textContent=quickDeckLabels[kind];
  const input=$('quickDeckValue');
  input.value='';
  if(kind==='audio')input.setAttribute('list','quickDeckAudioChoices');
  else input.removeAttribute('list');
  form.hidden=false;
  $('quickDeckValue').focus();
}
async function quickDeckList(){
  const session=ticket;
  const {reviews}=await api('quick_actions',{op:'list'});
  if(session!==ticket||$('quickDeck')?.hidden)return;
  const list=$('quickDeckReviews');
  list.replaceChildren();
  for(const item of reviews){
    const row=document.createElement('li'),label=document.createElement('span');
    const states={pending:'Waiting for PC review',opened:'Opened on the PC',declined:'Declined',done:'Completed',failed:'Failed',applying:'Applying'};
    label.textContent=item.label+' · '+item.value+(data.pc&&item.state==='pending'?'':' · '+(states[item.state]||item.state));
    row.append(label);
    if(data.pc&&item.state==='pending'){
      for(const [op,name] of [['confirm',item.label==='Run macro'||item.label==='Restore workspace layout'?'Open in Desktop':'Confirm'],['discard','Decline']]){
        const button=document.createElement('button');
        button.type='button';button.className='secondary';button.dataset.do='deckReview';
        button.dataset.id=item.id;button.dataset.op=op;button.textContent=name;row.append(button);
      }
    }
    list.append(row);
  }
  list.hidden=!reviews.length;
}
function syncQuickDeck(info,previous){
  const deck=$('quickDeck');
  if(!deck)return;
  deck.hidden=!ticket||!info||info.offline||(info.pc&&namedProject());
  if(deck.hidden){deck.open=false;return}
  $('mobileQuickShare').hidden=Boolean(info.pc);
  renderReflexNotices(info,previous);
  const badge=$('quickDeckCount');
  const count=(info.quickPending||0)+(info.reflexNotices?.length||0);
  badge.hidden=!count;
  badge.textContent=count?String(count):'';
  if(deck.open&&previous?.quickPending!==info.quickPending)quickDeckList().catch(error=>quickDeckResult(error.message));
}
function renderReflexNotices(info,previous){
  if(previous&&JSON.stringify(info.reflexNotices)===JSON.stringify(previous.reflexNotices))return;
  const rows=info.reflexNotices||[];
  for(const list of [$('reflexNotices'),$('activityReflexes')].filter(Boolean)){
    list.replaceChildren();
    for(const item of rows){
      const card=document.createElement('li');
      card.className='card stack';
      const title=document.createElement('strong'),message=document.createElement('p');
      title.textContent=item.label;
      message.textContent=item.message;
      card.append(title,message);
      if(info.pc){
        if(item.action){
          const proposal=document.createElement('p');
          proposal.textContent=item.action;
          card.append(proposal);
          card.insertAdjacentHTML('beforeend',btn('reflexApprove','Approve','Check','secondary mini',item.id));
        }
        card.insertAdjacentHTML('beforeend',btn('reflexDismiss','Dismiss','X','secondary mini',item.id));
      }
      list.append(card);
    }
    list.hidden=!rows.length;
  }
  if(previous){
    const known=new Set((previous.reflexNotices||[]).map(item=>item.id));
    const latest=rows.find(item=>!known.has(item.id));
    if(latest)notify(latest.label+' · '+latest.message);
  }
}
async function quickShare(){
  const result=await api('quick-share',{op:'list'});
  if(!result.destinations.length){
    return popup('Quick Share','<p>Allow a destination in Settings → Quick Share on your PC.</p>','quickShare');
  }
  popup('Quick Share',`<form id="shareForm" class="stack">
    <label>Send to<select id="shareDestination">${result.destinations.map(d=>`<option value="${esc(d.id)}">${esc(d.label)}</option>`).join('')}</select></label>
    <label>Link<input id="shareLink" type="url" inputmode="url" maxlength="4096" placeholder="https://"></label>
    <label id="shareFileLabel">Or attach a photo, STL, or 3MF<input id="shareFile" type="file" accept="image/*,.stl,.3mf"></label>
    <button type="submit">Send to PC</button><p id="shareResult" class="hint" role="status" aria-live="polite"></p>
  </form>`,'quickShare');
  const form=$('shareForm'),destination=$('shareDestination'),file=$('shareFile'),link=$('shareLink'),status=$('shareResult');
  function showFields(){
    const clipboard=destination.value==='clipboard';
    $('shareFileLabel').hidden=clipboard;
    file.disabled=clipboard;
    if(clipboard)file.value='';
  }
  showFields();destination.addEventListener('change',showFields);
  form.onsubmit=async event=>{
    event.preventDefault();
    const selected=file.files[0],url=link.value.trim(),send=form.querySelector('button[type="submit"]');
    if(Boolean(selected)===Boolean(url)){status.textContent='Choose one file or enter one link.';return}
    if(send.disabled)return;
    send.disabled=true;status.textContent='Sending…';
    try{
      const query=new URLSearchParams({destination:destination.value,name:selected?.name||''});
      const result=await api('quick-share?'+query,{},selected||new Blob([url]));
      status.textContent=result.name?`Saved ${result.name}.`:'Copied the link to the Windows clipboard.';
      file.value='';link.value='';
    }catch(error){status.textContent=error.message}finally{send.disabled=false}
  };
}

async function quickShareSettings(){
  const result=await api('quick-share',{op:'list'});
  const devices=result.devices;
  popup('Quick Share permissions',`
    <p>Each paired browser can send files to projects you allow, or copy links to the Windows clipboard.</p>
    ${devices.length?`<form id="shareSettings" class="stack">
      <label>Paired browser<select id="shareDevice">${devices.map(d=>`<option value="${esc(d.id)}">Paired ${esc(new Date(d.created*1000).toLocaleString())}</option>`).join('')}</select></label>
      <label>Destination<select id="sharePermission">${result.destinations.map(d=>`<option value="${esc(d.id)}">${esc(d.label)}</option>`).join('')}</select></label>
      <button type="submit" id="sharePermissionButton"></button><p id="sharePermissionResult" class="hint" role="status"></p>
    </form>`:'<p>Pair a phone to grant Quick Share access.</p>'}
    ${btn('lanWake','LAN nodes','Power','secondary')}`,'quickShareSettings');
  const form=$('shareSettings');if(!form)return;
  const device=$('shareDevice'),destination=$('sharePermission'),button=$('sharePermissionButton'),status=$('sharePermissionResult');
  const selected=()=>devices.find(d=>d.id===device.value);
  const granted=()=>selected().destinations.some(d=>d.id===destination.value);
  const show=()=>{button.textContent=granted()?'Revoke access':'Allow this destination'};
  show();form.onchange=()=>{show();status.textContent=''};
  form.onsubmit=async event=>{
    event.preventDefault();if(button.disabled)return;button.disabled=true;
    const row=selected(),op=granted()?'revoke':'grant';
    try{
      const reply=await api('quick-share',{op,device:row.id,destination:destination.value});
      row.destinations=reply.destinations;show();
      status.textContent=op==='grant'?'Destination allowed.':'Access revoked.';
    }catch(error){status.textContent=error.message}finally{button.disabled=false}
  };
}

async function lanWake(){
  const result=await api('services/wake',{op:'nodes'});
  popup('LAN nodes',`<p>Enable Wake-on-LAN on the device and register its Ethernet MAC and LAN broadcast address.</p>
    <form id="nodeForm" class="stack">
      <label>Node name<input id="nodeName" maxlength="48" required></label>
      <label>LAN broadcast address<input id="nodeBroadcast" placeholder="192.168.1.255" maxlength="15" required></label>
      <label>Ethernet MAC<input id="nodeMac" placeholder="00:00:00:00:00:00" maxlength="17" required></label>
      <button type="submit">Register node</button><p id="nodeStatus" role="status"></p>
    </form><div class="stack">${result.nodes.map(n=>`<div class="split"><span>${esc(n)}</span>${btn('wakeNode','Wake','Power','secondary',n)}${btn('removeNode','Remove','X','secondary',n)}</div>`).join('')}</div>`,'lanWake');
  const form=$('nodeForm');
  form.onsubmit=async event=>{
    event.preventDefault();const button=form.querySelector('button');if(button.disabled)return;
    button.disabled=true;
    try{
      await api('services/wake',{op:'register',node:$('nodeName').value.trim(),broadcast:$('nodeBroadcast').value.trim(),mac:$('nodeMac').value.trim()});
      $('nodeMac').value='';await lanWake();
    }catch(error){$('nodeStatus').textContent=error.message}finally{button.disabled=false}
  };
}

function wakeServices(){
  popup('Wake a local service',`<div class="stack">
    ${btn('wakeService','Start LM Studio','Power','secondary','lm_studio')}
    ${btn('wakeService','Start ComfyUI','Power','secondary','comfyui')}
    <p id="wakeServiceStatus" role="status"></p>
  </div>`,'wakeServices');
}
function openGoalReport(){
  const files=(data?.files||[]).filter(file=>/\.(xlsx|csv)$/i.test(file.name));
  if(!files.length)return popup('Verified print-log report','<p>Add a print log as a CSV or XLSX in Workspace, then return to Today.</p>','goalReport');
  const session=ticket,revision=data?.workspace?.version;
  popup('Verified print-log report',`<form id="goalReportForm" class="stack">
    <label>Workspace print log<select name="source" required>
    <option value="">Choose a print log</option>${files.map(file=>`<option value="${esc(file.name)}">${esc(file.name)}</option>`).join('')}
    </select></label>
    <p>Relay checks planned and used grams. Follow the three verified steps in Today.</p>
    ${namedProject()?'<label class="check"><input type="checkbox" name="saveCopy"> Save a separate checked workbook in this project</label>':''}
    <button type="submit" class="primary">Start report</button><p id="goalReportStatus" role="status"></p></form>`,'goalReport');
  const form=$('goalReportForm'),button=form.querySelector('button'),status=$('goalReportStatus');
  let previous='',requestId='';
  form.onsubmit=async event=>{
    event.preventDefault();
    if(button.disabled||ticket!==session||data?.workspace?.version!==revision)return;
    const name=form.elements.source.value;
    if(!name)return;
    const saveCopy=form.elements.saveCopy?.checked===true;
    const selection=JSON.stringify([name,saveCopy]);
    if(selection!==previous){
      previous=selection;
      requestId=Array.from(crypto.getRandomValues(new Uint8Array(16)),byte=>byte.toString(16).padStart(2,'0')).join('');
    }
    button.disabled=true;status.textContent='Starting the report…';
    try{
      const result=await api('goal-report',{name,requestId,...(saveCopy?{saveCopy:true}:{})});
      if(form.isConnected&&ticket===session&&data?.workspace?.version===revision){
        await navigate('chat',result.topic);
      }
    }catch(error){status.textContent=error.message}
    finally{button.disabled=false}
  };
}

async function openWatchDraft(id){
  const draft=await api('watch-plan',{op:'preview',id});
  const change=draft.repeat?'Keep checking until expiration.':'Stop after the first notice.';
  popup('Review watch',`<div class="stack"><p><strong>${esc(draft.label)}</strong></p>
    ${draft.target?`<p class="cut">${esc(draft.target)}</p>`:''}<p>${change}</p>
    ${draft.canEnable?`<form id="watchDraftForm" class="stack">
      <label>Expires after days<input id="watchDays" type="number" inputmode="numeric" min="1" max="30" value="7" required></label>
      <div class="grid2"><label>Quiet hours start<input id="watchQuietStart" type="time"></label>
      <label>Quiet hours end<input id="watchQuietEnd" type="time"></label></div>
      <p>Relay records notices in Today and Schedules. Open Relay to read them.</p>
      <button type="submit" class="primary">Enable watch</button><p id="watchStatus" role="status"></p>
    </form>`:'<p>Enable a watch from Personal on the PC.</p>'}</div>`,'watchDraft');
  const form=$('watchDraftForm');
  if(!form)return;
  form.onsubmit=async event=>{
    event.preventDefault();
    const button=form.querySelector('button[type="submit"]'),status=$('watchStatus');
    if(button.disabled)return;
    button.disabled=true;status.textContent='Enabling watch…';
    try{
      const result=await api('watch-plan',{op:'enable',id,days:Number($('watchDays').value),
        quietStart:$('watchQuietStart').value,quietEnd:$('watchQuietEnd').value});
      status.textContent=result.state==='active'?'Watch enabled. Manage it in Schedules.':'This watch is already recorded in Schedules.';
    }catch(error){status.textContent=error.message;button.disabled=false}
  };
}
async function reflexSettings(){
  const session=ticket,revision=data?.workspace?.version,backToSystem=liveDialog==='settings';
  const config=await api('event_reflexes',{op:'settings'});
  if(ticket!==session||data?.workspace?.version!==revision||namedProject())return;
  popup('Event reflexes',`<form class="stack" id="reflexForm">
    <p>Watch for changes automatically. Reviews stay on the PC. Authenticated paired devices see brief notifications.</p>
    <label>Local folder<input id="reflexFolder" maxlength="1024" value="${esc(config.folder)}" placeholder="Optional absolute folder path"></label>
    <label><input id="reflexOrganize" type="checkbox" ${config.organize?'checked':''}> Offer to move checked files into an existing Reviewed subfolder</label>
    <label>Local service<select id="reflexService">${[['','Disabled'],['lm_studio','LM Studio'],['ollama','Ollama'],['comfyui','ComfyUI']].map(([id,label])=>
       '<option value="'+id+'"'+(config.service===id?' selected':'')+'>'+label+'</option>').join('')}</select></label>
    <label><input id="reflexAnnounce" type="checkbox" ${config.announce?'checked':''}> Offer a Google Home announcement if the service goes down</label>
    <label><input id="reflexPrinter" type="checkbox" ${config.printer?'checked':''}> Watch the configured Bambu P1S</label>
    <label><input id="reflexPause" type="checkbox" ${config.pause?'checked':''}> Offer to pause an identified running print if it reports an alert</label>
    <label>Scene after print cooldown<input id="reflexPrintScene" maxlength="128" value="${esc(config.finish_scene)}" placeholder="scene.workshop_idle"></label>
    <label>Home Assistant entity<input id="reflexHome" maxlength="128" value="${esc(config.home_entity)}" placeholder="binary_sensor.workshop_door"></label>
    <label>Scene after a home state change<input id="reflexHomeScene" maxlength="128" value="${esc(config.home_scene)}" placeholder="Optional scene ID"></label>
    <p class="small">Choose a connection in Settings first. A scene runs only after you approve its event in Activity on the PC. An empty scene field leaves the watch read-only.</p>
    <div class="split">${backToSystem?btn('settingsSystem','Back to system settings','ArrowLeft','secondary mini'):btn('close','Cancel','X','secondary mini')}
      <button type="submit" class="primary">Save watches</button></div>
  </form>`,'reflexSettings');
  const form=$('reflexForm');
  form.onsubmit=async event=>{
    event.preventDefault();
    if(ticket!==session||data?.workspace?.version!==revision||!form.isConnected)return;
    const submit=form.querySelector('button[type=submit]');
    submit.disabled=true;
    try{
      await api('event_reflexes',{op:'save',settings:{
        folder:$('reflexFolder').value.trim(),organize:$('reflexOrganize').checked,
        service:$('reflexService').value,announce:$('reflexAnnounce').checked,
        printer:$('reflexPrinter').checked,pause:$('reflexPause').checked,
        finish_scene:$('reflexPrintScene').value.trim(),home_entity:$('reflexHome').value.trim(),
        home_scene:$('reflexHomeScene').value.trim()}});
      if(form.isConnected){if(backToSystem)settings('system');else closePop();notify('Event watches saved.')}
    }catch(error){notify(error.message)}
    finally{submit.disabled=false}
  };
}
async function quickDeckStatus(tile){
  const session=ticket,b=$('quickDeckFollow');
  b.hidden=true;
  $('quickDeckForm').hidden=true;
  quickDeckResult('Checking status…');
  const status=await api('quick_actions',{op:'status',tile});
  if(session!==ticket)return;
  quickDeckResult(status.message);
  if(tile==='bluetooth'){
    const choices=$('quickDeckAudioChoices');
    choices.replaceChildren();
    for(const name of (status.choices||[])){
      const option=document.createElement('option');
      option.value=name;choices.append(option);
    }
  }
  if(tile==='bluetooth'||tile==='home'){
    b.dataset.id=tile==='bluetooth'?'audio':'announce';
    b.textContent=tile==='bluetooth'?'Request playback switch':'Request announcement';
    b.hidden=false;
  }
}
async function quickDeckReview(element){
  const session=ticket,version=data?.workspace?.version;
  const reply=await api('quick_actions',{op:element.dataset.op,id:element.dataset.id});
  if(ticket!==session||version!==data?.workspace?.version)return;
  if(reply.desktop_prompt){
    $('quickDeck').open=false;
    await navigate('new');
    if($('prompt').value.trim())throw Error('Finish the current draft before opening a Desktop request.');
    chooseMode('desktop');
    $('prompt').value=reply.desktop_prompt;
    await pickDesktop();
    return;
  }
  quickDeckResult(reply.state==='done'?'Quick action completed.':'Quick action declined.');
  await quickDeckList();
}
$('quickDeck')?.addEventListener('toggle',event=>{
  if(event.currentTarget.open&&ticket&&!event.currentTarget.hidden)
    quickDeckList().catch(error=>quickDeckResult(error.message));
});
$('quickDeckForm')?.addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.currentTarget, button=form.querySelector('button');
  if(button.disabled)return;
  button.disabled=true;
  try{
    await api('quick_actions',{op:'request',kind:form.dataset.kind,value:$('quickDeckValue').value});
    form.hidden=true;
    quickDeckResult(data.pc?'Review the request below.':'Request sent for review on the PC.');
    await quickDeckList();
  }catch(error){quickDeckResult(error.message)}
  finally{button.disabled=false}
});

async function refresh(force=false,skipThread=false){
  const seq=++homeRequest,voiceAtRequest=voiceVersion,countAtRequest=++countSequence;
  const info=await api('home',view==='files'&&data?.workspace?.project==='owner'?{workspaceRevisions:true}:{});
  if(!ticket||seq!==homeRequest)return;
  let prev=data;
  if(prev&&(prev.workspace?.project!==info.workspace?.project||prev.workspace?.version!==info.workspace?.version
    ||prev.draftScope!==info.draftScope))return reloadProject();
  // Restarted servers issue fresh desktop tokens even if no messages changed.
  if(info.pc&&prev?.desktopEpoch!==info.desktopEpoch){
    force=true;
    viewPayloads.clear();homeViews.clear();
  }
  if(info.pc&&info.desktopEpoch===prev?.desktopEpoch&&countAtRequest<lastCount)info.improvementCount=prev?.improvementCount;
  else lastCount=countAtRequest;
  // A home request that started before a spoken or manual change can be stale.
  if(prev?.desktopEpoch===info.desktopEpoch&&(voiceSaving||voiceAtRequest!==voiceVersion))
    info.voiceSettings=prev?.voiceSettings;
  data=info;lastHome=lastGood=Date.now();relayConnection(true);
  if(view==='today')void today?.sync();
  syncQuickDeck(info,prev);
  const knownPrintAlerts = new Set(prev?.printWatchdog?.alerts?.map(alert=>alert.id));
  const newPrintAlerts = info.printWatchdog?.alerts?.filter(alert=>!knownPrintAlerts.has(alert.id)) || [];
  if(newPrintAlerts.length)notify(newPrintAlerts.map(alert=>alert.message).join(' '));
  // A new review alone should not rebuild the page or interrupt a draft.
  if(!force&&prev?.improvementCount!==info.improvementCount&&
      JSON.stringify({...prev,improvementCount:info.improvementCount})===JSON.stringify(info)){
    renderSidebar();
    if(view==='memory'||view==='analysis')learning?.sync();
    return;
  }
  // Another Relay window may remove or replace a file while Talk is open.
  const filesChanged=JSON.stringify(prev?.files)!==JSON.stringify(data.files);
  if(filesChanged&&prev?.files&&data.pc&&!namedProject()){
    const listing=new Map(data.files.map(f=>[f.name,f]));
    for(const old of prev.files){
      if(!deletableFile(old))continue;
      const now=listing.get(old.name);
      if(!now||(now.mediaVersion&&now.mediaVersion!==old.mediaVersion))forgetFile(old.name);
    }
  }
  if(JSON.stringify(prev?.voiceSettings)!==JSON.stringify(data.voiceSettings)){
    voicePreview?.stop();
    gameTalk?.setSpoken?.(data.voiceSettings?.spoken!==false);
    syncVoiceControls();
  }
  const voiceChanged=prev?.desktopTalk!==data.desktopTalk||prev?.desktopEpoch!==data.desktopEpoch;
  if(talkPanel){
    if(!canStartTalk()||prev?.desktopEpoch!==data.desktopEpoch)releaseTalk();
    else if(filesChanged)syncTalkVideo(talkPanel);
  }else if(voiceChanged||(mode==='live'&&!liveAvailable())||(!canTalk()&&!gameTalkOnly())){
    gameTalk?.stop();
    if(desktopWindow)delete desktopWindow.talk;
  }
  if(mode==='live'&&(prev?.desktopEpoch!==data.desktopEpoch||!liveAvailable())){
    desktopWindow=null;
    if(liveDialog==='desktop')closePop();
    renderComposer();
  }else if(desktopMode()&&(voiceChanged||prev?.liveGameVoice!==data.liveGameVoice||prev?.talkSession!==data.talkSession))renderComposer();
  temporaryChat?.sync();
  appearance?.sync(data);
  readAloud?.sync();
  workPanel?.sync();
  if(force||JSON.stringify(prev)!==JSON.stringify(data)){
    if(option&&!availableWorkflow(option)){option='';renderComposer()}
    else if(prev?.autoComfy!==data.autoComfy||prev?.autoRoute!==data.autoRoute||
      ((mode==='music'||movieRender())&&prev?.aceMusic!==data.aceMusic)||
      (movieRender()&&prev?.movieDefaultQuality!==data.movieDefaultQuality)||
      JSON.stringify(prev?.movieScores)!==JSON.stringify(data.movieScores)||
      (mode==='comfy'&&['auto-animate','auto-movie'].includes(option)&&filesChanged))renderComposer();
    renderSidebar();
    if(view==='new')renderSetup();
    if(view==='tasks')tasks();
    if(view==='memory')memory();
    if(view==='library')library?.sync();
    if(view==='recurrences')recurrences?.sync();
    if(view==='analysis'){
      analysis?.sync();
      mountAnalysisImprovements();
    }
    if(view==='files')filePage();
    if(view==='chat'&&!skipThread)await updateChat(force);
  }
}
async function probe(){
  if(!data?.pc||liveDialog==='settings')return;
  const session=ticket;
  lastCheck=Date.now();
  try{
    const r=await api('models',{residency:true});
    if(ticket!==session||!data)return;
    online=!data.model||Array.isArray(r?.models)&&r.models.includes(activeModel());
    telemetryModels=r;
  }catch{
    if(ticket!==session||!data)return;
    online=false;telemetryModels=false;
  }
  renderSidebar();renderSetup();
}
function currentWork(){
  const job=topicData.at(-1);
  if(view==='chat'&&streaming(job)&&(job.state==='running'||job.due<=Date.now()/1000+1))return job;
}
async function pollProgress(job){
  if(job!==currentWork())return;
  if(homeTaskChanged(job)){
    try{await updateChat(true,true)}
    catch(error){
      if(job===currentWork())renderChat();
      throw error;
    }
    return;
  }
  let update;
  try{update=await api('progress',{id:job.id})}
  catch(error){
    if(view==='chat'&&job===topicData.at(-1))flushLiveAnswer(job.id);
    throw error;
  }
  if(!ticket||busy||view!=='chat'||job!==topicData.at(-1)||update.topic!==current||update.id!==job.id)return;
  if(update.modified<job.modified)return;
  lastGood=Date.now();
  relayConnection(true);
  if(!streaming(update)){
    flushLiveAnswer(job.id,update.answer);
    job.terminalProgress=update.state;
    if(typeof update.answer==='string')job.answer=update.answer;
    renderChat();
    if(!talkPanel)gameTalk?.stop();
    await refresh(true);
    if(liveDialog==='steer'&&topicData.at(-1)?.id===job.id){
      notify('This task stopped accepting guidance. Copy your instructions to use them in a new message.');
    }
    return;
  }
  // Progress omits mode and omits talk flags when control is no longer attached.
  // Never copy a stale positive flag from the full thread.
  if(gameTalk?.id)gameTalk.sync({...update,mode:job.mode});
  showProgress(job,update);
  // Other tasks can change even while this one is generating.
  if(Date.now()-lastHome>5000)await refresh(false,true);
}
async function pulse(){
  if(polling){repoll=true;return}
  polling=true;
  try{
    if(!ticket||!data||(document.hidden&&!gameTalk?.id)||busy||$('restartStatus').hidden===false)return;
    const job=currentWork();
    if(job){
      // A different tab may switch projects while this view is streaming.
      // Stale progress requests cannot replace the authenticated home check.
      if(data.workspace&&Date.now()-lastHome>5000)await refresh(false,true);
      if(!changingProject)await pollProgress(job);
    }
    else{
      await refresh();
      if(visiblePendingTurn()?.topic)await updateChat(true);
    }
    refreshTelemetry();
    if(liveDialog==='settings'){
      if(retryModels&&!$('lmkey').value)await loadModels(true);
    }else if(data?.pc&&(telemetryPill&&!namedProject()
      ?Date.now()-lastCheck>8000
      :Date.now()-lastCheck>(online===false?6500:60000)&&!data.items.some(j=>j.state==='running')))probe();
  }catch(e){
    gameTalk?.stop('Microphone off. Lost connection to Relay.');
    if(ticket&&Date.now()-lastGood>7000)relayConnection(false);
  }finally{
    polling=false;tick(repoll?0:undefined);repoll=false;
  }
}
let pollTimer,repoll=false;
function tick(delay){
  clearTimeout(pollTimer);
  if(delay===undefined){
    const background=data?.items.some(j=>j.state==='running'||j.state==='queued'&&j.due<Date.now()/1000+2);
    const job=currentWork();
    delay=job?(homeTaskChanged(job)?1500:300):background?1100:3900;
    const tail=topicData.at(-1);
    if(tail?.state==='queued')delay=Math.min(delay,Math.max(300,tail.due*1000-Date.now()-900));
  }
  pollTimer=setTimeout(pulse,delay);
}
function opts(ids,selected){
  return ids.map(k=>`<option value="${esc(k)}" ${k===selected?'selected':''}>${esc(k)}</option>`).join('')
}
function modelPicker(panel,{models,guide={},loaded_models,primaryModel,primaryProfile,hardware}){
  const model=data.offline?(data.model||models[0]):primaryModel||ORA_MODEL;
  const details=guide[model]?.description||'';
  const eligible=!data.offline&&!namedProject()&&Array.isArray(loaded_models)?loaded_models.filter(id=>models.includes(id)):[];
  const profile=primaryProfile?.verified?[
    primaryProfile.structured?'Schema output verified':'JSON output verified',
    primaryProfile.reasoning==='think_tags'?'Reasoning tags filtered':primaryProfile.reasoning==='separate'?'Reasoning reported separately':'No reasoning text in the test',
    primaryProfile.vision?'Image input verified':'Image input unavailable',
    primaryProfile.context+' context tokens',
  ].join(' · '):'';
  const tiers=[['auto','Automatic'],['compact','Compact'],['balanced','Balanced'],
    ['enthusiast','Enthusiast'],['workstation','Workstation']];
  const hardwareSettings=hardware&&!namedProject()?`<div class="stack">
    <label for="hardwareTier">Hardware tier</label>
    <select id="hardwareTier">${tiers.map(([id,label])=>
      `<option value="${id}" ${hardware.override===id?'selected':''}>${label}</option>`).join('')}</select>
    <p class="small" id="hardwareSummary">${esc(hardware.label)} · ${esc(hardware.context)} context tokens ·
      ${esc(hardware.workers)} media worker${hardware.workers===1?'':'s'}.
      ${esc(hardware.ramGiB)} GiB RAM · ${esc(hardware.logicalCores)} logical CPU cores. ${hardware.warm?
      'Media workers can stay ready when there is room.':'Media workers release memory between heavy tasks.'}</p>
    ${btn('saveHardware','Apply hardware tier','Gauge','secondary')}
  </div>`:'';
  panel.innerHTML=(data.offline?'<label for="choice">Offline kit model</label><select id="choice">'+
    opts(models,model)+'</select>':`<p><strong>${model===ORA_MODEL?'Qwen4 35B Ora':esc(model)}</strong></p>`)+
    (eligible.length?`<label for="calibrationChoice">Loaded model</label><select id="calibrationChoice">${opts(eligible,model)}</select>
      ${btn('calibrateModel','Calibrate & Verify Model','ListChecks','secondary')}
      <p id="calibrationStatus" class="small" role="status">${esc(profile)}</p>`:'')+
    (models.includes(model)?'<p class="small">'+esc(details)+'</p>':
      '<p class="hint">Load Qwen4 35B Ora in LM Studio, then refresh.</p>')+
    '<div class="speed-field"><label for="responseSpeed">Response speed</label>'+
      '<select id="responseSpeed">'+
      '<option value="quick" '+(data.fast!==false?'selected':'')+'>Quick</option>'+
      '<option value="default" '+(data.fast===false?'selected':'')+'>Model default</option>'+
      '</select></div>'+
    (models.includes(model)?btn('saveSettings','Save model settings','Check','primary'):'')+hardwareSettings;
}
async function loadModels(reconnecting=false){
  const panel=$('modelList'),seq=++modelRequest;
  if(!panel)return;
  retryModels=false;
  const relevant=()=>seq===modelRequest&&panel===$('modelList')&&liveDialog==='settings';
  const token=reconnecting?'':$('lmkey').value.trim();
  if(!reconnecting)panel.innerHTML='<p class="small">Checking LM Studio…</p>';
  try{
    const result=await api('models',token?{token,details:true,residency:true}:{details:true,residency:true});
    if(!relevant())return;
    if(!token)telemetryModels=result;
    if(!reconnecting)$('lmkey').value='';
    online=true;$('msg').textContent='';
    if(result.models.length)modelPicker(panel,result);
    else panel.innerHTML=data.offline
      ?'<p class="hint">Load the verified offline kit model in LM Studio and press Refresh.</p>'
      :'<p class="hint">The server is online. Load a model in LM Studio and press Refresh.</p>';
  }catch(e){
    if(!relevant())return;
    online=false;
    if(!token)telemetryModels=false;
    retryModels=e.message.startsWith('Could not reach LM Studio.');
    if(!retryModels)panel.innerHTML=`<p class="hint">${esc(e.message)}</p>`;
    else panel.innerHTML=data.offline
      ?'<p class="hint" role="status">Start the local LM Studio server with sharing off and load the verified offline kit model. This list will refresh automatically.</p>'
      :'<p class="hint" role="status">LM Studio is offline. Double-click <b>Start Relay</b> on your desktop to reconnect. This list will refresh automatically.</p>';
  }
  if(data){renderSidebar();renderSetup()}
}
function packRows(state){
  return state.packs.map(pack=>{
    const action=pack.busy?'Installing…':pack.enabled?'Disable':'Enable';
    const op=pack.enabled?'disable':'enable';
    const toggle=`<button class="secondary mini" type="button" data-do="packChange" data-id="${op}:${esc(pack.id)}" ${pack.busy?'disabled':''}>${action}</button>`;
    const install=pack.installable&&!pack.busy&&!pack.installed
      ?btn('packChange','Install & Enable','Download','secondary mini','install:'+pack.id):'';
    return `<li class="stack"><div class="split"><strong>${esc(pack.name)}</strong><span class="small">${esc(pack.size)}</span></div>
      <p class="small">${pack.enabled?'Enabled':'Disabled'} · ${esc(pack.hint)}</p>
      ${pack.readiness?.length?'<ul class="small">'+pack.readiness.map(item=>
        `<li><strong>${esc(item.label)}</strong> · ${esc(item.detail)}</li>`).join('')+'</ul>':''}
      ${pack.error?`<p class="small" role="alert">${esc(pack.error)}</p>`:''}
      <div class="row">${toggle}${install}</div></li>`;
  }).join('');
}
async function checkPackServices(){
  const target=$('featureServices');
  if(!target)return;
  target.textContent='Checking local services…';
  try{
    const result=await api('feature_packs',{op:'probe'});
    if(!target.isConnected)return;
    const details=new Map([
      ['responded','Compatible local API responded. Models and jobs were not tested.'],
      ['refused','Connection refused.'],
      ['timeout','The endpoint did not respond in time.'],
      ['unexpected','The response did not confirm compatibility.'],
      ['unconfirmed','The endpoint could not be verified.'],
      ['invalid_port','Invalid port setting.']
    ]);
    target.innerHTML=result.services.map(service=>{
      const name=service.name==='ComfyUI'?'External ComfyUI workflow endpoint':
        service.name==='ACE Music'?'ACE Music worker':service.name;
      const label=Number.isInteger(service.port)?`${name} (port ${service.port})`:name;
      const detail=details.get(service.status)||(service.ready?details.get('responded'):
        [details.get('unconfirmed'),service.hint].filter(Boolean).join(' '));
      return `<li><strong>${esc(label)}</strong> · ${esc(detail)}</li>`;
    }).join('');
  }catch(error){if(target.isConnected)target.textContent=error.message}
}
function watchPackSetup(state){
  const target=$('featurePackRows');
  if(!target||!state.packs.some(pack=>pack.busy))return;
  window.setTimeout(async()=>{
    if(!target.isConnected)return;
    try{
      const next=await api('feature_packs',{op:'status'});
      if(!target.isConnected)return;
      target.innerHTML=packRows(next);
      if(next.packs.some(pack=>pack.busy))watchPackSetup(next);
      else await refresh();
    }catch(error){if(target.isConnected)target.textContent=error.message}
  },2500);
}
async function featurePacks(){
  const state=await api('feature_packs',{op:'status'});
  popup(state.firstLaunch?'Set up Relay':'Feature Packs',`<div class="stack">
    <p><strong>Core Base</strong> · Always active · About 2–4 GB excluding language-model weights.</p>
    <p class="small">Chat, Research, Office exports, Library, Memory, Schedules and Self-Tools are ready to configure.</p>
    <ul class="stack" id="featurePackRows" aria-label="Optional packs">${packRows(state)}</ul>
    <div>${btn('packServices','Check local services','ListChecks','secondary')}</div>
    <ul class="small" id="featureServices" aria-live="polite"></ul>
    ${state.firstLaunch?btn('packFinish','Continue setup','ArrowRight','primary'):''}
  </div>`,'featurePacks');
  watchPackSetup(state);
  if(state.firstLaunch)await checkPackServices();
}
function settings(selected='models'){
  if(!data.pc){
    popup('Paired device',`<p>This browser is paired to your PC. It can read its own chats and files, queue tasks, and review its own actions.</p><p class="hint">Saved Personal facts · ${data.savedMemory?'shared by the PC':'only on the PC'}</p><p class="hint">Current model · ${esc(shortModel())}</p><p class="hint">If Safari blocks the mic, open the page menu → Website Settings → Microphone and allow access. You can always type or use keyboard dictation.</p>${btn('deviceConnections','Connections','Link','secondary')}${btn('quickShare','Quick Share','Share2','secondary')}${btn('wakeServices','Wake a local service','Power','secondary')}${btn('recoveryCenter','Recovery','Shield','secondary')}${btn('logout','Sign out of this device','LogOut','secondary')}`);
    return
  }
  const named=namedProject(), simple=selected==='simple';
  if(simple)selected='models';
  const tabs=[
    ['models','Models & Reasoning','Cpu'],
    ['voice','Voice & Talk','Mic'],
    ['system','GPU & System','Gauge'],
    ['privacy','Privacy & Connections','Lock']
  ];
  const panel=(id,body)=>`<section class="stack settings-panel" id="settingsPanel-${id}" role="tabpanel" aria-labelledby="settingsTab-${id}" tabindex="0" ${id===selected?'':'hidden'}>${body}</section>`;
  popup(data.offline?'Local settings · Offline':'Local settings',`<div class="settings-mode" aria-label="Settings mode">
    <button type="button" class="secondary" data-do="settingsSimple" aria-pressed="${simple}">Simple</button>
    <button type="button" class="secondary" data-do="settingsAdvanced" aria-pressed="${!simple}">Advanced</button>
  </div>
  <section class="stack settings-simple" ${simple?'':'hidden'}>
    <div class="split"><div><strong>Voice</strong><p class="small">Choose how Relay listens and speaks.</p></div>${btn('settingsVoice','Voice settings','Mic','secondary')}</div>
    <div id="appearancePanel"></div>
    ${!named?btn('personalize','Personalize Relay','Palette','secondary'):''}
    ${!named&&!data.offline?btn('performanceLab','Performance Lab','Activity','secondary'):''}
    ${!named&&!data.offline?btn('featurePacks','Feature Packs','Layers3','secondary'):''}
    ${connections&&!named?btn('deviceConnections','Connections','Link','secondary'):''}
    ${named?'':`<div class="split"><div><strong>Printer</strong><p class="small">Check your Windows print setup.</p></div>${btn('settingsPrinter','Check printer','Printer','secondary')}</div>
    <p id="settingsPrinterStatus" class="small" role="status" hidden></p>
    <div class="split"><div><strong>Phone</strong><p class="small">${data.offline?'Pairing is off in Offline mode.':data.devices?.length?'A phone is paired.':'Chat from your phone on a private connection.'}</p></div>${data.offline?'':btn('phone','Pair phone','Smartphone','secondary')}</div>`}
    ${btn('recoveryCenter','Recovery','Shield','secondary')}
    <div class="split"><strong>Everything Ready</strong>${btn('settingsReadiness','Check readiness','ListChecks','secondary')}</div>
    <ul id="settingsReadiness" class="small" aria-live="polite" hidden></ul>
  </section>
  <div class="settings-layout" ${simple?'hidden':''}>
    <div class="settings-tabs" id="settingsTabs" role="tablist" aria-label="Settings sections" aria-orientation="vertical">
      ${tabs.map(([id,label,icon])=>`<button type="button" role="tab" id="settingsTab-${id}" aria-controls="settingsPanel-${id}" aria-selected="${id===selected}" tabindex="${id===selected?0:-1}">${I(icon)}${esc(label)}</button>`).join('')}
    </div>
    <div class="settings-content">${panel('models',`<div class="split"><span class="row">${I('Cpu')}<strong>LM Studio</strong></span>${btn('scan','Refresh','RefreshCw','secondary mini')}</div>
  <p class="small">In LM Studio, use <b>Developer → Start server</b> on <code>127.0.0.1:${data.port}</code>. Keep network sharing off.</p>
  <div class="stack" id="modelList"></div>
  <details><summary>LM Studio API token</summary><p class="small">Only if you turned on authentication in LM Studio. The token stays in PC memory until you close Relay.</p><br><input id="lmkey" aria-label="LM Studio API token" type="password" autocomplete="off" placeholder="Local API token"><br>${btn('scan','Use token & refresh','KeyRound')}</details>
  <div id="replyPanel"></div>`)}
  ${panel('voice',`${voiceControls('settings')}
    <div class="split"><strong>Dictation</strong>${btn('voiceModes','Manage modes','SlidersHorizontal','secondary mini')}</div>
    <p class="small">Hold Ctrl+Shift+Space to dictate. Release to transcribe.</p>`)}
  ${panel('system',named?'':(gpuPanel?.placeholder()||'')+
    (data.offline?'':btn('reflexSettings','Event reflexes','ListChecks','secondary')+btn('quickShareSettings','Quick Share','Share2','secondary')+btn('wakeServices','Wake a local service','Power','secondary')+btn('featurePacks','Feature Packs','Layers3','secondary')))}
  ${panel('privacy',`${named?'':`<details><summary>Personal greeting</summary>
    <label>Name on this PC<input id="displayName" maxlength="40" value="${esc(data.displayName||'')}" placeholder="Leave blank to hide your name"></label>
    ${btn('saveGreeting','Save greeting','Check','secondary mini')}
  </details>
  ${githubIssues&&data.pc&&!data.offline&&data.github&&!namedProject()?btn('github','GitHub issues','Link','secondary'):''}
  ${connections?btn('deviceConnections','Connections','Link','secondary'):''}
  ${btn('recoveryCenter','Recovery','Shield','secondary')}
  ${data.offline?'':btn('episodicSettings','Episodic memory','NotebookText','secondary')}
  <details><summary>Word, PDF and Slides copies</summary>
    <p class="small">Choose Create and save a copy in Word or Slides to write and verify one new document in Relay Files. Send keeps the draft available for review. Use Edit draft to export a PDF of your text. Copies can use attached Relay files.</p>
    <div class="split"><strong>${data.documentCopies?'Enabled':'Disabled'}</strong>${btn('documentAccess',data.documentCopies?'Turn off':'Enable','FileText','secondary mini')}</div>
  </details>
  <details><summary>Verified workbook copies</summary>
    <p class="small">Attach a parts log in CSV or XLSX format. When you ask for differences, Relay can save and verify a new workbook without another prompt. It opens the copy only if requested.</p>
    <div class="split"><strong>${data.workbookCopies?'Enabled':'Disabled'}</strong>${btn('workbookAccess',data.workbookCopies?'Turn off':'Enable','FileSpreadsheet','secondary mini')}</div>
  </details>`}
  <details><summary>Storage and privacy</summary><div class="stack"><p>Relay stores chat history, notes and files locally on this PC without separate encryption.</p><p>Drafts are saved in this browser. Sign out to clear drafts from this session. Avoid entering secrets.</p>
    ${named?'<p>Each project has its own chats, notes and files. Choose Personal for PC tools.</p>':`<p>A paired phone has its own chats and files. PC files and notes stay private. Never send anyone your pairing code.</p><p class="hint">${esc(data.folder)}</p>`}</div></details>
  <div class="split">${named?'':data.offline?'<span>Phone pairing is off</span>':btn('phone','Pair phone','Smartphone')}${btn('logout','Sign out here','Lock','mini')}</div>`)}</div></div>`,'settings');
  const select=index=>{
    for(const [i,[id]] of tabs.entries()){
      const current=i===index;
      const tab=$('settingsTab-'+id);
      tab.setAttribute('aria-selected',String(current));
      tab.tabIndex=current?0:-1;
      $('settingsPanel-'+id).hidden=!current;
    }
    $('settingsPanel-'+tabs[index][0]).parentElement?.scrollTo?.(0,0);
    $('settingsTab-'+tabs[index][0]).focus();
  };
  tabs.forEach(([id],index)=>{
    const tab=$('settingsTab-'+id);
    tab.onclick=()=>select(index);
    tab.onkeydown=event=>{
      const steps={ArrowUp:-1,ArrowDown:1,ArrowLeft:-1,ArrowRight:1};
      const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:
        event.key in steps?(index+steps[event.key]+tabs.length)%tabs.length:null;
      if(next===null)return;
      event.preventDefault();
      select(next);
    };
  });
  syncVoiceControls();
  appearance?.mount();replyStyle?.mount();if(!named)gpuPanel?.mount();if(!simple)loadModels()
}
async function performanceLab(op='status'){
  if(!ticket||namedProject()||(!data.pc&&!data.performanceShared))return;
  const session=ticket,scope=data.draftScope;
  if(liveDialog!=='performanceLab')popup('Performance Lab','<div id="performanceLabPanel" class="stack"></div>','performanceLab');
  const panel=$('performanceLabPanel');
  if(!panel||panel.busy)return;
  clearTimeout(panel.timer);
  panel.busy=true;
  const current=()=>panel.isConnected&&ticket===session&&data?.draftScope===scope&&liveDialog==='performanceLab';
  const previous=panel.querySelector('#labScenario')?.value;
  const body=op==='run'?{op,scenario:previous}:{op};
  const oldFocus=panel.contains(document.activeElement)?document.activeElement.dataset.id:null;
  try{
    const result=await api('performance-lab',body);
    if(!current())return;
    const state={idle:'Ready',queued:'Waiting for the idle GPU lane',running:'Measuring',
      complete:'Measured',cancelled:'Cancelled',interrupted:'Interrupted',unavailable:'Benchmark unavailable'};
    const unavailable={video:'Video unavailable. Check the isolated worker, installed models and free VRAM.',
      speech:'Speech unavailable. Check the installed voice and audio workers.',
      routes:'Routing benchmark unavailable. Check the resident Ora service.',
      chat:'Chat benchmark unavailable. Check the resident Ora service.'};
    const status=result.state==='unavailable'&&unavailable[result.scenario]?
      unavailable[result.scenario]:(state[result.state]||'Status unavailable');
    const measured=result.manage?result.runs?.[0]:result.recent;
    const metrics=measured?.metrics;
    const metric=(value,suffix='')=>Number.isFinite(value)?esc(value)+suffix:'Unavailable';
    const latency=metrics?'<dl class="stack"><div><dt>Median</dt><dd>'+metric(metrics.medianMs,' ms')+
      '</dd></div><div><dt>'+esc(result.metricLabel||'p95')+'</dt><dd>'+metric(metrics.p95Ms,' ms')+'</dd></div><div><dt>Quality checks</dt><dd>'+
      metric(metrics.passed)+' of '+metric(metrics.total)+'</dd></div>'+
      (metrics.chainsTotal?'<div><dt>Ordered chain checks</dt><dd>'+metric(metrics.chainsPassed)+' of '+metric(metrics.chainsTotal)+'</dd></div>':'')+
      (metrics.frames?'<div><dt>Decoded frames</dt><dd>'+metric(metrics.frames)+'</dd></div>':'')+'</dl>':'<p>No completed measurement.</p>';
    const compare=result.comparison;
    const health=measured&&result.manage?`<p>Peak VRAM ${metric(measured.peakVramMiB,' MiB')} · CPU ${metric(measured.peakCpuPercent,'%')} · RAM ${metric(measured.peakRamPercent,'%')}</p>
      <p>GPU temperature ${metric(measured.peakTempC,' °C')} · GPU power ${metric(measured.peakPowerW,' W')} · Queue wait ${metric(measured.queueMs,' ms')}</p>
      <details><summary>Measured configuration</summary><p>${esc(measured.model)} · ${esc(measured.system)} · ${esc(measured.gpu.join(', ')||'GPU counters unavailable')}</p>
      <p>Model settings ${esc(JSON.stringify(measured.config))}</p><p>Runtime ${esc(JSON.stringify(measured.runtime||{}))}</p><p>${esc(new Date(measured.completed*1000).toLocaleString())}</p></details>`:'';
    const action=(name,label)=>btn('performanceAct',label,'Activity','secondary',name);
    const active=result.state==='running'||result.state==='queued';
    panel.innerHTML=`<p role="status">${status}</p>${result.manage?`<label>Benchmark<select id="labScenario">
      ${Object.entries(result.scenarios).map(([id,label])=>`<option value="${esc(id)}" ${id===(previous||result.scenario)?'selected':''}>${esc(label)}</option>`).join('')}
      </select></label><div class="row wrap">${active?action('cancel','Cancel'):action('run','Run benchmark')}
      ${action('status','Refresh')}${result.canApply?action('apply','Apply measured profile'):''}
      ${result.canRestore?action('restore','Restore previous profile'):''}</div>`:''}
      ${latency}${health}${compare?`<p>Matched p95 ${metric(compare.p95BeforeMs,' ms')} → ${metric(compare.p95AfterMs,' ms')} · ${metric(compare.speedup,'×')}</p>`:''}`;
    if(oldFocus)Array.from(panel.querySelectorAll('[data-id]')).find(button=>button.dataset.id===oldFocus)?.focus();
    if(active)panel.timer=setTimeout(()=>{if(current())void performanceLab()},1800);
  }catch(error){
    if(current())panel.textContent=error.message;
  }finally{
    panel.busy=false;
  }
}
function personalize(){
  const identity=data?.identity;
  if(!data?.pc||namedProject()||!identity)return;
  const session=ticket,scope=data.draftScope;
  const names={active:'In progress',upcoming:'Upcoming',attention:'Attention',recent:'Recently completed',
    printer:'Printer',pc:'PC status',reports:'Verified reports'};
  let order=[...identity.cards],version=identity.version;
  popup('Personalize Relay',`<form id="identityForm" class="stack">
    <label>Assistant name<input name="alias" maxlength="32" value="${esc(identity.alias)}" placeholder="Relay"></label>
    <fieldset><legend>Today card order</legend><ol id="identityCards" class="stack"></ol></fieldset>
    <div class="row wrap"><button type="submit" class="primary">Save personalization</button>
      <button type="button" id="resetIdentity" class="secondary">Reset name and cards</button></div>
    <p id="identityStatus" class="small" role="status"></p>
  </form><div class="row wrap">${btn('settingsSimple','Appearance','Palette','secondary')}
    ${btn('settingsVoice','Voice settings','Mic','secondary')}
    ${btn('settingsAdvanced','Reply style','SlidersHorizontal','secondary')}</div>`,'personalize');
  const form=$('identityForm'),list=$('identityCards'),status=$('identityStatus');
  const current=()=>form.isConnected&&ticket===session&&data?.draftScope===scope&&liveDialog==='personalize';
  function render(){
    list.innerHTML=order.map((id,index)=>`<li><div class="split"><span>${names[id]}</span>
      <div class="row wrap"><button type="button" class="secondary mini" data-card="${id}" data-shift="-1"
        aria-label="Move ${names[id]} up" ${index===0?'disabled':''}>Up</button>
      <button type="button" class="secondary mini" data-card="${id}" data-shift="1"
        aria-label="Move ${names[id]} down" ${index===order.length-1?'disabled':''}>Down</button></div></div></li>`).join('');
  }
  list.onclick=event=>{
    const button=event.target.closest('button[data-card]');
    if(!button||!current()||button.disabled)return;
    const {card,shift}=button.dataset,index=order.indexOf(card),next=index+Number(shift);
    if(index<0||next<0||next>=order.length)return;
    [order[index],order[next]]=[order[next],order[index]];
    render();
    (list.querySelector(`[data-card="${card}"][data-shift="${shift}"]:not(:disabled)`)||
      list.querySelector(`[data-card="${card}"]:not(:disabled)`))?.focus();
  };
  const save=form.querySelector('button[type="submit"]'),reset=$('resetIdentity');
  const write=async(op)=>{
    if(!current()||save.disabled)return;
    save.disabled=true;reset.disabled=true;
    try{
      const request=op==='save'?{op,version,alias:form.elements.alias.value.trim(),cards:order}:{op,version};
      const identity=await api('personal-identity',request);
      if(!current())return;
      data.identity=identity;
      version=identity.version;order=[...identity.cards];form.elements.alias.value=identity.alias;render();
      status.textContent=op==='save'?'Personalization saved.':'Name and card order reset.';
      if(view==='today')await today?.sync(true);
    }catch(error){if(current())status.textContent=error.message}
    finally{save.disabled=false;reset.disabled=false}
  };
  form.onsubmit=event=>{event.preventDefault();return write('save')};
  reset.onclick=()=>write('reset');
  render();
}
function phones(origin=data.origin){
  const phones=data.devices.map(x=>`<div class="split"><p class="small">Paired ${when(x.created)}<br>Expires ${when(x.expires)}<br>Saved Personal facts ${x.savedMemory?'shared':'private'}</p><div class="row wrap">${btn('pairMemory',x.savedMemory?'Stop sharing facts':'Share saved facts','BookOpen','secondary mini',x.id)}${appearance?.shareable()?btn('pairAppearance',x.appearanceShared?'Stop sharing appearance':'Share appearance','Palette','secondary mini',x.id):''}${btn('pairPerformance',x.performanceShared?'Stop sharing benchmarks':'Share benchmark summary','Activity','secondary mini',x.id)}${btn('revoke','Disconnect','X','secondary mini danger',x.id)}</div></div>`).join('');
  popup('Pair your phone',`<ol class="sub">
    <li>Install <a href="https://tailscale.com/download" target="_blank" rel="noreferrer">Tailscale</a> on your PC and phone. Connect both using the same private account.</li>
    <li>Start private phone access below and approve Serve and HTTPS if prompted. If you run <b>Phone.cmd</b> manually, keep its window open and paste the confirmed address here.</li>
    <li>Create a code and scan the QR with your iPhone camera.</li>
  </ol>
  ${localRelay&&data.pc&&!data.offline?`<div class="phone-setup">
    ${btn('startPhone','Start Phone.cmd','Smartphone','secondary')}
    <span id="phoneSetupStatus" class="small" role="status"></span>
    <a id="phoneSetupApproval" href="#" target="_blank" rel="noopener noreferrer" hidden>Approve Tailscale Serve</a>
  </div>`:''}
  <label>Private Tailscale address<input type="url" id="origin" autocapitalize="none" spellcheck="false" placeholder="https://your-pc.your-network.ts.net" value="${esc(origin)}"></label>
  ${btn('pair','Create pairing code','Smartphone','primary')}
  <div id="qr"></div>
  <p class="hint">Only pair a phone you trust. Each pairing has its own chats and files. It can review its own actions. Keep the PC awake. Tailscale HTTPS publishes your device’s DNS name in certificate logs.</p>
  <h3>Paired browsers</h3><p class="small">Share saved Personal facts only with a browser you trust. It can recall those facts in Chat while Personal memory is on. Share appearance separately to send the current theme and accent, assistant name and Today card order. Its files and chat history stay separate.</p>${phones||'<p class="small">No other browsers connected.</p>'}${btn('refreshPhone','Refresh devices','RefreshCw','secondary')}`,'phones')
}
async function startPhone(button){
  const field=$('origin'),status=$('phoneSetupStatus'),approval=$('phoneSetupApproval');
  const open=()=>status.isConnected&&$('dialog').open&&liveDialog==='phones';
  button.disabled=true;
  status.textContent='Starting Tailscale Serve…';
  approval.hidden=true;
  try{
    let progress=await api('system/phone-setup',{start:true});
    while(open()){
      if(progress.state==='ready'){
        field.value=progress.origin;
        approval.hidden=true;
        status.textContent='Private address ready. Create a pairing code to continue.';
        return;
      }
      if(progress.state==='failed'){
        approval.hidden=true;
        status.textContent=progress.message;
        return;
      }
      if(progress.state==='approval'&&['https://tailscale.com','https://login.tailscale.com'].includes(new URL(progress.approval).origin)){
        approval.href=progress.approval;
        approval.hidden=false;
        status.textContent='Approve Serve in Tailscale. Relay will fill in the address when it is ready.';
      }
      await new Promise(resolve=>setTimeout(resolve,1000));
      if(open())progress=await api('system/phone-setup');
    }
  }catch(error){
    if(open())status.textContent=error.message;
  }finally{
    if(button.isConnected)button.disabled=false;
  }
}
async function makeQR(){
  const result=$('qr'),origin=$('origin').value.trim();
  let url;
  try{url=new URL(origin)}catch{throw Error('Paste the private HTTPS address shown by Phone.cmd.')}
  const r=await api('pair',{origin});
  if(!result.isConnected)return;
  const link=url.protocol==='https:'&&tailnetHost.test(url.hostname)&&!url.username&&!url.password
    ?`<p class="small">Open <a href="${esc(url.origin)}" target="_blank" rel="noreferrer">${esc(url.origin)}</a> on your iPhone and enter the code.</p>`:'';
  result.innerHTML=`<div class="stack"><img class="qr" alt="Scan to pair your phone" src="${r.qr}"><p class="pin">${esc(r.code.slice(0,5))} ${esc(r.code.slice(5))}</p><p class="small">Single use. Expires in five minutes at ${when(r.expires)}.</p>${link}${btn('endPair','Invalidate code','X')}</div>`;
  result.scrollIntoView({block:'nearest'});
}
const pickMode=(k,a='choose')=>`<button class="opt" data-do="${a}" data-id="${k}" aria-pressed="${mode===k}">${tile(modes[k][1])}<span class="grow">${modes[k][0]}<small>${k==='comfy'&&autoComfy()?'Create images or videos on your PC from a prompt.':modes[k][2]}</small></span>${I(mode===k?'Check':'ChevronRight')}</button>`;
function modesDialog(title,ids){
  const repository=ids.includes('chat')&&connections?.coding?.()?pickMode('code','connections'):'';
  if(autoRoute()&&ids.includes('chat')){
    const automatic=mode==='chat'&&!plainChat&&!capability;
    return popup('Tools and voice',`<div>${talkOption()}<button class="opt" data-do="choose" data-id="chat" aria-pressed="${automatic}">
      ${tile('Layers3')}<span class="grow">${automatic?'Automatic routing':'Use Auto'}<small>Relay chooses tools for each request.</small></span>
      ${I(automatic?'Check':'ChevronRight')}</button>
      <button class="opt" data-do="choose" data-id="${plainChatChoice}" aria-pressed="${plainChat}">
      ${tile('MessageSquare')}<span class="grow">Chat<small>Ask questions or work with attachments without automatic tool selection.</small></span>
      ${I(plainChat?'Check':'ChevronRight')}</button>${repository}</div>
      <details ${mode==='chat'?'':'open'}><summary>Choose a tool for this chat</summary>
      ${ids.filter(k=>k!=='chat').map(k=>pickMode(k)).join('')}</details>`);
  }
  popup(title,'<div>'+(ids.includes('chat')?talkOption():'')+ids.map(k=>pickMode(k)).join('')+repository+'</div>')
}
function pcTask(){
  popup('Run a PC task',`<div>${talkOption()}${pickMode('agent','taskmode')}${liveAvailable()?pickMode('live','taskmode'):''}${data.pc?pickMode('desktop','taskmode'):''}${modeChoices().includes('comfy')?pickMode('comfy','taskmode'):''}${personalPC()?pickMode('music','taskmode'):''}</div>
  <h3>Try a Windows action</h3><p class="sub">These work without a model. Relay will ask for approval first.</p>
  <div class="row wrap">${btn('launch','Calculator','Calculator','secondary','Calculator')}${btn('launch','Notepad','FileText','secondary','Notepad')}${btn('launch','Files folder','FolderOpen','secondary','Files folder')}</div>`)
}
function comfy(){
  let paths=data.workflows.map(f=>f.name);
  popup(autoComfy()?'Custom ComfyUI workflow':'ComfyUI',`<p class="sub">Relay prepares a prompt for a trusted workflow on your PC. You can review it before it goes to ComfyUI.</p>
    ${paths.length?`<label>Local workflow<select id="flow">${opts(paths,option)}</select></label>${btn('flow','Use this workflow','Check','primary')}`:
      autoComfy()?'<p class="hint">No custom workflows found. Choose Image, Text to video, Image to video or Cinematic clip in the composer to render automatically.</p>':'<p class="hint">No workflows found. Add a workflow on your PC first.</p>'}
    <details ${paths.length||autoComfy()?'':'open'}><summary>Connect a workflow</summary><ol><li>Use one SaveImage output. Set the positive CLIPTextEncode or TextOverlay text to exactly <code>{{prompt}}</code>. A TextOverlay card uses your exact message as the label.</li>
    <li>Save your own trusted workflow in API format. Put the JSON file in <code>%LOCALAPPDATA%\\RelayPC\\Workflows</code>.</li>
    <li>Run ComfyUI locally on port 8188. Refresh here and choose your file.</li></ol></details>
    <p class="small">Use a supported local template with one image. Relay verifies the result in Relay Files. Stop ends Relay’s checks. ComfyUI may keep rendering.</p>${btn('refreshComfy','Refresh list','RefreshCw')}`);
}
function schedule(){
  const t=new Date(due?due*1000:Date.now()+3600000);
  const local=new Date(t.getTime()-t.getTimezoneOffset()*60000).toISOString().slice(0,16);
  popup('Schedule this task',`<label>Start time on this device<input type="datetime-local" id="timed" value="${local}"></label><p class="sub">Set a time, then send the request. The PC must be awake with Relay and LM Studio running. Missed tasks start when Relay reopens.</p><p class="hint">One-time schedule. File saves and PC actions still wait for your approval.</p>${btn('setTime','Set time','CalendarClock','primary')}${due?btn('unschedule','Remove schedule','X'):''}`)
}
function attach(screenshot=false){
  const help=movieRender()?`<p class="hint">${movieFileHint} Each file can be up to 8 MB.</p>
    <p class="small">Uploads stay in Relay Files. Images fill empty shots in order. Use Shot references to change them.</p>`:
    `<p class="hint">Paste a screenshot with Ctrl+V, drop files into your message, or choose files below. Relay supports PNG, JPEG, WebP, GIF and BMP. For animations, it reads the first frame.</p>
    <p class="small">Attach up to four trusted files, 8 MB each. Uploads stay in ${namedProject()?'this project':'Relay Files'}. Documents include Word, Excel, PowerPoint, text PDF, CSV, TSV, TXT, MD, LOG and JSON. Text previews share an 18,000-character limit.</p>`;
  popup(screenshot?'Attach a screenshot':'Attach files',`${screenshot?'<p>Take a screenshot with your device, then paste it into Chat or choose the image file below.</p>':''}${help}
  ${btn('upload','Upload from this device','Upload','primary')}
  ${data.pc&&videoFrame&&['chat','agent'].includes(mode)&&!branchDraft?btn('videoFrame','Choose a video frame','Image'):''}
  <p id="attachProgress" class="small" role="status" aria-atomic="true"></p>
    ${data.pc&&!namedProject()?btn('accessPicker','Browse PC files and permissions','HardDrive'):''}
  ${previousSources?.markup()||''}
  <div class="split"><strong>${namedProject()?'Project files':'Relay Files'}</strong>${btn('close','Done','Check','secondary mini')}</div>${fileRows(true)}`,'attach')
  previousSources?.mount();
  showPreviews();
}
function setComposerTools(open){
  $('box').classList.toggle('composer-tools-open',open);
  $('composerToolsToggle').setAttribute('aria-expanded',String(open));
}
function setComposerMinimized(minimized){
  $('box').classList.toggle('composer-minimized',minimized);
  const toggle=$('composerMinimize');
  toggle.setAttribute('aria-expanded',String(!minimized));
  toggle.setAttribute('aria-label',minimized?'Expand composer':'Minimize composer');
  if(minimized)setComposerTools(false);
}
$('composerToolsToggle').addEventListener('click',()=>{
  setComposerTools($('composerToolsToggle').getAttribute('aria-expanded')!=='true');
});
$('composerMinimize').addEventListener('click',()=>{
  setComposerMinimized(!$('box').classList.contains('composer-minimized'));
});
$('box').addEventListener('keydown',event=>{
  if(event.key==='Escape'&&$('box').classList.contains('composer-tools-open')){
    event.stopPropagation();
    setComposerTools(false);
    $('composerToolsToggle').focus();
  }
});
function sizeMobilePrompt(){
  const prompt=$('prompt');
  if(!prompt.style)return;
  prompt.style.height='';
  if(matchMedia('(max-width:640px)').matches&&prompt.value){
    prompt.style.height=prompt.scrollHeight+'px';
  }
}

async function submit(options={}){
  const started=globalThis.performance?.now();
  if(voice.active||changingProject||!data)return;
  const live=mode==='live'&&!options.mode;
  const kind=live?'desktop':options.mode||mode;
  if(live){
    if(!options.startLive||busy||!liveAvailable()||!composing())return;
    checkDesktopDraft();
    if(!desktopWindow?.id||!['guide','act'].includes(desktopWindow.liveKind)||desktopWindow.epoch!==data.desktopEpoch
       ||desktopWindow.topic!==current||desktopWindow.expires<=Date.now()||desktopAccess){
      desktopWindow=null;renderComposer();return pickDesktop();
    }
  }
  if(namedProject()&&(kind!=='chat'||due||option))throw Error('Choose Personal for PC tools and scheduled tasks.');
  let p=options.prompt||$('prompt').value.trim();
  if(!p&&['chat','agent'].includes(options.mode||mode)){
    const count=files.filter(isImage).length+pcFiles.request().targets.filter(f=>isImage(f.path)).length;
    if(count)p=count===1?'Analyze the attached image.':'Analyze the attached images.';
  }
  if(!p){$('prompt').focus();return}
  if(busy||isUploading||visiblePendingTurn()?.topic)return;
  if(!options.prompt&&capability==='code')return submitCodingCapability(p);
  const route=canRoute()&&kind==='chat'&&!options.mode&&!options.prompt;
  if(!data.model&&!route&&!['launch','desktop','comfy','music'].includes(kind)&&!offerCalculation()&&!(offerWorkbook()&&p===printLogPrompt())){if(data.pc)settings();else notify('Select a model on the PC first.');return}
  if(kind==='music'){
    if(!canUsePersonalTools()||files.length)throw Error('Use Create music in Personal without attachments, links or a schedule.');
    if(data.aceMusic!==true)throw Error(aceSetup);
    if(p.length>2000)throw Error('Keep the music description to 2,000 characters or fewer.');
    if(!Number.isInteger(Number(musicSeconds))||Number(musicSeconds)<5||Number(musicSeconds)>600)
      throw Error('Choose a whole number of seconds from 5 to 600.');
    if(musicLyrics.length>6000)throw Error('Keep the lyrics to 6,000 characters or fewer.');
  }
  if(kind==='comfy'&&!option){comfy();return}
  if(!movieRender()&&files.length>4)throw Error('Keep up to four files or return to Cinematic clip.');
  if(kind==='comfy'&&renderTypes.has(option)){
    if(!autoComfy())throw Error('Automatic rendering is unavailable. Check your PC connection.');
    if(due)throw Error('Remove the scheduled time before rendering. Automatic renders run immediately.');
    if(p.length>4000&&option!=='auto-movie'&&option!=='auto-video')throw Error('Keep the image or video prompt to 4,000 characters or fewer.');
    if(chatLinks.ids().length||pcFiles.request().targets.length)throw Error('Remove chat links and PC file references before rendering.');
    if(option==='auto-movie'){
      if(aceScore(movieScore)&&data.aceMusic!==true)throw Error(aceSetup);
      const problem=syncMovieFiles();
      if(problem)throw Error(problem);
      if(shotFrames[5]&&!/^[ \t]*shot 6[ \t]*:[ \t]*\S/im.test(p))
        throw Error('Add a Shot 6: line to your storyboard or remove the sixth reference.');
    }else if(option==='auto-animate'){
      if(files.length>1||files.some(name=>!frameImage(name)))throw Error('Choose one PNG, JPEG or WebP, or remove attachments to choose a first frame.');
      const problem=!files.length&&!generateFrame&&recentFrame().problem;
      if(problem)throw Error(problem);
    }else if(files.length)throw Error('To animate an image, choose Image to video. For a text prompt, remove attachments.');
  }
  if(kind==='desktop'&&!live){
    checkDesktopDraft();
    if(!desktopWindow||desktopWindow.topic!==current||desktopWindow.expires<=Date.now()
      ||(entireDesktop(desktopWindow)&&!desktopWindow.armed&&!hasDesktopAccess())){
      desktopWindow=null;renderComposer();return pickDesktop();
    }
  }
  const windowChoice=kind==='desktop'?desktopWindow:null;
  const epoch=data.desktopEpoch;
  const conversation=windowChoice?.talk===true&&canTalk();
  const talk=conversation||(live&&gameTalkOnly()&&windowChoice.gameTalk===true&&gameOffer()==='offer');
  if(talk&&talkPanel)throw Error('End the floating conversation before turning on voice for just one task.');
  let preparing=talk,keepMic=false,turn,restoreInput;
  // Only an explicit opt-in can create a grant. Later requests must match a live server grant.
  const desktopAuto=live?'live':windowChoice?.armed?true:hasDesktopAccess()?'continue':undefined;
  busy=true;renderComposer();
  try{
    const body=kind==='music'
      ?{prompt:p,mode:kind,topic:current,musicSeconds:Number(musicSeconds),musicLyrics:musicLyrics.trim()}
      :windowChoice
      ?{prompt:p,mode:kind,topic:current,window:windowChoice.id,desktopAuto,
        ...(live?{desktopLive:true,desktopEpoch:windowChoice.epoch,desktopGuide:windowChoice.liveKind!=='act'}:{}),
        ...(entireDesktop(windowChoice)?{desktopScope:'entire'}:{}),
        ...(windowChoice.armed&&windowChoice.remembered?{desktopRemember:true}:{})}
      :{prompt:p,mode,option,due,files,topic:current,links:chatLinks.ids(),...pcFiles.request(),...options};
    if(kind==='desktop'&&windowChoice)body.skillReview=skills?.desktopReview(p);
    if(kind==='comfy'&&videoRender()){
      if(videoSeconds)body.videoSeconds=videoSeconds;
      if(option==='auto-animate'&&generateFrame&&!files.length)body.generateFrame=true;
    }
    if(kind==='comfy'&&movieRender()){
      body.files=[...new Set(files)];
      // Keep the selected model and retry identity stable if the local inventory changes.
      body.movieQuality=movieQuality||'standard';
      if(shotFrames.some(Boolean))body.shotFrames=shotFrames.slice(0,shotFrames[5]?6:5);
      if(movieScore&&!body.files.some(soundtrack))body.movieScore=movieScore;
      if(narratedScore(body.movieScore))body.movieVoice=movieVoice;
      if(reuseMovie&&reuseMovie===previousMovie())body.reuseMovie=reuseMovie;
    }
    const exactSources=previousSources?.request(body.files,!options.prompt)||[];
    if(exactSources.length)body.previousSources=exactSources;
    if(namedProject()){
      delete body.draft;delete body.targets;delete body.due;delete body.option;
      if(data.projectSkills&&kind==='chat'&&!plainChat&&!branchDraft&&!body.links?.length&&!options.prompt&&!exactSources.length)body.skillAuto=true;
    }
    // If the acknowledgment was lost, the unchanged draft identifies the same request.
    if(data.pc&&['docx','pptx'].includes(kind)){
      body.saveCopy=options.saveCopy===true;
      if(body.saveCopy){
        if(!offerDocument())throw Error('Use Word or Slides with only Relay Files attached.');
        delete body.draft;
      }
    }
    if(ignoreStyle&&data.pc&&['chat','agent'].includes(kind))body.ignoreStyle=true;
    if(branchDraft){
      if(kind!=='chat'||options.prompt)throw Error('Remove the branch history before changing modes.');
      body.branch={id:branchDraft.id,include:branchDraft.include};
      delete body.draft;
    }
    const owner=data;
    const copy=(offerWorkbook()||body.saveCopy)&&!windowChoice;
    const render=kind==='music'||kind==='comfy'&&automaticRender();
    const simple=!windowChoice&&!due&&!option&&(!pcFiles.hasGrant||body.saveCopy)&&!body.targets?.length;
    if((simple&&(copy||data.draftScope))||(render&&!pcFiles.hasGrant)){
      // A fresh page generates a new, unused folder-picker ID. Omit it for
      // grant-free submissions so an acknowledgement lost across a restart
      // resolves to the original job in the server's request ledger.
      delete body.draft;
    }
    if(!options.prompt)Object.assign(body,assistantProfiles?.request(body));
    if(route){
      body.autoRoute=true;
      // Routed modes can have stricter payloads. Keep only populated Chat fields.
      for(const key of ['option','due','files','links','targets']){
        if(!body[key]||Array.isArray(body[key])&&!body[key].length)delete body[key];
      }
      if(!pcFiles.hasGrant)delete body.draft;
    }
    // An ordinary Chat can create an Office copy or render. Reuse its request
    // ID on a retry even when the browser cannot save local drafts.
    const tracked=copy||route||render||exactSources.length>0;
    const content=tracked?JSON.stringify(body):null;
    const pending=tracked&&copySubmission?.content===content?copySubmission.id:null;
    // Draft revisions omit render settings. A change of quality, shot order, score or voice
    // is a distinct submission even when the text and filenames are identical.
    const receipt=options.prompt?null:saveDraft(render?null:pending);
    if(tracked){
      const id=pending||(!render&&!exactSources.length&&receipt?.revision)||Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
      copySubmission={content,id};
      body.requestId=id;
    }else if(receipt&&simple)body.requestId=receipt.revision;
    const input=$('prompt'),draftText=input.value;
    turn=showPendingTurn(p,kind);
    if(!options.prompt)input.value='';
    const session=ticket,page=pageGeneration;
    const signature=()=>JSON.stringify([view,current,mode,files,$('prompt').value,due,option,
      mode==='music'?[musicSeconds,musicLyrics]:movieRender()?[shotFrames,movieQuality,movieScore,movieVoice,reuseMovie]:null,
      chatLinks.ids(),pcFiles.request(),branchDraft]);
    const sent=signature();
    restoreInput=()=>{
      if(!options.prompt&&ticket===session&&page===pageGeneration&&sent===signature())input.value=draftText;
    };
    if(talk){
      // Request permission in the user's send gesture before another app
      // takes focus. A late permission response cannot launch a changed task.
      readAloud?.stop();
      await gameTalk.prepare(conversation?{desktop:true}:undefined);
      if(!data||ticket!==session||page!==pageGeneration||sent!==signature()||
        desktopWindow!==windowChoice||epoch!==data.desktopEpoch||windowChoice.expires<=Date.now()||
        !gameTalk.active||(conversation?!windowChoice.talk||!canTalk():!windowChoice.gameTalk||gameOffer(p)!=='offer'))
        throw Error('The task changed. Check the prompt and desktop access before starting.');
      preparing=false;
    }
    let res=await api('submit',body);
    if(res.needsDesktop&&!res.id){
      // A fresh Chat request can authorize only this exact task. A delayed
      // response must never elevate edited text or a different conversation.
      const unchanged=()=>body.autoRoute&&data&&ticket===session&&epoch&&epoch===data.desktopEpoch&&
        page===pageGeneration&&!changingProject&&canRoute()&&sent===signature();
      if(!unchanged())throw Error('The request changed before desktop access could be approved.');
      if(!confirm('Allow Relay to use the entire desktop for this request? It can open programs, click and type. Press Escape to stop.'))
        throw Error('Desktop access was declined. The task did not start.');
      if(!unchanged())throw Error('The request changed before desktop access could be approved.');
      res=await api('submit',{...body,allowDesktopOnce:true,allowDesktopEpoch:epoch});
      if(res.needsDesktop&&!res.id)throw Error('Desktop access changed. Review your request and try again.');
    }
    if(!res.topic)throw Error('Relay did not confirm this request. Check Tasks before sending it again.');
    setComposerTools(false);
    restoreInput=null;
    if(live&&windowChoice===desktopWindow)desktopWindow=null;
    if(receipt)drafts.acknowledge(owner,receipt);
    if(!data||ticket!==session)return;
    if(page!==pageGeneration||sent!==signature()){
      const status='Request accepted. Your newer edits are still here. Check Tasks for the result.';
      if(turn&&turn===visiblePendingTurn())pendingStatus(turn,status);
      notify(status);tick(0);
      return;
    }
    if(windowChoice&&windowChoice===desktopWindow){
      if(entireDesktop(windowChoice))desktopWindow=null; // Only the server may restore this grant.
      else{windowChoice.topic=res.topic;windowChoice.expires=Date.now()+desktopLifetime;windowChoice.bound=true;windowChoice.armed=false}
    }
    if(turn){turn.id=res.id;turn.topic=res.topic}
    if(Number.isFinite(started))helpPaint={id:res.id,start:started};
    // Once accepted, a refresh error must never turn this back into a fresh send.
    if(!options.prompt)rememberOverride(res.topic);
    closePop();
    if(!options.prompt){
      resetDraft();editingDraft=false;drafts?.leave();
      renderComposer();
    }
    if(talk)gameTalk.bind(res.id);
    try{
      await navigate('chat',res.topic,false,talk?res.id:null);
      keepMic=talk&&res.id&&res.id===gameTalk.id;
      await refresh(false,true);
    }catch{
      if(turn&&turn===visiblePendingTurn())
        pendingStatus(turn,'Request accepted. Reconnecting for the response…');
      if(session===ticket)notify('Request accepted. Check Tasks for progress when Relay reconnects.');
    }finally{
      if(session===ticket)tick(0);
    }
  }catch(error){
    restoreInput?.();
    if(!preparing){
      if((live||entireDesktop(windowChoice))&&windowChoice===desktopWindow)desktopWindow=null;
      else if(windowChoice)windowChoice.armed=false;
      if(windowChoice&&desktopAuto&&ticket&&view==='chat')await updateChat(true).catch(()=>{});
    }
    if(!turn||turn!==visiblePendingTurn())throw error;
    closePop();
    const message=error.message||'Could not send this request.';
    pendingStatus(turn,message,true);
    paintPendingTurn();
    notify(message);
  }finally{
    if(talk&&!keepMic)gameTalk.stop();
    if(conversation)delete windowChoice.talk;
    if(turn&&turn!==visiblePendingTurn())removePendingTurn(turn);
    busy=false;
    if(ticket&&data&&['new','chat'].includes(view))renderComposer();
    else $('send').disabled=false;
  }
}
function useFile(name){
  if(desktopMode()||mode==='music')throw Error('Switch to Chat or Agent to attach a file.');
  if(data.files.some(f=>f.name===name&&oversizedTrack(f)))throw Error('WAV attachments must be 8 MB or smaller.');
  if(files.includes(name)){
    files=files.filter(x=>x!==name);
    previousSources?.forget(name);
  }else if(files.length+pcFiles.request().targets.length<(movieRender()?shotFrames.length+1:4))files.push(name);
  else throw Error(movieRender()?movieFileHint:'Attach up to four files.');
  if(frameImage(name))frameChanged();
  saveDraft();
  renderComposer();
}
function focusPrompt(){if(matchMedia('(min-width:750px)').matches)$('prompt').focus()}
$('prompt').addEventListener('keydown',e=>{
  if(!e.shiftKey&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&!e.isComposing&&
     (e.key==='Tab'||e.key==='Enter')&&acceptFollowUp(currentFollowUp())){
    e.preventDefault();
    return;
  }
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&matchMedia('(pointer:fine)').matches){
    e.preventDefault();
    if(mode==='live')return $('startLive').focus();
    submit().catch(e=>notify(e.message))
  }
});
function clearWorkspaceTransferStatus(){
  $('workspaceUploadStatus').textContent='';
  $('workspaceDownloadStatus').textContent='';
}
function workspaceTransferStatus(id){
  if(view!=='files')return;
  const page=pageGeneration,session=ticket;
  return message=>{
    if(view==='files'&&page===pageGeneration&&session===ticket)$(id).textContent=message;
  };
}
let uploadController;
function stopUpload(){
  uploadController?.abort();
  uploadController=null;isUploading=false;
  $('uploadStatus').hidden=true;
  if($('attachProgress'))$('attachProgress').textContent='';
  $('box').classList.remove('file-drop');
  $('send').disabled=busy;
}
const imageTypes={'image/png':'png','image/x-png':'png','image/jpeg':'jpg','image/jpg':'jpg','image/pjpeg':'jpg','image/webp':'webp','image/gif':'gif','image/bmp':'bmp','image/x-ms-bmp':'bmp'};
function imageHeader(h){
  if(h.startsWith('\x89PNG'))return 'png';
  if(h.startsWith('\xff\xd8\xff'))return 'jpg';
  if(h.startsWith('GIF8'))return 'gif';
  if(h.startsWith('BM'))return 'bmp';
  if(h.startsWith('RIFF')&&h.slice(8)==='WEBP')return 'webp';
}
async function uploadName(file,paste){
  const name=(file.name||'').trim(),type=(file.type||'').toLowerCase();
  let ext=imageTypes[type];
  if(!ext&&!isImage(name)&&(paste||!name)&&file.slice){
    // A copied bitmap can lack a useful name and MIME type. Only inspect its header.
    const h=String.fromCharCode(...new Uint8Array(await file.slice(0,12).arrayBuffer()));
    ext=imageHeader(h);
  }
  if(!ext&&!isImage(name)){
    if(paste||type.startsWith('image/'))throw Error('Use a PNG, JPEG, WebP, GIF or BMP image.');
    return name;
  }
  const suffix=name.split('.').pop().toLowerCase().replace(/^jpeg$/,'jpg');
  if(isImage(name)&&(!ext||suffix===ext)&&!/^\.|^(?:CON|PRN|AUX|NUL|COM\d|LPT\d) *\.|[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]/i.test(name))return name;
  return 'Screenshot-'+Date.now()+'.'+(ext||suffix);
}
async function uploadFiles(batch,paste=false,imageURL=''){
  if((!batch.length&&!imageURL)||!data||voice.active||busy)return;
  if(imageURL&&!personalPC())return notify('Drop a local image file here. Web images need Personal on the online PC.');
  batch=[...new Set(batch)];
  if(isUploading){notify('Wait for the current upload to finish.');return}
  const workspaceStatus=workspaceTransferStatus('workspaceUploadStatus'),justStore=Boolean(workspaceStatus);
  if(!justStore&&(desktopMode()||mode==='music')){notify('Switch to Chat or Agent to attach a file.');return}
  if(!justStore&&branchDraft)return notify('Remove the branch history before attaching files.');
  if(!justStore&&$('compose').hidden)return;
  const controller=uploadController=new AbortController();
  const {signal}=controller;
  isUploading=true;$('send').disabled=true;
  const status=$('uploadStatus'),attachment=liveDialog==='attach'?$('attachProgress'):null;
  const sameAttachment=()=>attachment&&liveDialog==='attach'&&$('attachProgress')===attachment;
  let completed=0;
  if(sameAttachment())$('msg').textContent='';
  try{
    const existing=justStore?0:files.length+pcFiles.request().targets.length;
    const movie=!justStore&&movieRender();
    if(batch.length+existing+(imageURL?1:0)>(movie?shotFrames.length+1:4))
      throw Error(justStore?'Upload up to four files at a time.':movie?movieFileHint:'Attach up to four files in total, including PC files.');
    if(batch.some(f=>f.size>8388608))throw Error('Each file must be 8 MB or smaller.');
    if(batch.some(f=>!f.size))throw Error('Choose a nonempty file.');
    const names=await Promise.all(batch.map(f=>uploadName(f,paste)));
    for(const [i,file] of (imageURL?[null]:batch).entries()){
      if(signal.aborted)return;
      status.textContent=imageURL?'Checking web image…':'Uploading '+(i+1)+' of '+batch.length+'…';
      status.hidden=justStore;
      workspaceStatus?.(status.textContent);
      if(sameAttachment())attachment.textContent=status.textContent;
      const result=imageURL?await api('drop_image',{url:imageURL},null,signal):
        await api('upload?name='+encodeURIComponent(names[i]),{},file,signal);
      if(signal.aborted)return;
      if(imageURL&&!isImage(result.name))throw Error('Could not verify the image. Try dragging a saved image file.');
      previews.delete(result.name);
      if(!justStore&&!files.includes(result.name))useFile(result.name);
      completed++;
    }
    if(sameAttachment())closePop();
    if(justStore)workspaceStatus(completed+' '+(completed===1?'file':'files')+' saved '+(namedProject()?'to this project.':'to Relay Files.'));
    else if(!liveDialog)notify('Attached to this message.');
  }catch(e){
    if(!signal.aborted){
      const detail=e.name==='TypeError'?'Upload failed. Check the Relay connection.':e.message;
      const partial=completed?completed+' of '+batch.length+' files '+(justStore?'saved. ':'attached. '):'';
      if(justStore)workspaceStatus(partial+detail);
      else if(!liveDialog||sameAttachment())notify(partial+detail);
    }
  }finally{
    if(!signal.aborted){
      const button=justStore?$('page').querySelector?.('[data-do="upload"]'):null;
      const returnFocus=button&&document.activeElement===button;
      const page=pageGeneration,session=ticket;
      stopUpload();
      await refresh(true).catch(e=>notify(e.message));
      if(returnFocus&&!button.isConnected&&page===pageGeneration&&session===ticket&&document.activeElement===document.body)
        $('page').querySelector?.('[data-do="upload"]')?.focus({preventScroll:true});
      if(!justStore&&editingDraft)saveDraft();
    }
  }
}
$('pick').addEventListener('change',()=>{
  const batch=Array.from($('pick').files);$('pick').value='';
  return uploadFiles(batch);
});
$('cameraPick')?.addEventListener('change',event=>{
  const input=event.target,batch=Array.from(input.files);
  input.value='';
  return uploadFiles(batch);
});
function composing(){
  return data&&!voice.active&&!$('compose').hidden&&!document.querySelector?.('dialog.voice-editor[open]')&&(!$('dialog').open||liveDialog==='attach');
}
let screenCapture=null;
function stopScreenCapture(){
  screenCapture?.abort();
  screenCapture=null;
}
async function captureScreenshot(){
  if(!composing()||desktopMode()||mode==='music'||branchDraft||busy||isUploading||screenCapture)return;
  if(!data.pc||!navigator.mediaDevices?.getDisplayMedia){
    attach(true);
    return;
  }
  const controller=screenCapture=new AbortController();
  const {signal}=controller,session=ticket,page=pageGeneration;
  let stream,timeout;
  const video=document.createElement('video');
  video.muted=true;
  video.playsInline=true;
  $('captureScreen').disabled=true;
  try{
    stream=await navigator.mediaDevices.getDisplayMedia({video:true,audio:false});
    if(signal.aborted)return;
    signal.addEventListener('abort',()=>stream.getTracks().forEach(track=>track.stop()),{once:true});
    video.srcObject=stream;
    const frame=new Promise((resolve,reject)=>{
      video.addEventListener('loadeddata',resolve,{once:true,signal});
      signal.addEventListener('abort',resolve,{once:true});
      timeout=setTimeout(()=>reject(Error('The chosen screen did not provide a frame.')),5000);
    });
    await Promise.all([frame,video.play()]);
    if(signal.aborted||!video.videoWidth||!video.videoHeight)return;
    const canvas=document.createElement('canvas');
    const scale=Math.min(1,2400/Math.max(video.videoWidth,video.videoHeight));
    canvas.width=Math.round(video.videoWidth*scale);
    canvas.height=Math.round(video.videoHeight*scale);
    canvas.getContext('2d').drawImage(video,0,0,canvas.width,canvas.height);
    stream.getTracks().forEach(track=>track.stop());
    const image=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
    if(!signal.aborted&&session===ticket&&page===pageGeneration&&composing()){
      if(!image)throw Error('Could not create a screenshot. Paste or upload one instead.');
      await uploadFiles([new File([image],'Screenshot-'+Date.now()+'.png',{type:'image/png'})]);
    }
  }catch(error){
    if(!signal.aborted&&error.name!=='NotAllowedError'&&error.name!=='AbortError')
      notify('Could not capture the screen. Paste or upload a screenshot instead.');
  }finally{
    clearTimeout(timeout);
    video.srcObject=null;
    stream?.getTracks().forEach(track=>track.stop());
    if(screenCapture===controller){
      stopScreenCapture();
      if(ticket===session&&data&&['new','chat'].includes(view))renderComposer();
    }
  }
}
function transferFiles(transfer){
  // Browsers often expose the same bitmap in both files and items.
  return transfer?.files?.length?Array.from(transfer.files):Array.from(transfer?.items||[])
    .filter(i=>i.kind==='file').map(i=>i.getAsFile()).filter(Boolean);
}
document.addEventListener('paste',event=>{
  if(event.defaultPrevented||!composing()||!event.clipboardData)return;
  const incoming=transferFiles(event.clipboardData);
  const batch=incoming.filter(f=>isImage(f.name)||!f.type||f.type==='application/octet-stream'||f.type.startsWith('image/'));
  if(!batch.length)return;
  event.preventDefault();
  return uploadFiles(batch,true);
});
function droppedSource(transfer){
  const read=type=>transfer?.getData?.(type)?.trim()||'';
  const html=read('text/html');
  if(/<img\b/i.test(html)){
    if(html.length>12*1024*1024)return 'too-large';
    // Only inspect the inert template's image attribute. The surrounding
    // link may be a page URL, and no part of the dropped HTML is mounted.
    const inert=document.createElement('template');
    inert.innerHTML=html;
    return inert.content.querySelector('img')?.getAttribute('src')?.trim()||'missing';
  }
  const uri=read('text/uri-list').split(/\r?\n/).find(s=>s&&!s.startsWith('#'))||read('text/x-moz-url').split(/\r?\n/,1)[0];
  if(uri)return uri;
  const plain=read('text/plain');
  return /^(?:[a-z]+:\/\/|data:image\/|blob:|file:|javascript:)/i.test(plain)?plain:'';
}
function droppedBitmap(source){
  const header=/^data:(image\/[\w+-]+);base64,/i.exec(source);
  if(!header||!imageTypes[header[1].toLowerCase()]||source.length-header[0].length>4*Math.ceil(8388608/3))return;
  try{
    const raw=atob(source.slice(header[0].length)),type=header[1].toLowerCase();
    if(imageHeader(raw)!==imageTypes[type])return;
    return new Blob([Uint8Array.from(raw,c=>c.charCodeAt(0))],{type});
  }catch{return}
}
$('box').addEventListener('dragover',event=>{
  if(!Array.from(event.dataTransfer?.types||[]).some(type=>['Files','text/html','text/uri-list','text/x-moz-url','text/plain'].includes(type)))return;
  event.preventDefault();
  if(composing())$('box').classList.add('file-drop');
});
$('box').addEventListener('dragleave',event=>{
  if(!$('box').contains(event.relatedTarget))$('box').classList.remove('file-drop');
});
$('box').addEventListener('drop',event=>{
  $('box').classList.remove('file-drop');
  const batch=transferFiles(event.dataTransfer);
  const source=batch.length?'':droppedSource(event.dataTransfer);
  if(!batch.length&&!source)return;
  event.preventDefault();
  if(!composing())return;
  if(batch.length)return uploadFiles(batch);
  if(source==='too-large')return notify('Drop an image up to 8 MB.');
  if(/^data:/i.test(source)){
    const bitmap=droppedBitmap(source);
    if(bitmap)return uploadFiles([bitmap],true);
    return notify('Drop a valid PNG, JPEG, WebP, GIF or BMP up to 8 MB.');
  }
  const url=publicHTTPS(source);
  if(!url)return notify('Drop an image file or a public HTTPS image. For a private image, copy and paste the picture.');
  url.hash='';
  return uploadFiles([],false,url.href);
});
function composerFileDrag(event){
  return composing()&&!$('box').contains(event.target)&&
    Array.from(event.dataTransfer?.types||[]).includes('Files');
}
document.addEventListener('dragover',event=>{
  if(!composerFileDrag(event))return;
  event.preventDefault();
  $('box').classList.add('file-drop');
});
document.addEventListener('dragleave',event=>{
  if(!event.relatedTarget)$('box').classList.remove('file-drop');
});
document.addEventListener('drop',event=>{
  if(!composerFileDrag(event))return;
  event.preventDefault();
  $('box').classList.remove('file-drop');
  const batch=transferFiles(event.dataTransfer);
  if(batch.length)return uploadFiles(batch);
});
async function download(name,{id,current=()=>true,galleryRevision,receiptJob,workspaceRevision}={}){
  if(!current())return;
  const version=data.files.find(f=>f.name===name)?.mediaVersion;
  const blob=await api('download',{name,...(id?{id}:{}),...(galleryRevision?{galleryRevision}:{}),
    ...(receiptJob?{receiptJob}:{}),...(workspaceRevision?{workspaceRevision}:{})});
  if(!current()||(version&&!data.files.some(f=>f.name===name&&f.mediaVersion===version)))return;
  saveDownload(name,blob);
  return true;
}
function saveDownload(name,blob){
  const a=document.createElement('a'),url=URL.createObjectURL(blob);
  downloadURLs.set(url,name);a.href=url;a.download=name;document.body.append(a);a.click();a.remove();
  setTimeout(()=>{if(downloadURLs.delete(url))URL.revokeObjectURL(url)},60000);
}

document.addEventListener('click',handleActionClick);
async function handleActionClick(ev){
  if(changingProject)return;
  const el=ev.target.closest('button[data-do]');if(!el)return;
  const a=el.dataset.do,id=el.dataset.id;
  if(el.dataset.busy)return;
  el.dataset.busy='1';
  try{
    if(a==='repositoryJournal'&&typeof CodeRepairJournalEntry!=='undefined')return CodeRepairJournalEntry.open(id);
    if(a==='capability')return selectCapability(id);
    if(a==='clearCapability'&&!busy)return chooseMode('chat');
    if(a==='quickTool')return fillQuickTool(id);
    if(a==='quickShare')return await quickShare();
    if(a==='projectHandoff' && canOpenProjectHandoff())return ProjectHandoffEntry.open();
    if(a==='quickShareSettings')return await quickShareSettings();
    if(a==='lanWake')return await lanWake();
    if(a==='wakeNode'||a==='removeNode'){
      await api('services/wake',{op:a==='wakeNode'?'wol':'remove',node:id});
      if(a==='removeNode')return await lanWake();
      notify('Wake packet sent.');
      return;
    }
    if(a==='wakeServices')return wakeServices();
    if(a==='wakeService'){
      const status=$('wakeServiceStatus');
      status.textContent='Checking the local service…';
      const result=await api('services/wake',{service:id});
      status.textContent=result.state==='ready'?'Service ready.':'The GPU is busy. Try again once the current job finishes.';
      return;
    }
    if(a==='workspaceStatus')return activityMenu();
    if(a==='commandPalette')return commandPalette();
    if(a==='firstTour')return startTour();
    if(a==='settingsSimple')return settings('simple');
    if(a==='settingsAdvanced')return settings('models');
    if(a==='settingsSystem')return settings('system');
    if(a==='recoveryCenter')return openRecovery({api,popup,esc,pc:data.pc});
    if(a==='featurePacks')return await featurePacks();
    if(a==='packServices')return await checkPackServices();
    if(a==='packFinish'){
      await api('feature_packs',{op:'finish'});
      await refresh();
      return settings('models');
    }
    if(a==='packChange'&&liveDialog==='featurePacks'){
      const [op,pack]=id.split(':');
      const next=await api('feature_packs',{op,pack});
      const target=$('featurePackRows');
      if(target){
        target.innerHTML=packRows(next);
        target.querySelector('[data-do="packChange"]:not(:disabled)')?.focus();
        watchPackSetup(next);
      }
      if(op!=='install')await refresh();
      return;
    }
    if(a==='watchDraft')return await openWatchDraft(id);
    if(a==='goalReport')return openGoalReport();
    if(a==='personalize')return personalize();
    if(a==='performanceLab')return await performanceLab();
    if(a==='performanceAct'&&liveDialog==='performanceLab')return await performanceLab(id);
    if(a==='goalThread')return await navigate('chat',id);
    if(a==='reflexSettings')return await reflexSettings();
    if(a==='episodicOpen')return episodicWorkspace();
    if(a==='episodicPrint')return episodicPrintForm();
    if(a==='episodicSettings')return await episodicSettings();
    if(a==='episodicClear'){
      popup('Clear episodic memory?',`<p>Remove saved receipts and references. Your source chats and files stay in their projects.</p>
        <div class="split">${btn('episodicSettings','Cancel','X','secondary')}
        ${btn('episodicClearConfirm','Clear receipts','Trash2','secondary danger')}</div>`,'episodicClear');
      return;
    }
    if(a==='episodicClearConfirm'&&liveDialog==='episodicClear'){
      await api('episodic_memory',{op:'clear'});
      await episodicSettings();
      notify('Episodic receipts cleared.');
      return;
    }
    if(a==='reflexApprove'||a==='reflexDismiss'){
      await api('event_reflexes',{op:a==='reflexApprove'?'approve':'dismiss',id});
      await refresh(true);
      notify(a==='reflexApprove'?'Approved action completed.':'Notification dismissed.');
      return;
    }
    if(a==='settingsVoice')return settings('voice');
    if(a==='settingsPrinter'){
      const status=$('settingsPrinterStatus');
      status.hidden=false;status.textContent='Checking the printer…';
      try{
        const result=await api('quick_actions',{op:'status',tile:'printer'});
        if(status.isConnected)status.textContent=result.message;
      }catch(error){if(status.isConnected)status.textContent=error.message}
      return;
    }
    if(a==='settingsReadiness'){
      const list=$('settingsReadiness');
      const checks=[
        data.model&&online!==false?'Chat model ready':'Chat model needs setup',
        canStartTalk()?'Voice available':'Voice needs setup',
        data.workspace?'Workspace ready':'Workspace unavailable',
        namedProject()?'':data.offline?'Phone pairing off in Offline mode':data.devices?.length?'Phone paired':'Phone pairing available',
      ];
      list.replaceChildren(...checks.filter(Boolean).map(check=>{
        const item=document.createElement('li');item.textContent=check;return item;
      }));
      list.hidden=false;return;
    }
    if(a==='captureScreen')return await captureScreenshot();
    if(a==='starter'||a==='seeScreen')return await openStarter(a==='seeScreen'?'screen':id);
    if(a==='workspaceFilter'&&workspaceFilters.some(([key])=>key===id)){
      workspaceFilter=id;renderFilePage();showPreviews();return;
    }
    if(a==='paletteAction'){
      closePop();
      const target=document.createElement('button');target.dataset.do=id;
      return await handleActionClick({target});
    }
    if(a==='mediaGallery')return await openGallery();
    if(['galleryDownload','galleryPreview','galleryRemix'].includes(a))return await galleryAction(a,id,el);
    if(a==='deckInput')return quickDeckInput(id);
    if(a==='deckStatus')return await quickDeckStatus(id);
    if(a==='deckReview')return await quickDeckReview(el);
    if(a==='exitStudio')return chooseMode('chat');
    if(a==='regenerate')return await regenerateReply(id);
    if(a==='freeVram')return await freeVram(el);
    if(a==='talk')return await startTalk();
    if(a==='endTalk'&&talkPanel)return releaseTalk();
    if(a.startsWith('space')&&await projectSpaces?.execute(a,id))return;
    if(a==='temporary')return temporaryChat?.open();
    if(a==='removeFile'||a==='confirmRemoveFile')return await removeProjectFile(id,a==='confirmRemoveFile');
    if(a==='deleteMedia'||a==='confirmDeleteMedia')return await deleteMedia(id,a==='confirmDeleteMedia');
    if(namedProject()&&['pc','launch','create','comfy','refreshComfy','flow','modes','taskmode','choose',
      'desktopPicker','desktopToggle','desktopRevoke','schedule','setTime','accessPicker','crop','cropSource',
      'connections','phone','startPhone','pair','revoke','endPair','refreshPhone','saveDocument','documentAccess',
      'workbookAccess','diagnose','saveGreeting','allowChat'].includes(a))return;
    if(a==='sidebar')toggleSidebar();
    if(['today','tasks','new','memory','files','library','analysis','recurrences'].includes(a)){filter='All';await navigate(a)}
    if(a==='chat')await navigate('chat',id);
    if(a.startsWith('conversation')&&await conversations?.execute(a,id))return;
    if(a==='speak'){
      if(gameTalk?.active)throw Error('End the voice conversation before using Read aloud.');
      return readAloud?.toggle(id);
    }
    if(a==='toolFollowUp'){
      if(!acceptFollowUp(followUpOptions(topicData.at(-1))[Number(id)]?.[1]))
        notify('Your draft is still here.');
      return;
    }
    if(a==='creativeStudio')return creativeStudio?.open();
    if(a==='skills')return skills?.open();
    if(a==='teachSkill')return skills?.open(id);
    if(a==='imageMask')return imageMask?.open(id);
    if(a==='github')return githubIssues?.open();
    if(a==='videoFrame')return videoFrame?.open();
    if(a==='workPanel')workPanel?.open(topicData.find(j=>j.id===id));
    if(a==='inspectMesh')return await openMeshPreview(id);
    if(a==='canvas')return await workPanel?.openCanvas(topicData.find(j=>j.id===id));
    if(a==='evidenceCells')await openEvidence(id);
    if(a==='detachBranch'){branchDraft=null;saveDraft();renderComposer();focusPrompt()}
    if(branchDraft&&['attach','captureScreen','pc','create','comfy','analyze','choose','taskmode','launch','use','accessPicker','schedule','setTime'].includes(a))
      throw Error('Remove the branch history first to use other modes, schedules or files.');
    if(a==='drafts')showDrafts();
    if(a==='resumeDraft')await resumeDraft(id);
    if(a==='discardDraft'&&liveDialog==='drafts'){drafts.discard(data,id);showDrafts()}
    if(a==='settings')settings();
    if(a==='ignoreStyle'){ignoreStyle=!ignoreStyle;renderComposer();focusPrompt()}
    if(a==='deviceConnections'&&typeof openDeviceConnections==='function')await openDeviceConnections();
    if((a==='connections'||a==='legacyConnections')&&data?.pc)await connections?.open(id==='code');
    if(a==='saveDocument'&&offerDocument())await submit({saveCopy:true});
    if(a==='documentAccess'){
      const result=await api('document_access',{enabled:!data.documentCopies});
      data.documentCopies=result.enabled;
      settings('privacy');renderComposer();
      $('dialogbody').querySelector('button[data-do="documentAccess"]')?.closest('details')?.setAttribute('open','');
    }
    if(a==='workbookAccess'){
      const result=await api('workbook_access',{enabled:!data.workbookCopies});
      data.workbookCopies=result.enabled;
      settings('privacy');renderComposer();
      $('dialogbody').querySelector('button[data-do="workbookAccess"]')?.closest('details')?.setAttribute('open','');
    }
    if(a==='readImage'&&typeof ocrReading==='function')return ocrReading(id);
    if((a==='printLog'&&offerWorkbook())||(a==='compareLog'&&offerCalculation())){
      if($('prompt').value.trim())return notify('Your draft is still here. Clear it to use the print log suggestion.');
      $('prompt').value=a==='compareLog'?comparePrompt:printLogPrompt();
      $('prompt').dispatchEvent(new Event('input'));
      $('prompt').focus();
    }
    if(a==='voiceModes')voice.choices.manage();
    if(a==='diagnose'){
      const title=data.pc?'PC status':'Connection status';
      popup(title,'<p class="small">Checking memory and storage…</p>','diagnose');
      const pc=await api('pc_status');
      if(liveDialog==='diagnose')popup(title,freeVramControl()+Object.entries(pc).map(([k,v])=>
        '<div class="card"><b>'+esc(k)+'</b><p class="prose">'+esc(v)+'</p></div>').join('')+
        btn('diagnose','Refresh','RefreshCw'),'diagnose');
    }
    if(a==='close')closePop();
    if(a==='phone'&&!data.offline)phones();
    if(a==='startPhone')await startPhone(el);
    if(a==='pair')await makeQR();
    if(a==='pairPerformance'){
      const device=data.devices.find(item=>item.id===id);
      if(!device)return;
      await api('performance-lab',{op:device.performanceShared?'unshare':'share',id});
      await refresh();phones();return;
    }
    if(a==='pairAppearance'){
      const device=data.devices.find(item=>item.id===id),look=appearance?.shareable();
      if(!device||!look)return;
      await api('personal-identity',device.appearanceShared?{op:'unshare',id}:{op:'share',id,...look});
      await refresh();phones();return;
    }
    if(a==='pairMemory'){
      const device=data.devices.find(item=>item.id===id);
      if(!device)return;
      await api('pair',{op:'memory',id,enabled:!device.savedMemory});
      await refresh();phones()
    }
    if(a==='endPair'||a==='revoke'||a==='refreshPhone'){
      if(a!=='refreshPhone')await api(a==='endPair'?'end_pair':'revoke',{id});
      await refresh();phones()
    }
    if(a==='logout'){
      await api('logout');lock();location.reload()
    }
    if(a==='scan')await loadModels();
    if(a==='saveGreeting'){
      const result=await api('display_name',{value:$('displayName').value});
      data.displayName=result.displayName;
      closePop();if(view==='new')$('greeting').textContent=greetingText();
      notify('Greeting saved.')
    }
    if(a==='saveHardware'){
      await api('hardware_settings',{tier:$('hardwareTier').value});
      await loadModels();notify('Hardware tier saved.');
      return;
    }
    if(a==='calibrateModel'){
      const status=$('calibrationStatus'),model=$('calibrationChoice').value;
      el.disabled=true;status.textContent='Checking the loaded model…';
      try{
        const result=await api('calibrate_model',{model});
        if(!status.isConnected)return;
        if(!result.verified){
          status.textContent=`Still using ${result.active}. ${result.error}`;
          return;
        }
        await refresh(true);
        if(liveDialog==='settings')await loadModels();
        notify('Calibrated and selected '+result.active+'.');
      }finally{if(el.isConnected)el.disabled=false}
      return;
    }
    if(a==='saveSettings'){
      await api('configure',{model:data.offline?$('choice').value:activeModel(),agent_model:'',vision_model:'',reasoning_model:'',
        fast:$('responseSpeed').value==='quick'});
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
    if(a==='confirmDelete'){await api('remove_topic',{topic:id});preference('relay.override.'+id,null);workPanel?.cleanup();drafts?.forgetTopic(data,id);closePop();await navigate('new');await refresh()}
    if(a==='send')await submit();
    if(a==='startLive'&&mode==='live')await submit({startLive:true});
    if(a==='liveKind'&&mode==='live'&&liveAvailable()&&desktopWindow&&!busy&&['guide','act'].includes(id)){
      desktopWindow.liveKind=id;
      renderComposer();focusPrompt();
    }
    if(a==='desktopTalk'&&!busy&&desktopMode()&&desktopWindow&&canTalk()){
      if(showInstantTalk())return await startTalk();
      desktopWindow.talk=!desktopWindow.talk;
      renderComposer();$(mode==='live'?'startLive':'send').focus();
    }
    if(a==='gameTalk'&&!busy&&gameTalkOnly()&&gameOffer()==='offer'){
      desktopWindow.gameTalk=!desktopWindow.gameTalk;
      renderComposer();$('startLive').focus();
    }
    if(a==='gameTalkOff'&&id&&id===gameTalk?.id)gameTalk.stop();
    if(a==='desktopResume'){
      const job=currentWork();
      if(!data?.pc||namedProject()||data.offline||!desktopPaused(job)||liveJob(job)||job.id!==id)return;
      el.disabled=true;
      try{await api('desktop_resume',{id})}
      finally{if(job===currentWork())tick(0)}
      return;
    }
    if(a==='liveDictate')await dictateNextLive(id);
    if(a==='steer')steerJob(id);
    if(a==='dictateSteer'&&liveDialog==='steer')await voice.start($('steerText'),$('steerTools'));
    if(a==='sendSteer'){el.disabled=true;await sendGuidance(id)}
    if(a==='pc')data.offline?modesDialog('Local tasks',['agent','xlsx','docx']):pcTask();
    if(a==='launch')await submit({prompt:'Open '+id+' on my PC.',mode:'launch',option:id,topic:'',files:[],links:[],targets:[],draft:'',due:0});
    if(desktopMode()&&['attach','analyze','use','accessPicker','schedule','setTime'].includes(a))
      throw Error('Switch to Chat or Agent to use files or schedule a task.');
    if(a==='accessPicker')pcFiles.open();
    if(a==='copyCode'){
      const code=el.closest('.fm-block')?.querySelector('pre > code');
      if(code){await navigator.clipboard.writeText(code.textContent);notify('Code copied.')}
    }
    if(a==='copy'){
      let j=topicData.find(j=>j.id===id);
      await navigator.clipboard.writeText(j.plan?.content||j.answer);notify('Copied.')
    }
    if(a==='copyStoryboard'){
      const job=topicData.find(j=>j.id===id&&canCopyStoryboard(j));
      if(!job)return;
      await navigator.clipboard.writeText(job.storyboard);
      notify('Storyboard copied.');
    }
    if((a==='playMusic'||a==='playAudio')&&personalPC()){
      const session=ticket,page=pageGeneration,music=a==='playMusic';
      const playable=music?finishedMusic:finishedMasteredAudio;
      const available=()=>topicData.some(job=>playable(job)&&job.output===id);
      if(!available())return;
      const audio=await api('download',{name:id});
      if(session!==ticket||page!==pageGeneration||!personalPC()||$('dialog').open||!available())return;
      popup(music?'Music preview':'Audio preview',`${music?`<p>Generated with ${aceLink}</p>`:''}
        <audio id="renderAudio" controls aria-label="${music?'Generated track':'Mastered audio'}"></audio>
        ${btn('download','Download WAV','Download','secondary',id)}`,'renderAudio');
      renderURL=URL.createObjectURL(new Blob([audio],{type:'audio/wav'}));
      renderName=id;
      $('renderAudio').src=renderURL;
    }
    if(a==='playRender'&&personalPC()&&/^Relay-(?:render|storyboard)-[a-f0-9]{24}\.mp4$/.test(id)){
      const session=ticket,page=pageGeneration;
      const draft=topicData.some(job=>job.movieDraft===id);
      if(id.startsWith('Relay-storyboard-')&&!draft)return;
      const clip=await api('download',{name:id});
      if(session!==ticket||page!==pageGeneration||!personalPC()||$('dialog').open)return;
      const movie=topicData.find(j=>j.mode==='comfy'&&j.option==='auto-movie'&&j.state==='done'&&j.output===id);
      popup(draft?'15-second storyboard':movie?'Cinematic clip':'Video preview','<video class="render-video" id="renderVideo" controls playsinline'+
        (movie?'':' muted loop')+'></video>'+(movie?.movieAce?`<p>Score by ${aceLink}</p>`:'')+
        btn('download','Download video','Download','secondary',id),'renderVideo');
      renderURL=URL.createObjectURL(new Blob([clip],{type:'video/mp4'}));
      renderName=id;
      $('renderVideo').src=renderURL;
    }
    if(a==='downloadReceipt'){
      const job=topicData.find(row=>row.id===id&&row.topic===current&&row.state==='done'&&row.outputReceipt);
      if(job)await download(job.output,{receiptJob:id});
      return;
    }
    if(a==='download'){
      const status=workspaceTransferStatus('workspaceDownloadStatus');
      if(!status)return await download(id);
      const workspaceRevision=el.closest('[data-workspace-revision]')?.dataset.workspaceRevision;
      if(workspaceRevision==='')return status('Could not verify this file. Reopen Files and check it again.');
      status('Preparing '+id+'…');
      try{
        status(await download(id,{workspaceRevision})?'Download requested: '+id+'.':'This file changed. Select it again to download.');
      }catch(error){status('Could not start the download for '+id+'. '+error.message)}
      return;
    }
    if(a==='crop')await cropFile(id);
    if(a==='cropSource')await showImageSource(id);
    if(a==='reattach'){
      if(!composing()||busy||isUploading)throw Error('Finish the current task before reattaching an image.');
      if(!files.includes(id))useFile(id);
      focusPrompt();
    }
    if(a==='create')modesDialog('Create a file',['docx','xlsx','pptx']);
    if(a==='modes')modesDialog('Choose a mode',modeChoices());
    if(a==='desktopPicker')await pickDesktop();
    if(a==='localForm')return localForm?.open();
    if(a==='desktopToggle')await toggleDesktop();
    if(a==='desktopRevoke')await revokeDesktop();
    if(a==='music'&&!busy&&!branchDraft)chooseMode('music');
    if(a==='comfy'){if(mode==='comfy'&&!autoComfy())comfy();else chooseMode('comfy')}
    if(a==='customWorkflow'&&mode==='comfy'&&autoComfy()&&!busy&&!branchDraft)comfy();
    if(a==='renderType'&&mode==='comfy'&&autoComfy()&&!busy&&!branchDraft&&renderTypes.has(id))chooseMode('comfy',id);
    if(a==='refreshComfy'){await refresh();comfy()}
    if(a==='flow')chooseMode('comfy',$('flow').value);
    if(a==='choose'||a==='taskmode'){
      if(a==='taskmode'&&view!=='new')await navigate('new');
      await chooseMode(id)
    }
    if(a==='analyze'&&mode==='music')chooseMode('chat');
    if(a==='takePhoto'&&composing()&&mode!=='music')$('cameraPick').click();
    if((a==='attach'||a==='analyze')&&mode!=='music')attach();
    if(a==='detach'){
      const [name]=files.splice(Number(id),1);
      previousSources?.forget(name);
      if(frameImage(name))frameChanged();
      saveDraft();renderComposer();
    }
    if(a==='use'){
      if(view==='files'){await navigate('new');useFile(id);focusPrompt()}
      else if(liveDialog==='attach'){
        useFile(id);
        const attached=files.includes(id);
        el.setAttribute('aria-pressed',String(attached));
        el.innerHTML=I(attached?'Check':'Plus');
        $('msg').textContent='';
      }else{useFile(id);attach()}
    }
    if(a==='upload'){
      if(isUploading)return notify('Wait for the current upload to finish.');
      if(busy)return notify('Wait for the current task to finish before uploading.');
      $('pick').click();
    }
    if(a==='schedule'&&mode!=='music')schedule();
    if(a==='unschedule'){due=0;closePop();renderComposer()}
    if(a==='setTime'){
      let val=Date.parse($('timed').value);
      if(!val||val<Date.now())throw Error('Select a time in the future.');
      due=Math.floor(val/1000);closePop();renderComposer()
    }
    if(['repositoryApprove','repositoryDecline','repositoryReviewStatus'].includes(a)){
      return await actOnRepositoryReview(id,a==='repositoryApprove'?'approve':a==='repositoryDecline'?'decline':'',el);
    }
    if(a==='retry'||a==='cancel')return await actOnTask(a,id,el);
    if(a==='checkTaskStatus'){
      if(view==='chat'&&topicData.some(job=>job.id===id))await refresh(true);
      return;
    }
    if(a==='reviewPresentationLinks')return await reviewPresentationLinks(id,el);
    if(['approve','allowChat','decline'].includes(a)){
      el.disabled=true;
      let result=await api('action',{action:a==='allowChat'?'approve':a,allowChat:a==='allowChat',id});
      await refresh(true,!!result.topic);
      if(result.topic)await navigate('chat',result.topic);
    }
  }catch(err){notify(err.message)}
  finally{delete el.dataset.busy;if(el.isConnected&&a!=='send')el.disabled=false}
}
const relayLifecycle=typeof setupRelayConnection==='function'?setupRelayConnection({
  active:()=>Boolean(ticket&&data&&!changingProject&&$('restartStatus').hidden),
  status:signal=>api('status',{},null,signal),
  events:signal=>fetch('/api/events',{
    method:'POST',credentials:'omit',cache:'no-store',signal,
    headers:{'X-Relay':'1',Authorization:'Bearer '+ticket,'Content-Type':'application/json',Accept:'text/event-stream'},
    body:'{}'
  }),
  recovered:()=>{relayConnection(true);tick(0)},
  disconnected:()=>{if(data&&!localRelay)relayConnection(false)}
}):null;
if(location.hash)history.replaceState(null,'',location.pathname);
unlock(joinParams.get('join'),true);
tick();
if(!relayLifecycle){
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)tick(0)});
  globalThis.addEventListener('online',()=>tick(0));
  globalThis.addEventListener('offline',()=>{if(data&&!localRelay)relayConnection(false)});
}
