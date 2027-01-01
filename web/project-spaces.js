"use strict";

// The server owns the selection. Keep only the revisions the user actually
// saw in the open dialog, never a second store of project or note contents.
function setupProjectSpaces(){
  const forms=new WeakMap();
  const revision=n=>Number.isSafeInteger(n)&&n>=0;
  const length=s=>Array.from(s).length;
  const stale='This project or note changed. Reopen it before saving.';
  let writing=null;

  function state(){
    const w=data?.workspace;
    if(!ticket||data?.pc!==true||!revision(w?.version)||!revision(w.memoryRevision)
      ||typeof w.memory!=='boolean'||!Array.isArray(w.spaces))return null;
    const space=w.spaces.find(s=>s.id===w.project);
    if(!space||typeof space.name!=='string')return null;
    return {...w,name:space.name};
  }
  function sidebar(){
    const w=state();
    if(!w)return '';
    return `<button type="button" data-do="spacePicker" class="space-picker" aria-haspopup="dialog"
      title="Switch project · ${esc(w.name)}"><span>Project</span><bdi class="cut">${esc(w.name)}</bdi>${I('ChevronDown')}</button>`+
      btn('temporary','Temporary chat','MessageSquare','space-temporary');
  }
  function memory(){
    const w=state();
    if(!w)return false;
    const notes=data.notes,used=notes.reduce((sum,n)=>sum+length(n.value),0);
    const rows=notes.map((n,i)=>`<div class="listrow space-note">
      <p id="space-note-${i}" dir="auto">${esc(n.value)}</p>
      <div role="group" aria-label="Note ${i+1}" aria-describedby="space-note-${i}">
        ${btn('spaceEdit','Edit','','secondary mini',n.id)}
        ${btn('spaceDelete','Remove','','secondary mini danger',n.id)}
      </div></div>`).join('');
    screen('Memory',`Saved notes for <bdi>${esc(w.name)}</bdi>`,btn('spaceAdd','Add note','Plus','primary')+
      (data.sourceImprovements&&w.project==='owner'?btn('analysis','Improve Relay','ListChecks','secondary'):''),

      `<div class="stack space-memory"><div class="card split">
        <div><strong id="space-use">Use saved notes in this project</strong>
          <p id="space-explain" class="small">${w.memory?'Relay can include these notes in new requests.':'Notes stay here for review. Relay leaves them out of new requests.'} Existing messages stay unchanged.</p>
        </div>
        <button type="button" class="secondary space-toggle" role="switch" aria-checked="${w.memory}"
          aria-labelledby="space-use" aria-describedby="space-explain" data-do="spaceToggle"
          data-id="${w.version}-${w.memoryRevision}">${w.memory?'On':'Off'}</button>
      </div>
      <div class="split small"><span>${notes.length} ${notes.length===1?'note':'notes'}</span><span>${used} / 2,600 characters</span></div>
      ${rows?`<div class="list">${rows}</div>`:'<p>No notes saved for this project.</p>'}
      <p class="hint">Save preferences you want Relay to remember. Keep passwords and sensitive details out of notes.</p>
      <section id="assistantProfilesPanel" aria-label="Assistant profile"></section>
      <section id="learningPanel" aria-label="Project learning"></section>
      <section id="evidenceLearningPanel" aria-label="Evidence-based learning" hidden></section></div>`);
    return true;
  }
  function syncSwitch(){
    const root=$('spaceForm'),form=liveDialog==='spaces'&&forms.get(root);
    if(!form||!['picker','create'].includes(form.kind)||form.scope!==data?.draftScope||
      form.project!==data?.workspace?.project||form.version!==data?.workspace?.version)return;
    const pending=writing?.session===ticket;
    for(const button of root.querySelectorAll('[data-do="spaceSelect"],[data-do="spaceNew"],[data-do="spaceCreate"]'))
      button.disabled=pending;
    $('spacePending').textContent=pending?writing.message:'';
  }
  function show(w,kind,title,content,info={}){
    const status=['picker','create'].includes(kind)?'<div class="small" id="spacePending" role="status"></div>':'';
    popup(title,`<div id="spaceForm" class="stack">${content}${status}</div>`,'spaces');
    forms.set($('spaceForm'),{kind,scope:data.draftScope,project:w.project,version:w.version,...info});
    syncSwitch();
  }
  function picker(w){
    const options=w.spaces.map(s=>`<option value="${esc(s.id)}"${s.id===w.project?' selected':''}>${esc(s.name)}</option>`).join('');
    show(w,'picker','Switch project',`<label>Project<select id="spaceChoice">${options}</select></label>
      <p class="sub">Each project keeps its own chats, files and notes. Choose Personal for PC tools.</p>
      <div class="space-actions">${btn('spaceNew','New project','Plus')}${btn('spaceSelect','Switch project','','primary')}</div>`);
    $('spaceChoice').focus();
  }
  function create(w){
    show(w,'create','New project',`<label>Project name<input id="spaceName" autocomplete="off" maxlength="80" aria-describedby="space-name-help"></label>
      <p id="space-name-help" class="small">Use a unique name up to 40 characters. This opens a separate project for Chat and files.</p>
      ${btn('spaceCreate','Create and switch','Plus','primary')}`);
    $('spaceName').focus();
  }
  function note(w,action,id){
    const n=action==='spaceAdd'?null:data.notes.find(row=>row.id===id);
    if(action!=='spaceAdd'&&(!n||typeof n.id!=='string'||!n.id||!revision(n.revision)))throw Error(stale);
    const info=n?{id:n.id,revision:n.revision}:{};
    const where=`<p class="small">Project · <bdi>${esc(w.name)}</bdi> · Memory ${w.memory?'on':'off'}</p>`;
    if(action==='spaceDelete'){
      show(w,'remove','Remove this note?',where+`<p dir="auto" class="space-note-text">${esc(n.value)}</p>`+
        btn('spaceRemove','Remove note','Trash2','secondary danger'),info);
      return;
    }
    show(w,'note',n?'Edit note':'Add note',where+`<label>Note<textarea id="spaceNote" rows="4" maxlength="700" aria-describedby="space-count"></textarea></label>
      <span class="small" id="space-count"></span>${btn('spaceSave','Save note','Check','primary')}`,info);
    const input=$('spaceNote'),count=$('space-count');
    const update=()=>{count.textContent=length(input.value.trim())+' / 350 characters'};
    input.value=n?.value||'';
    input.oninput=update;
    update();
    input.focus();
  }
  function displayed(w,kind){
    const form=liveDialog==='spaces'&&forms.get($('spaceForm'));
    if(!form||form.kind!==kind||form.scope!==data.draftScope||form.project!==w.project||form.version!==w.version)
      throw Error(stale);
    if((kind==='note'||kind==='remove')&&view!=='memory')throw Error(stale);
    if(form.id&&!data.notes.some(n=>n.id===form.id&&n.revision===form.revision))throw Error(stale);
    return form;
  }
  async function save(w,route,body,form=null){
    const session=ticket;
    if(writing?.session===session)return;
    const switching=route==='spaces'&&['select','create'].includes(body.op);
    writing={session,message:switching?'Switching projects…':'Finish saving the current change before switching projects.'};
    syncSwitch();
    const same=()=>session===ticket&&data?.pc&&data.workspace?.project===w.project&&data.workspace.version===w.version;
    try{
      await api(route,body);
      if(!same())return;
      if(form&&liveDialog==='spaces'&&forms.get($('spaceForm'))===form)closePop();
      // Let the full home refresh replace project-scoped state together.
      // A partial response must never retarget a composer or an upload.
      await refresh(true);
    }catch(error){
      if(same())throw error;
    }finally{
      if(writing?.session===session){writing=null;syncSwitch()}
    }
  }
  async function execute(action,id){
    const w=state();
    if(!w)return false;
    const version=w.version;
    switch(action){
      case 'spacePicker':picker(w);break;
      case 'spaceNew':displayed(w,'picker');if(writing?.session!==ticket)create(w);break;
      case 'spaceSelect':{
        const form=displayed(w,'picker'),project=$('spaceChoice').value;
        if(writing?.session===ticket)return true;
        if(!w.spaces.some(s=>s.id===project))throw Error(stale);
        if(project===w.project)closePop();
        else await save(w,'spaces',{op:'select',version,project},form);
        break;
      }
      case 'spaceCreate':{
        const form=displayed(w,'create'),name=$('spaceName').value.trim();
        if(!name||length(name)>40)throw Error('Choose a project name of 1 to 40 characters.');
        await save(w,'spaces',{op:'create',version,name},form);
        break;
      }
      case 'spaceToggle':
        if(view!=='memory'||id!==version+'-'+w.memoryRevision)throw Error(stale);
        await save(w,'spaces',{op:'memory',version,memoryRevision:w.memoryRevision,enabled:!w.memory});
        break;
      case 'spaceAdd':case 'spaceEdit':case 'spaceDelete':
        if(view!=='memory')throw Error(stale);
        note(w,action,id);break;
      case 'spaceSave':{
        const form=displayed(w,'note'),value=$('spaceNote').value.trim();
        if(!value||length(value)>350||value.includes('\0'))throw Error('Enter a note of up to 350 characters.');
        if(form.id)await save(w,'edit_note',{id:form.id,revision:form.revision,value},form);
        else await save(w,'memory',{value},form);
        break;
      }
      case 'spaceRemove':{
        const form=displayed(w,'remove');
        await save(w,'remove_note',{id:form.id,revision:form.revision},form);
        break;
      }
      default:return false;
    }
    return true;
  }
  return {sidebar,memory,execute};
}

function setupPreviousSources(){
  const selected=new Map();
  const allowed=()=>data?.previousSources===true&&data.pc===true&&namedProject()&&
    view==='chat'&&current&&mode==='chat'&&!branchDraft;
  const scope=()=>JSON.stringify([ticket,data.draftScope,data.workspace.project,data.workspace.version,current,pageGeneration]);
  const unavailable='This previous source is unavailable, changed, or no longer belongs to this chat. Reattach the intended file from Project files.';
  const fileId=id=>typeof id==='string'&&/^[0-9a-f]{24}$/.test(id);

  function markup(){
    if(!allowed()||!topicData.some(job=>job.files?.length))return '';
    return `<section class="stack" aria-label="Previous sources" id="previousSourcesPicker">
      <button type="button" class="secondary" id="showPreviousSources">Show previous sources from this chat</button>
      <p class="small" role="status" aria-atomic="true" id="previousSourcesStatus"></p>
      <ul class="stack" id="previousSourcesList"></ul>
    </section>`;
  }

  function mount(){
    const panel=$('previousSourcesPicker');
    if(!panel||!allowed())return;
    const bound=scope(),topic=current,workspaceVersion=data.workspace.version;
    const show=$('showPreviousSources'),status=$('previousSourcesStatus'),list=$('previousSourcesList');
    const active=()=>panel.isConnected&&liveDialog==='attach'&&allowed()&&scope()===bound;
    let pending=false;
    const start=()=>{
      if(!active()||pending||busy||isUploading)return false;
      pending=true;
      panel.setAttribute('aria-busy','true');
      return true;
    };
    const finish=()=>{
      pending=false;
      if(active())panel.removeAttribute('aria-busy');
    };
    show.onclick=async()=>{
      if(!start())return;
      status.textContent='Checking previous sources…';
      try{
        const result=await api('previous_sources',{op:'list',topic,workspaceVersion});
        if(!active())return;
        const seen=new Set();
        if(result?.topic!==topic||result.workspaceVersion!==workspaceVersion||
          !Array.isArray(result.sources)||result.sources.length>16)throw Error(unavailable);
        const rows=result.sources.map(source=>{
          const turn=topicData.findIndex(job=>job.id===source?.turnId&&job.files.includes(source.name));
          const key=source?.turnId+':'+source?.fileId;
          if(turn<0||!fileId(source.fileId)||typeof source.name!=='string'||!source.name||
            typeof source.available!=='boolean'||seen.has(key))throw Error(unavailable);
          seen.add(key);
          return {source,turn:turn+1};
        });
        list.replaceChildren();
        for(const {source,turn} of rows){
          const item=document.createElement('li'),button=document.createElement('button');
          button.type='button';
          button.className='secondary mini';
          button.textContent='Attach '+source.name+' from message '+turn;
          button.disabled=!source.available;
          button.setAttribute('aria-pressed',String(files.includes(source.name)));
          item.append(button);
          if(!source.available){
            const detail=document.createElement('span');
            detail.className='small';
            detail.textContent=' Unavailable. Reattach the intended file from Project files.';
            item.append(detail);
          }
          button.onclick=async()=>{
            if(!active()||files.includes(source.name))return;
            if(files.length>=4){status.textContent='Attach up to four files.';return}
            if(!start())return;
            status.textContent='Verifying '+source.name+'…';
            try{
              const verified=await api('previous_sources',{op:'select',topic,workspaceVersion,
                turnId:source.turnId,fileId:source.fileId});
              if(!active()||busy||isUploading||files.includes(source.name))return;
              if(verified?.topic!==topic||verified.workspaceVersion!==workspaceVersion||
                 verified.turnId!==source.turnId||verified.fileId!==source.fileId||verified.name!==source.name)
                throw Error(unavailable);
              selected.set(source.name,{turnId:source.turnId,fileId:source.fileId,bound});
              try{useFile(source.name)}catch(error){selected.delete(source.name);throw error}
              button.setAttribute('aria-pressed','true');
              status.textContent='Attached '+source.name+'.';
            }catch{if(active())status.textContent=unavailable}
            finally{finish()}
          };
          list.append(item);
        }
        status.textContent=rows.length?'Choose each source to attach.':'No exact prior sources are available. Choose a file from Project files.';
      }catch{if(active()){list.replaceChildren();status.textContent=unavailable}}
      finally{finish()}
    };
  }

  function request(names,explicit){
    const refs=(names||[]).filter(name=>selected.has(name)).map(name=>selected.get(name));
    if(!refs.length)return [];
    if(!explicit||!allowed()||refs.some(ref=>ref.bound!==scope()))throw Error(unavailable);
    return refs.map(({turnId,fileId})=>({turnId,fileId}));
  }

  return {markup,mount,request,draftFiles:names=>names.filter(name=>!selected.has(name)),
    forget:name=>selected.delete(name),reset:()=>selected.clear()};
}
