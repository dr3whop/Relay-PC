"use strict";

// The editor never feeds text into the composer. Only the dedicated copy
// callback receives a draft, and only on an explicit button press.
function setupWorkPanel({exportCopy,canvas}={}){
  const limit=50000, drafts=new Map();
  let panel,session,opened,width=42,drag=null,opening=0;
  const seen=new Set();
  const here=()=>!!(ticket&&data&&view==='chat'&&current);
  const scope=()=>[ticket,data?.draftScope,data?.pc,data?.project];
  const sameSession=()=>session&&scope().every((v,i)=>v===session[i]);
  const currentJob=id=>topicData.find(j=>j.id===id&&j.topic===current);
  const blocked=()=>voice.active||topicData.some(j=>['queued','running','applying','review'].includes(j.state)
    &&!(opened?.pending&&j.editedFrom===opened.id));
  function partialReply(job){
    if(!['chat','agent'].includes(job?.mode)||job.output||job.plan||typeof job.answer!=='string'||!job.answer.trim())return false;
    if(['failed','cancelled'].includes(job.state))return true;
    if(job.state!=='done')return false;
    let fence;
    for(const line of job.answer.split(/\r\n?|\n/)){
      const marker=/^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
      if(!marker)continue;
      if(!fence){
        if(marker[1][0]==='~'||!marker[2].includes('`'))fence=marker;
      }else if(marker[1][0]===fence[1][0]&&marker[1].length>=fence[1].length&&!marker[2].trim())fence=null;
    }
    const language=fence?.[2].trim().split(/\s+/,1)[0];
    return Boolean(language)&&!/^(?:text|txt|plaintext|markdown|md)$/i.test(language);
  }
  function original(job){
    if(job?.state!=='done'||partialReply(job)||!['chat','agent','docx','pptx','xlsx','pdf'].includes(job.mode)
      ||typeof job.answer!=='string'||typeof job.id!=='string'||!/^[a-zA-Z0-9_-]{1,64}$/.test(job.id))return '';
    let text=job.answer;
    if(job.output&&['docx','pptx','xlsx','pdf'].includes(job.mode)){
      const receipt='\n\n'+(job.documentCopy?'Saved and verified ':'Created ')+job.output+' in Relay Files.';
      if(text.endsWith(receipt))text=text.slice(0,-receipt.length);
    }
    return text.trim()&&text.length<=limit?text:'';
  }
  function button(job,{draft='Edit draft',canvasAction=true}={}){
    if(partialReply(job)){
      // Completed rows call this again after the next-steps area has rendered.
      if(!canvasAction||!/^[a-zA-Z0-9_-]{1,64}$/.test(job.id||''))return '';
      return `<div class="reply-recovery" role="group" aria-label="Partial draft">
        <p class="small" role="status">Partial draft. Relay does not automatically attach this draft to follow-up requests. Paste it into your next message or attach it as a plain-text file. Include the original requirements and ask Relay to continue from the last line.</p>
        ${btn('copy','Copy draft','Copy','secondary mini',job.id)}</div>`;
    }
    return (draft&&original(job)?btn('workPanel',draft,'Pencil','secondary mini',job.id):'')+
      (canvasAction&&sources(job).length?btn('canvas','Open in Canvas','PanelLeft','secondary mini',job.id):'');
  }
  function sources(job){
    return canvas&&job?.state==='done'&&/^[a-zA-Z0-9_-]{1,64}$/.test(job.id||'')
      ?canvasSources(job,original(job)):[];
  }
  const revision=()=>opened.versions[opened.at];
  const canSave=()=>data?.pc===true&&(!data.workspace||data.workspace.project==='owner')
    &&data.documentCopies===true&&typeof exportCopy==='function'
    &&!opened?.source&&currentJob(opened?.id)?.canExport!==false;
  function close(restoreFocus=true){
    opening++;
    if(!opened)return;
    const id=opened.id,restore=restoreFocus&&sameSession()&&here()&&current===opened.topic;
    opened=null;drag=null;
    panel.hidden=true;
    $('shell').classList.remove('work-open','work-wide','work-canvas');
    $('workPreview').replaceChildren();
    $('workInstruction').value='';
    for(const name of ['workText','workOriginal'])$(name).value='';
    $('workSources').replaceChildren();$('workHistory').replaceChildren();
    $('workStatus').textContent='';
    if(restore){
      // The message list can have been replaced by a refresh while editing.
      const trigger=Array.from($('page').querySelectorAll('button[data-do="workPanel"],button[data-do="canvas"]')).find(b=>b.dataset.id===id);
      (trigger||$('prompt')).focus();
    }
  }
  function cleanup(){
    close(false);
    drafts.clear();seen.clear();session=null;
  }
  function valid(){
    if(!opened)return false;
    if(!here()||!sameSession()){cleanup();return false}
    const row=currentJob(opened.id);
    const matches=opened.source?row?.state==='done'&&original(row)===opened.answer&&row.output===opened.output
      :original(row)===opened.versions[0].text;
    if(current!==opened.topic||!matches||blocked()){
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
    $('workCanvasControls').hidden=!opened.source;
    $('workCanvasActions').hidden=!opened.source;
    if(opened.source){
      $('workRewrite').disabled=opened.rewriting||!data.pc;
      $('workKeep').disabled=opened.saving||!data.pc||!v.text.trim();
      $('workDownload').disabled=!v.text.trim();
    }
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
    if(opened.source&&!$('workPreview').hidden)paintCanvasPreview($('workPreview'),opened.source,v.text);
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
  function canvasName(source,extension){
    const stem=(source.name||'Relay Canvas').replace(/\.[^.]+$/,'');
    return stem.slice(0,90)+extension;
  }
  function downloadCanvas(){
    if(!valid()||!opened.source)return;
    const url=URL.createObjectURL(new Blob([revision().text],{type:'text/plain;charset=utf-8'}));
    const link=document.createElement('a');link.href=url;link.download=canvasName(opened.source,opened.source.extension);
    document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  async function keepCanvas(){
    if(!valid()||!opened.source||!data.pc||opened.saving||!revision().text.trim())return;
    const draft=opened,v=revision(),format=draft.source;
    draft.saving=true;sync();
    try{
      const contents=format.extension==='.mmd'?'```mermaid\n'+v.text.replace(/\n?$/,'\n')+'```\n':v.text;
      const filename=canvasName(format,format.fileExtension);
      const name=await canvas.save(filename,contents);
      if(opened===draft&&valid())$('workStatus').textContent='Saved '+name+' in Relay Files. Attach it in any chat in this workspace.';
    }catch(error){if(opened===draft&&valid())$('workStatus').textContent=error.message;}
    finally{draft.saving=false;if(opened===draft)sync();}
  }
  async function rewriteCanvas(){
    if(!valid()||!opened.source||!data.pc||opened.rewriting)return;
    const field=$('workText'),instruction=$('workInstruction').value.trim();
    const draft=opened,v=revision(),text=v.text;
    const raw=text.slice(field.selectionStart,field.selectionEnd),selection=raw.trim();
    const start=field.selectionStart+raw.indexOf(selection),end=start+selection.length;
    if(!selection||selection.length>6000||!instruction){
      $('workStatus').textContent='Highlight up to 6,000 characters and describe the change.';return;
    }
    draft.rewriting=true;sync();$('workStatus').textContent='Rewriting your selection…';
    try{
      const answer=await canvas.rewrite({source:draft.id,selection,instruction,language:draft.source.language});
      if(opened!==draft||!valid())return;
      if(revision()!==v||v.text!==text){$('workStatus').textContent='The draft changed. Select the text and try again.';return;}
      const revised=text.slice(0,start)+answer+text.slice(end);
      if(revised.length>limit)throw Error('The replacement would exceed the Canvas length limit.');
      field.value=revised;edit({inputType:'insertReplacementText'});
      field.setSelectionRange(start,start+answer.length);field.focus();
      $('workStatus').textContent='Selection updated. Use Undo to restore the previous text.';
    }catch(error){if(opened===draft&&valid())$('workStatus').textContent=error.message;}
    finally{draft.rewriting=false;if(opened===draft)sync();}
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
          <p class="small" id="workHint">This tab keeps eight drafts and 16 revisions each. Save a copy before reloading or signing out.</p></div>
        <div id="workCanvasControls" hidden>
          <div class="work-row"><select id="workArtifact" aria-label="Artifact"></select>
            <button id="workShowPreview" type="button" aria-controls="workPreview" aria-expanded="false">Preview</button></div>
          <div id="workPreview" class="prose" role="region" aria-label="Artifact preview" hidden></div>
        </div>
        <details id="workAttachments"><summary id="workSourceLabel"></summary><ul id="workSources"></ul></details>
        <div class="work-row"><select id="workHistory" aria-label="Draft revision"></select>
          <button id="workUndo" type="button">Undo</button><button id="workRedo" type="button">Redo</button>
          <button id="workCompare" type="button" aria-controls="workBefore">Compare</button></div>
        <div class="work-sheets">
          <label id="workBefore" hidden>Original answer<textarea id="workOriginal" readonly spellcheck="false"></textarea></label>
          <label>Current draft<textarea id="workText" maxlength="${limit}" autocomplete="off" spellcheck="false"></textarea></label>
        </div>
        <div class="work-row"><small id="workCount"></small><button id="workCopy" type="button" class="secondary">Copy text</button></div>
        <div id="workCanvasActions" hidden>
          <div class="work-row"><button id="workDownload" type="button">Download</button>
            <button id="workKeep" type="button">Save as reusable artifact</button></div>
          <label for="workInstruction">Rewrite highlighted text</label>
          <div class="work-row"><input id="workInstruction" maxlength="1000" placeholder="Describe the change">
            <button id="workRewrite" type="button" class="primary">Rewrite selection</button></div>
        </div>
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
    $('workArtifact').onchange=()=>openCanvas(currentJob(opened?.id),$('workArtifact').value);
    $('workShowPreview').onclick=()=>{
      if(!valid()||!opened.source)return;
      const preview=$('workPreview');preview.hidden=!preview.hidden;
      $('workShowPreview').textContent=preview.hidden?'Preview':'Hide preview';
      $('workShowPreview').setAttribute('aria-expanded',String(!preview.hidden));
      if(preview.hidden)preview.replaceChildren();else paintCanvasPreview(preview,opened.source,revision().text);
    };
    $('workDownload').onclick=downloadCanvas;$('workKeep').onclick=keepCanvas;$('workRewrite').onclick=rewriteCanvas;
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
  async function openCanvas(job,id,automatic=false){
    if(!here()||!job)return false;
    if(!sameSession()){cleanup();session=scope()}
    const row=currentJob(job.id),available=sources(row),source=available.find(item=>item.id===id)||available[0];
    if(!source||blocked())return false;
    const pass=++opening,topic=current;
    let item=source;
    try{
      if(source.name)item=canvasFileSource(source,await canvas.read(source.name));
      if(pass!==opening||!here()||!sameSession()||current!==topic||blocked())return false;
      const latest=currentJob(row.id);
      if(latest?.state!=='done'||latest.output!==row.output||original(latest)!==original(row))return false;
      if(!item.text?.trim()||item.text.length>limit)throw Error('The artifact is empty or exceeds the Canvas length limit.');
    }catch(error){if(!automatic&&pass===opening&&sameSession())notify(error.message);return false;}
    // Textareas use LF for selection offsets even when an artifact uses CRLF.
    show(row,item.text.replace(/\r\n?/g,'\n'),{item,available},automatic);
    return true;
  }
  function observe(job){
    if(!canvas||!matchMedia('(min-width:1061px)').matches||!data.pc||opened||!job||seen.has(job.id))return;
    if(!sameSession()){cleanup();session=scope()}
    const items=sources(job);
    const item=items.find(row=>row.id!=='answer')||(['docx','pptx','pdf'].includes(job.mode)&&items[0]);
    if(!item)return;
    if(seen.size>=64)seen.delete(seen.values().next().value);
    seen.add(job.id);void openCanvas(job,item.id,true);
  }
  function open(job){
    if(!here()||!job)return false;
    if(!sameSession()){cleanup();session=scope()}
    const row=currentJob(job.id),text=original(row);
    if(!text)return false;
    if(blocked()){notify('Finish or stop the active task or recording first.');return false}
    opening++;
    show(row,text);
    return true;
  }
  function show(row,text,selection,automatic=false){
    mount();
    const item=selection?.item,key=item?row.id+':'+item.id:row.id;
    const prior=drafts.get(key);
    opened=prior?.topic===current&&prior.versions[0].text===text?prior:{
      id:row.id,topic:current,versions:[{n:0,text,copies:{}}],at:0,sequence:0,
      format:['pdf','pptx'].includes(row.mode)?row.mode:'docx',source:item,answer:original(row),output:row.output
    };
    opened.lastEdit=0;
    drafts.delete(key);drafts.set(key,opened);
    if(drafts.size>8)drafts.delete(drafts.keys().next().value);
    panel.hidden=false;$('shell').classList.add('work-open');wide(false);
    $('shell').classList.toggle('work-canvas',!!item);
    $('workTitle').textContent=item?'Canvas':'Working draft';
    $('workHint').hidden=!!item;
    $('workInstruction').value='';
    const preview=!!item&&['.html','.mmd','.svg'].includes(item.extension);
    $('workPreview').hidden=!preview;$('workPreview').replaceChildren();
    $('workShowPreview').textContent=preview?'Hide preview':'Preview';
    $('workShowPreview').setAttribute('aria-expanded',String(preview));
    if(item){
      const picker=$('workArtifact');
      picker.replaceChildren(...selection.available.map(row=>{
        const option=document.createElement('option');option.value=row.id;option.textContent=row.name||row.label;return option;
      }));picker.value=item.id;
    }
    $('workOriginal').value=text;
    $('workBefore').hidden=true;$('workCompare').setAttribute('aria-expanded','false');
    const files=Array.isArray(row.files)?row.files.filter(f=>typeof f==='string'):[];
    $('workAttachments').hidden=!files.length;$('workAttachments').open=false;
    $('workSourceLabel').textContent='Source attachments ('+files.length+')';
    $('workSources').replaceChildren(...files.map(name=>{
      const li=document.createElement('li');li.textContent=name;return li;
    }));
    $('workFormat').value=opened.format;
    showRevision();if(!automatic)$('workText').focus();
  }
  return {mount,button,open,openCanvas,observe,sync,close,cleanup};
}
