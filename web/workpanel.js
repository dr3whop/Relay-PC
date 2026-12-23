"use strict";

// The editor never feeds text into the composer. Only the dedicated copy
// callback receives a draft, and only on an explicit button press.
function setupWorkPanel({exportCopy}={}){
  const limit=50000, drafts=new Map();
  let panel,session,opened,width=42,drag=null;
  const here=()=>!!(ticket&&data&&view==='chat'&&current);
  const scope=()=>[ticket,data?.draftScope,data?.pc,data?.project];
  const sameSession=()=>session&&scope().every((v,i)=>v===session[i]);
  const currentJob=id=>topicData.find(j=>j.id===id&&j.topic===current);
  const blocked=()=>voice.active||topicData.some(j=>['queued','running','applying','review'].includes(j.state)
    &&!(opened?.pending&&j.editedFrom===opened.id));
  function original(job){
    if(job?.state!=='done'||!['chat','agent','docx','pptx','xlsx','pdf'].includes(job.mode)
      ||typeof job.answer!=='string'||typeof job.id!=='string'||!/^[a-zA-Z0-9_-]{1,64}$/.test(job.id))return '';
    let text=job.answer;
    if(job.output&&['docx','pptx','xlsx','pdf'].includes(job.mode)){
      const receipt='\n\n'+(job.documentCopy?'Saved and verified ':'Created ')+job.output+' in Relay Files.';
      if(text.endsWith(receipt))text=text.slice(0,-receipt.length);
    }
    return text.trim()&&text.length<=limit?text:'';
  }
  function button(job){
    return original(job)?btn('workPanel','Edit draft','Pencil','secondary mini',job.id):'';
  }
  const revision=()=>opened.versions[opened.at];
  const canSave=()=>data?.pc===true&&(!data.workspace||data.workspace.project==='owner')
    &&data.documentCopies===true&&typeof exportCopy==='function'
    &&currentJob(opened?.id)?.canExport!==false;
  function close(restoreFocus=true){
    if(!opened)return;
    const id=opened.id,restore=restoreFocus&&sameSession()&&here()&&current===opened.topic;
    opened=null;drag=null;
    panel.hidden=true;
    $('shell').classList.remove('work-open','work-wide');
    for(const name of ['workText','workOriginal'])$(name).value='';
    $('workSources').replaceChildren();$('workHistory').replaceChildren();
    $('workStatus').textContent='';
    if(restore){
      // The message list can have been replaced by a refresh while editing.
      const trigger=Array.from($('page').querySelectorAll('button[data-do="workPanel"]')).find(b=>b.dataset.id===id);
      (trigger||$('prompt')).focus();
    }
  }
  function cleanup(){
    close(false);
    drafts.clear();session=null;
  }
  function valid(){
    if(!opened)return false;
    if(!here()||!sameSession()){cleanup();return false}
    if(current!==opened.topic||original(currentJob(opened.id))!==opened.versions[0].text||blocked()){
      close(false);return false;
    }
    return true;
  }
  // Also safe to call after a chat refresh. Never replace the live textarea
  // or its selection while the user is editing.
  function sync(){
    if(!valid())return;
    const v=revision(),receipt=v.copies[opened.format];
    $('workSaveRow').hidden=!canSave();
    $('workSave').disabled=!!(opened.pending||receipt?.output||!v.text.trim()||v.text.length>limit);
    $('workSave').textContent=receipt?.output?'Copy saved':opened.pending?'Saving…':'Save a new copy';
    $('workUndo').disabled=opened.at===0;
    $('workRedo').disabled=opened.at===opened.versions.length-1;
    $('workCount').textContent=v.text.length.toLocaleString()+' characters';
  }
  function showRevision(){
    const v=revision();
    if($('workText').value!==v.text)$('workText').value=v.text;
    const history=$('workHistory');
    history.replaceChildren(...opened.versions.map((entry,i)=>{
      const option=document.createElement('option');
      option.value=String(i);
      option.textContent=entry.n?'Revision '+entry.n:'Original';
      return option;
    }));
    history.value=String(opened.at);
    const receipt=v.copies[opened.format];
    $('workStatus').textContent=receipt?.output?'Saved '+receipt.output+' in Relay Files.':receipt?.error||'';
    sync();
  }
  function move(index){
    if(!valid()||!Number.isInteger(index)||!opened.versions[index])return;
    opened.at=index;opened.lastEdit=0;showRevision();
  }
  function edit(event){
    if(!valid())return;
    const text=$('workText').value;
    if(text===revision().text)return;
    const now=Date.now(),typing=['insertText','deleteContentBackward','deleteContentForward'].includes(event.inputType);
    // Group adjacent keystrokes. A paste, pause or export starts a new revision.
    if(typing&&opened.lastEdit&&now-opened.lastEdit<900){
      revision().text=text;
    }else{
      opened.versions.length=opened.at+1;
      opened.versions.push({text,n:++opened.sequence,copies:{}});
      if(opened.versions.length>17)opened.versions.splice(1,1); // Keep the original.
      opened.at=opened.versions.length-1;
    }
    opened.lastEdit=typing?now:0;
    showRevision();
  }
  async function copy(){
    if(!valid())return;
    const draft=opened,v=revision();
    try{
      await navigator.clipboard.writeText(v.text);
      if(valid()&&draft===opened&&v===revision())$('workStatus').textContent='Copied draft.';
    }catch{
      if(!valid()||draft!==opened||v!==revision())return;
      $('workText').select();$('workStatus').textContent='Copy the selected text with your device’s Copy command.';
    }
  }
  async function save(){
    if(!valid()||!canSave()||opened.pending)return;
    const draft=opened,v=revision(),format=draft.format;
    if(!['docx','pptx','pdf'].includes(format)||!v.text.trim()||v.text.length>limit||v.copies[format]?.output)return;
    draft.lastEdit=0;
    const receipt=v.copies[format]??={requestId:Array.from(crypto.getRandomValues(new Uint8Array(16)),
      byte=>byte.toString(16).padStart(2,'0')).join('')};
    draft.pending=true;receipt.error='';
    $('workStatus').textContent='Saving a separate copy in Relay Files…';sync();
    try{
      const result=await exportCopy({source:draft.id,format,content:v.text,requestId:receipt.requestId});
      if(typeof result?.output!=='string'||!result.output)throw Error('Save unconfirmed. Check Relay Files before retrying.');
      receipt.output=result.output;
    }catch(error){
      receipt.error=error?.message||'Save unconfirmed. Check Relay Files before retrying.';
    }finally{
      draft.pending=false;
      if(draft===opened&&valid()){
        if(v===revision()&&format===draft.format)showRevision();
        else sync();
      }
    }
  }
  function resize(value){
    width=Math.max(34,Math.min(50,Math.round(value)));
    panel.style.setProperty('--work-width',width+'%');
    $('workDivider').setAttribute('aria-valuenow',String(width));
    $('workDivider').setAttribute('aria-valuetext',width+' percent');
  }
  function wide(enabled){
    $('shell').classList.toggle('work-wide',enabled);
    $('workWide').textContent=enabled?'Show chat':'Full width';
    $('workWide').setAttribute('aria-pressed',String(enabled));
  }
  function mount(){
    if(panel)return;
    panel=document.createElement('section');
    panel.id='workPanel';panel.hidden=true;
    panel.setAttribute('aria-labelledby','workTitle');
    panel.innerHTML=`
      <div id="workDivider" role="separator" aria-orientation="vertical" aria-controls="workPanel"
        aria-label="Draft width" tabindex="0" aria-valuemin="34" aria-valuemax="50"></div>
      <div class="work-content">
        <div class="work-row"><button id="workBack" type="button" class="secondary">Back to chat</button>
          <button id="workWide" type="button"></button></div>
        <div><h2 id="workTitle">Working draft</h2>
          <p class="small">This tab keeps eight drafts and 16 revisions each. Save a copy before reloading or signing out.</p></div>
        <details id="workAttachments"><summary id="workSourceLabel"></summary><ul id="workSources"></ul></details>
        <div class="work-row"><select id="workHistory" aria-label="Draft revision"></select>
          <button id="workUndo" type="button">Undo</button><button id="workRedo" type="button">Redo</button>
          <button id="workCompare" type="button" aria-controls="workBefore">Compare</button></div>
        <div class="work-sheets">
          <label id="workBefore" hidden>Original answer<textarea id="workOriginal" readonly spellcheck="false"></textarea></label>
          <label>Current draft<textarea id="workText" maxlength="${limit}" autocomplete="off" spellcheck="false"></textarea></label>
        </div>
        <div class="work-row"><small id="workCount"></small><button id="workCopy" type="button" class="secondary">Copy text</button></div>
        <div id="workSaveRow" class="work-row" hidden>
          <select id="workFormat" aria-label="New copy format"><option value="docx">Word</option><option value="pptx">Slides</option><option value="pdf">PDF</option></select>
          <button id="workSave" type="button" class="primary">Save a new copy</button></div>
        <p class="small" id="workStatus" role="status"></p>
      </div>`;
    $('shell').appendChild(panel);
    $('workBack').onclick=()=>close();
    $('workWide').onclick=()=>{if(valid())wide(!$('shell').classList.contains('work-wide'))};
    $('workCompare').onclick=()=>{
      $('workBefore').hidden=!$('workBefore').hidden;
      $('workCompare').setAttribute('aria-expanded',String(!$('workBefore').hidden));
    };
    $('workUndo').onclick=()=>move(opened?.at-1);
    $('workRedo').onclick=()=>move(opened?.at+1);
    $('workHistory').onchange=()=>move(Number($('workHistory').value));
    $('workText').oninput=edit;
    $('workCopy').onclick=copy;$('workSave').onclick=save;
    $('workFormat').onchange=()=>{
      const format=$('workFormat').value;
      if(valid()&&['docx','pptx','pdf'].includes(format)){opened.format=format;showRevision()}
    };
    // A paste in this pane must not reach the chat's image upload handler.
    panel.onpaste=event=>event.stopPropagation();
    panel.ondragover=panel.ondrop=event=>{
      if(Array.from(event.dataTransfer?.types||[]).includes('Files'))event.preventDefault();
    };
    panel.onkeydown=event=>{
      if(event.key==='Escape'&&!event.isComposing&&!event.defaultPrevented){
        event.preventDefault();close();
      }
    };
    const divider=$('workDivider');
    divider.onkeydown=event=>{
      const next={ArrowLeft:width+2,ArrowRight:width-2,Home:34,End:50}[event.key];
      if(typeof next==='number'){event.preventDefault();resize(next)}
    };
    divider.onpointerdown=event=>{
      if(event.button!==0)return;
      drag=event.pointerId;
      divider.setPointerCapture(drag);
    };
    divider.onpointermove=event=>{
      if(drag!==event.pointerId)return;
      const bounds=$('shell').getBoundingClientRect();
      resize(100*(bounds.right-event.clientX)/bounds.width);
    };
    divider.onlostpointercapture=()=>{drag=null};
    resize(width);
  }
  function open(job){
    if(!here()||!job)return false;
    if(!sameSession()){cleanup();session=scope()}
    const row=currentJob(job.id),text=original(row);
    if(!text)return false;
    if(blocked()){notify('Finish or stop the active task or recording first.');return false}
    mount();
    const prior=drafts.get(row.id);
    opened=prior?.topic===current&&prior.versions[0].text===text?prior:{
      id:row.id,topic:current,versions:[{n:0,text,copies:{}}],at:0,sequence:0,
      format:['pdf','pptx'].includes(row.mode)?row.mode:'docx'
    };
    opened.lastEdit=0;
    drafts.delete(row.id);drafts.set(row.id,opened);
    if(drafts.size>8)drafts.delete(drafts.keys().next().value);
    panel.hidden=false;$('shell').classList.add('work-open');wide(false);
    $('workOriginal').value=text;
    $('workBefore').hidden=true;$('workCompare').setAttribute('aria-expanded','false');
    const files=Array.isArray(row.files)?row.files.filter(f=>typeof f==='string'):[];
    $('workAttachments').hidden=!files.length;$('workAttachments').open=false;
    $('workSourceLabel').textContent='Source attachments ('+files.length+')';
    $('workSources').replaceChildren(...files.map(name=>{
      const li=document.createElement('li');li.textContent=name;return li;
    }));
    $('workFormat').value=opened.format;
    showRevision();$('workText').focus();
    return true;
  }
  return {mount,button,open,sync,close,cleanup};
}
