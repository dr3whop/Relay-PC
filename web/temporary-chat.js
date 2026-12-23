"use strict";

// This dialog owns its own textarea and complete exchanges. Never connect it
// to the normal composer, draft store, conversation history or file picker.
function setupTemporaryChat(){
  let active=null;
  const length=s=>Array.from(s).length;
  const text=(s,n)=>typeof s==='string'&&s.length<=n*2&&length(s)<=n&&!!s.trim()
    &&!/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ud800-\udfff]/u.test(s);
  const model=s=>text(s,256)&&!/[\t\r\n\u007f-\u009f]/.test(s);
  const valid=()=>ticket&&data?.pc===true&&typeof data.workspace?.project==='string'
    &&/^(owner|space-[a-f0-9]{24})$/.test(data.workspace.project)
    &&Number.isSafeInteger(data.workspace.version)&&data.workspace.version>=0;
  const mounted=r=>liveDialog==='temporary'&&$('dialog').open&&$('temporaryChat')===r.panel;

  function cleanup(){
    const r=active;
    if(!r)return;
    active=null;
    r.request?.abort();
    r.request=null;
    r.turns.length=0;
    r.input.value='';
    r.log.replaceChildren();
    r.panel.replaceChildren();
  }
  function leave(){
    if(!active)return;
    const close=mounted(active);
    cleanup();
    if(close)closePop();
  }
  function sync(){
    const r=active;
    if(r&&(!mounted(r)||!valid()||ticket!==r.ticket||data.offline!==r.offline||
        data.model!==r.model||data.draftScope!==r.scope||data.workspace.project!==r.project||
        data.workspace.version!==r.version))leave();
  }
  function current(r){
    sync();
    return r===active;
  }
  // Keep whole, recent pairs. Drop the oldest before exceeding either bound.
  function recent(turns,prompt=''){
    let used=length(prompt),i=turns.length;
    while(i>0&&turns.length-i<8){
      const pair=turns[i-1];
      used+=length(pair.prompt)+length(pair.answer);
      if(used>16000)break;
      i--;
    }
    return turns.slice(i);
  }
  function composer(r){
    const prompt=r.input.value,ready=text(prompt,4000),busy=!!r.request;
    r.input.readOnly=busy;
    r.stop.hidden=!busy;
    r.send.hidden=busy;
    r.send.disabled=busy||!ready;
    const n=recent(r.turns,prompt).length;
    r.count.textContent=length(prompt)+' / 4,000 · '+n+' previous '+(n===1?'exchange':'exchanges');
    r.count.classList.toggle('danger',!!prompt&&!ready);
    r.notice.hidden=!r.omitted&&n===r.turns.length;
  }
  function render(r){
    r.log.innerHTML=r.turns.map(({prompt,answer},index)=>
      '<article><p class="temporary-question" dir="auto">'+esc(prompt)+'</p>'+
      '<div class="split"><strong>Relay</strong><button type="button" class="secondary mini" data-temp-copy="'+index+
      '" aria-label="Copy answer '+(index+1)+'">Copy</button></div><p dir="auto">'+esc(answer)+'</p></article>'
    ).join('');
    r.log.hidden=!r.turns.length;
    r.log.scrollTop=r.log.scrollHeight;
  }
  function reset(r,clear){
    if(!current(r))return;
    r.request?.abort();
    r.request=null;
    if(clear){
      r.turns.length=0;
      r.input.value='';
      r.omitted=false;
      render(r);
    }
    r.status.textContent=clear?'Temporary chat cleared.':'Stopped. Your message is still here.';
    composer(r);
    r.input.focus();
  }
  async function copy(r,event){
    const button=event.target.closest('button[data-temp-copy]');
    if(!button||!r.log.contains(button)||!current(r))return;
    const turn=r.turns[Number(button.dataset.tempCopy)];
    if(!turn)return;
    let status;
    try{
      await navigator.clipboard.writeText(turn.answer);
      status='Copied. Closing this chat leaves the copy on your clipboard.';
    }catch{status='Copy unavailable. Select the answer to copy it manually.'}
    if(current(r)&&!r.request&&r.turns.includes(turn))r.status.textContent=status;
  }
  async function send(r){
    if(!current(r)||r.request||!text(r.input.value,4000))return;
    const prompt=r.input.value,turns=recent(r.turns,prompt);
    const request=r.request=new AbortController();
    const pending=()=>current(r)&&r.request===request&&!request.signal.aborted;
    composer(r);
    r.status.textContent='Generating an answer…';
    r.stop.focus();
    try{
      const v=await api('temporary_chat',{project:r.project,version:r.version,turns,prompt},null,request.signal);
      if(!pending())return;
      if(v?.project!==r.project||v.version!==r.version||!text(v.answer,6000)||!model(v.model)||
          !Number.isSafeInteger(v.elapsedMs)||v.elapsedMs<0||Object.keys(v).length!==5||
          /<(?:\/?(?:think|analysis|reasoning|tool_call)\b|\|)/i.test(v.answer))
        throw Error('Invalid answer');
      const next=recent([...turns,{prompt,answer:v.answer}]);
      if(next.length<=r.turns.length)r.omitted=true;
      r.turns=next;
      r.input.value='';
      render(r);
      r.status.textContent='Answered in '+(v.elapsedMs/1000).toFixed(1)+' s';
    }catch(error){
      if(!pending())return;
      const reason=error?.message;
      if(reason==='This project changed. Refresh Relay and try again.'||
         reason==='The Chat model changed. Refresh and try again.'){
        leave();
        notify('Temporary chat closed because your project or model changed.');
        return;
      }
      // A transport error can quote private text. Display only known messages.
      const safe=['The GPU is in use.','GPU work is paused.',
        'Load one instance of the selected model in LM Studio and try again.',
        'Temporary Chat timed out. Try a shorter message.',
        'The model did not return a complete text answer. Try a shorter question.'];
      r.status.textContent=safe.includes(reason)?reason:'No answer received. Check the local model and try again.';
    }finally{
      if(pending()){
        r.request=null;
        composer(r);
        if(document.activeElement===r.stop||document.activeElement===document.body)r.input.focus();
      }
    }
  }
  function open(){
    sync();
    if(active||!valid())return;
    if(!model(data.model))throw Error('Select a Chat model in Settings first.');
    popup('Temporary chat',
      '<section id="temporaryChat" translate="no">'+
      '<p class="sub" id="temporaryPrivacy">Relay saves no drafts, messages or memories here. Closing clears this chat. LM Studio may log requests.</p>'+
      '<p class="small">Text only · <bdi>'+esc(data.model)+'</bdi> · Up to 8 recent exchanges and 16,000 characters</p>'+
      '<div id="temporaryLog" role="region" aria-label="Temporary conversation" tabindex="0" hidden></div>'+
      '<p class="small" id="temporaryNotice" hidden>Only the most recent exchanges that fit are kept.</p>'+
      '<textarea id="temporaryMessage" rows="3" maxlength="8000" placeholder="Ask a question…" aria-label="Temporary message" '+
      'aria-describedby="temporaryPrivacy temporaryCount" spellcheck="false" autocomplete="off" autocorrect="off" autocapitalize="off" dir="auto"></textarea>'+
      '<div id="temporaryBar"><small id="temporaryCount"></small>'+
      '<button type="button" id="temporaryClear" class="secondary">Clear</button>'+
      '<button type="button" id="temporaryStop" class="secondary danger" hidden>Stop</button>'+
      '<button type="button" id="temporarySend" class="primary" title="Send (Ctrl or ⌘ + Enter)" disabled>Send</button></div>'+
      '<p id="temporaryStatus" class="small" role="status" aria-atomic="true"></p></section>','temporary');
    const r=active={ticket,offline:data.offline,scope:data.draftScope,model:data.model,
      project:data.workspace.project,version:data.workspace.version,turns:[],request:null,
      panel:$('temporaryChat'),log:$('temporaryLog'),input:$('temporaryMessage'),status:$('temporaryStatus'),
      count:$('temporaryCount'),notice:$('temporaryNotice'),send:$('temporarySend'),stop:$('temporaryStop')};
    r.send.onclick=()=>send(r);
    r.stop.onclick=()=>reset(r,false);
    $('temporaryClear').onclick=()=>reset(r,true);
    r.log.onclick=event=>copy(r,event);
    r.input.oninput=()=>composer(r);
    r.input.onkeydown=event=>{
      if(event.key==='Enter'&&(event.ctrlKey||event.metaKey)&&!event.isComposing&&!event.repeat){
        event.preventDefault();
        send(r);
      }
    };
    r.panel.onpaste=event=>{
      event.stopPropagation();
      if(event.clipboardData?.files?.length)event.preventDefault();
    };
    r.panel.ondrop=r.panel.ondragover=event=>{event.preventDefault();event.stopPropagation()};
    composer(r);
    r.input.focus();
  }
  $('dialog').addEventListener('close',()=>{if(!$('dialog').open)cleanup()});
  $('dialog').addEventListener('cancel',cleanup);
  window.addEventListener('pagehide',leave);
  window.addEventListener('popstate',leave);
  return {open,cleanup,sync};
}
