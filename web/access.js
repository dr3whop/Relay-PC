"use strict";

function setupAccess(){
  const header=$('chatAccess'), footer=$('pcAccess');
  let draft='', roots=[], targets=[], auto=false, generation=0;
  const visible=()=>data?.pc&&(!data.workspace||data.workspace.project==='owner')&&(view==='new'||view==='chat');
  const call=(op,args={})=>api('access',{topic:current,draft,op,...args});
  const pathOf=(root,path)=>[root.path.replace(/[\\/]+$/,''),path.replaceAll('/','\\')].join('\\');
  const writeWarning='Untrusted files or instructions could cause unwanted changes.';
  const autoScope='Relay can save without review in Relay Files and writable locations. This applies only to this chat until you revoke access, sign out or restart Relay.';

  function summary(){
    header.hidden=footer.hidden=!visible();
    if(!visible())return;
    const n=roots.length, drives=roots.filter(r=>r.full).length, writable=roots.filter(r=>r.write).length;
    const unit=drives?(drives===n?'drive':'location'):'folder';
    const scope=n?n+' '+unit+(n===1?'':'s'):'File access';
    const details=n?(!writable?' · Read only':writable===n?' · Can edit':` · ${writable} writable`):'';
    const name=scope+details+(auto?' · Auto-save on':'');
    const concise=drives?scope:writable?`${writable} writable`:n?`${n} read only`:'File access';
    for(const button of [header,footer]){
      const label=button===header?(auto?'Auto-save':concise):name;
      button.innerHTML=I(auto?'Pencil':n?'FolderOpen':'Shield')+'<span>'+esc(label)+'</span>';
      button.title='File access for this chat'+(n||auto?' · '+name:'');
      button.setAttribute('aria-label',button.title);
      button.setAttribute('aria-haspopup','dialog');
      button.dataset.scope=auto||drives?'warning':n?'active':'none';
    }
  }

  function reset(){
    generation++;
    draft=visible()&&!current?Array.from(crypto.getRandomValues(new Uint8Array(12)),v=>v.toString(16).padStart(2,'0')).join(''):'';
    targets=[];roots=[];auto=false;
    summary();
  }
  function restore(access){
    if(!visible())return;
    const previousAuto=auto, previousCount=targets.length;
    roots=access?.roots||[];
    auto=!!access?.auto;
    targets=targets.filter(file=>roots.some(root=>root.id===file.root));
    summary();
    if(previousCount!==targets.length||auto!==previousAuto)renderComposer();
    if(auto!==previousAuto&&view==='chat'&&topicData.at(-1)?.state==='review')renderChat();
  }
  const request=()=>visible()?{draft,targets:targets.map(({root,path})=>({root,path}))}:{targets:[]};

  function chips(){
    if(!visible())return '';
    return targets.map(({root,path},i)=>{
      const location=roots.find(r=>r.id===root);
      const title=esc(location?pathOf(location,path):path);
      return `<button type="button" class="chip pc-reference" data-unref="${i}" title="${title}" aria-label="Detach PC file ${title}">
        ${I('HardDrive')}<span class="cut">${esc(path.split('/').pop())}</span>${I('X')}</button>`;
    }).join('');
  }
  function detach(event){
    if(!visible()||!event.currentTarget.isConnected)return;
    const button=event.target.closest('button[data-unref]');
    if(!button)return;
    targets.splice(Number(button.dataset.unref),1);
    renderComposer();
    if(liveDialog==='access'&&$('pcRows'))syncReferences();
  }
  $('chips').addEventListener('click',detach);

  function panel(title,html){
    popup(title,`<fieldset id="accessPanel" class="stack">${html}</fieldset>`,'access');
    const el=$('accessPanel');
    el.dataset.generation=String(generation);
    return el;
  }
  const activePanel=el=>liveDialog==='access'&&el.isConnected&&el.dataset.generation===String(generation)&&visible();
  function action(op,text,icon='',style='secondary mini',index=''){
    return `<button type="button" class="${style}" data-pc="${op}" data-index="${index}">${icon?I(icon):''}${esc(text)}</button>`;
  }
  function check(id,text){
    return `<label class="pc-check"><input type="checkbox" id="${id}"><span>${text}</span></label>`;
  }

  function open(){
    if(!visible()||busy)return;
    const el=panel('File access for this chat','<p class="sub" role="status">Checking access…</p>');
    change(el,'status');
  }
  header.addEventListener('click',open);
  footer.addEventListener('click',open);

  async function change(el,op,args={}){
    if(!activePanel(el)||el.disabled)return;
    const session=generation, wasAuto=auto;
    $('msg').textContent='';
    el.disabled=true;
    try{
      const result=await call(op,args);
      if(session!==generation||!visible()||op==='status'&&!activePanel(el))return;
      if(op==='pick'){
        if(activePanel(el)&&result.path)$('pcPath').value=result.path;
        return;
      }
      restore(result);
      if(activePanel(el))settings(wasAuto&&!auto&&['add','remove','full'].includes(op));
    }catch(e){
      if(activePanel(el))notify(e.message);
    }finally{
      el.disabled=false;
    }
  }

  function settings(autoReset=false){
    const grants=roots;
    const places=grants.map((r,i)=>`<div class="pc-place">
      <button type="button" data-pc="browse" data-index="${i}" title="Browse ${esc(r.path)}">
        ${I(r.full?'HardDrive':'FolderOpen')}
        <span class="grow"><bdi>${esc(r.path)}</bdi>
          <small>${r.full?'Entire drive · ':''}${r.write?'Read & write':'Read only'}</small></span>
        ${I('ChevronRight')}
      </button>
      ${action('remove','Revoke','','mini danger',i)}
    </div>`).join('');
    const el=panel('File access for this chat',`
      <section class="pc-auto ${auto?'pc-enabled':''}">
        <button type="button" role="switch" aria-checked="${auto}" aria-describedby="pcPolicy pcRisk" data-pc="auto">
          ${I('Pencil')}<span class="grow">Save files automatically</span>
          <span aria-hidden="true">${auto?'On':'Off'}</span><span class="pc-switch" aria-hidden="true"></span>
        </button>
        <p class="small" id="pcPolicy">${auto?'':'If enabled, '}${autoScope}</p>
        <p class="small" id="pcRisk">${writeWarning}</p>
      </section>
      ${autoReset?'<p class="hint" role="status">Folder permissions changed. Automatic saves are off.</p>':''}
      <section class="pc-section">
        <div class="split"><h3>PC locations</h3>${roots.length||auto?action('clear','Revoke all','X','mini danger'):''}</div>
        ${places?`<div class="list">${places}</div>`:'<p class="sub">No PC folders shared with this chat.</p>'}
        <p class="small">Choose a location to attach a file. To edit a file, grant write access, select <b>Agent</b> and describe the changes. Chats using PC access stay on this PC.</p>
      </section>
      <section class="pc-section">
        <label for="pcPath">Add a folder</label>
        <div class="row"><input id="pcPath" placeholder="C:\\Projects" autocomplete="off" spellcheck="false">
          ${action('pick','Choose…','FolderOpen')}</div>
        ${check('pcWrite','Allow edits and new files in the folder I add')}
        <div class="pc-add">${action('relay','Use Relay Files')}${action('add','Add folder','Plus','primary mini')}</div>
        <p class="small">Changing folder access turns automatic saves off.</p>
      </section>
      <details class="pc-full">
        <summary>Access all local drives</summary>
        <div class="pc-section">
          <p>This replaces the current folder list and can expose sensitive files across the PC. With writes allowed, files on any of these drives could change. Use a single trusted folder when possible.</p>
          ${check('pcFullWrite','Allow edits and new files on all local drives')}
          ${check('pcAcknowledge','I understand the risk of granting this chat access to all local drives.')}
          <button type="button" class="secondary danger" data-pc="full" disabled>Grant read access to all drives</button>
        </div>
      </details>
      ${btn('close','Done','Check','primary mini')}`);
    const full=el.querySelector('[data-pc="full"]');
    $('pcFullWrite').addEventListener('change',()=>{
      $('pcAcknowledge').checked=false;
      full.disabled=true;
      full.textContent=$('pcFullWrite').checked?'Grant read and write access to all drives':'Grant read access to all drives';
    });
    $('pcAcknowledge').addEventListener('change',()=>{full.disabled=!$('pcAcknowledge').checked});
    el.addEventListener('click',event=>{
      const button=event.target.closest('button[data-pc]');
      if(!button||el.disabled||!activePanel(el))return;
      const op=button.dataset.pc, root=grants[button.dataset.index];
      if(op==='browse')return browse(root);
      if(op==='remove')return change(el,op,{root:root.id});
      if(op==='auto')return change(el,op,{enabled:!auto});
      if(op==='clear'||op==='pick')return change(el,op);
      if(op==='add'||op==='relay'){
        const path=op==='relay'?data.folder:$('pcPath').value.trim();
        if(!path){$('pcPath').focus();notify('Choose a folder or enter its full path.');return}
        return change(el,'add',{path,write:$('pcWrite').checked});
      }
      if(op==='full'&&$('pcAcknowledge').checked)change(el,op,{confirm:true,write:$('pcFullWrite').checked});
    });
  }

  function syncReferences(){
    const total=files.length+targets.length;
    $('pcFileCount').textContent=`${total} of 4 files attached`;
    $('pcSelected').innerHTML=chips();
    $('pcSelected').hidden=!targets.length;
    for(const button of $('pcRows').querySelectorAll('button[data-ref]')){
      const chosen=targets.some(t=>t.root===button.dataset.ref&&t.path===button.dataset.path);
      button.setAttribute('aria-pressed',String(chosen));
      button.disabled=!chosen&&total>=4;
      button.lastElementChild.innerHTML=I(chosen?'Check':'Plus');
    }
  }

  function browse(root){
    const el=panel('Browse PC files',`
      <div class="split">${action('back','File access','ArrowLeft')}${action('up','Up one folder','FolderOpen')}</div>
      <div class="pc-breadcrumb" id="pcLocation" dir="ltr"></div>
      <input type="search" id="pcSearch" aria-label="Search current folder" placeholder="Search this folder" maxlength="100" autocomplete="off">
      <div class="row wrap" id="pcSelected"></div>
      <div class="list" id="pcRows" role="group" aria-label="Files and folders"></div>
      <div class="split" id="pcPaging">${action('prev','Previous','ChevronLeft')}<small id="pcRange"></small>${action('next','Next','ChevronRight')}</div>
      <div class="split"><small role="status" id="pcFileCount"></small>${btn('close','Done','Check','primary mini')}</div>`);
    const input=$('pcSearch'), list=$('pcRows');
    let path='', offset=0, sequence=0, timer;
    function refreshRows(delay=0){
      clearTimeout(timer);
      const id=++sequence;
      const relevant=()=>id===sequence&&activePanel(el);
      const args={root:root.id,path,offset,search:input.value.trim()};
      $('pcLocation').textContent=path?pathOf(root,path):root.path;
      el.querySelector('[data-pc="up"]').disabled=!path;
      $('pcPaging').hidden=true;
      list.innerHTML='<p class="hint" role="status">Loading folder…</p>';
      syncReferences();
      timer=setTimeout(async()=>{
        if(!relevant())return;
        try{
          const {items,more}=await call('browse',args);
          if(!relevant())return;
          list.innerHTML=items.map(item=>{
            const size=item.size<1024?item.size+' B':item.size<1048576?Math.ceil(item.size/1024)+' KB':(item.size/1048576).toFixed(1)+' MB';
            return `<button type="button" class="listrow" data-path="${esc(item.path)}" ${item.directory?'':`data-ref="${esc(root.id)}"`} title="${esc(item.name)}">
              ${I(item.directory?'FolderClosed':'File')}<span class="grow cut">${esc(item.name)}</span>
              ${item.directory?'':`<small>${esc(size)}</small>`}<span>${I(item.directory?'ChevronRight':'Plus')}</span></button>`;
          }).join('')||`<p class="hint" role="status">${args.search?'No matching files or folders.':'This folder is empty.'}</p>`;
          list.scrollTop=0;
          $('pcPaging').hidden=!more&&!offset;
          $('pcRange').textContent=items.length?`${offset+1}–${offset+items.length}`:'No more files';
          el.querySelector('[data-pc="prev"]').disabled=!offset;
          el.querySelector('[data-pc="next"]').disabled=!more;
          syncReferences();
        }catch(e){
          if(relevant())list.innerHTML=`<p class="hint" role="alert">${esc(e.message)}</p>`;
        }
      },delay);
    }
    function go(next){
      path=next;offset=0;input.value='';refreshRows();
    }
    input.addEventListener('input',()=>{offset=0;refreshRows(180)});
    $('pcSelected').addEventListener('click',detach);
    el.addEventListener('click',event=>{
      const button=event.target.closest('button[data-pc],button[data-path]');
      if(!button||button.disabled||!activePanel(el))return;
      const {pc,path:next,ref}=button.dataset;
      if(pc==='back')return open();
      if(pc==='up')return go(path.split('/').slice(0,-1).join('/'));
      if(pc==='next'||pc==='prev'){offset=Math.max(0,offset+(pc==='next'?400:-400));return refreshRows()}
      if(!ref)return go(next);
      const i=targets.findIndex(t=>t.root===root.id&&t.path===next);
      if(i>=0)targets.splice(i,1);
      else if(files.length+targets.length<4)targets.push({root:root.id,path:next});
      syncReferences();renderComposer();
    });
    refreshRows();
  }

  function review(job){
    if(!data?.pc)return '<p class="hint">Review this file change in Relay on your PC.</p>';
    const p=job.plan, editing=p.operation==='Edit';
    return `<div class="approval card stack pc-review">
      <div class="row">${I('ShieldCheck')}<h3>${editing?'Edit this file?':'Create this file?'}</h3></div>
      <code class="pc-breadcrumb" dir="ltr">${esc(p.name)}</code>
      ${editing?`<p class="sub">${p.backup?'Relay will back up the original before saving.':'This replaces the original file without a backup.'}</p>`:''}
      ${p.hex?'<p class="hint">Binary file change. The preview shows bytes in hexadecimal.</p>':''}
      <div class="pc-previews">${editing?`<div><b>Current excerpt</b><pre>${esc(p.before)}</pre></div>`:''}
        <div><b>${editing?'Replacement':'Proposed content'}</b><pre>${esc(p.content)}</pre></div></div>
      <div class="row wrap">${btn('approve','Approve & save','Check','primary',job.id)}${btn('decline','Decline','','secondary',job.id)}</div>
      ${auto?'':`<div class="pc-always"><p class="small">To skip future file reviews, allow writes below. ${autoScope} ${writeWarning}</p>
        ${btn('allowChat','Save & allow writes for this chat','Pencil','secondary',job.id)}</div>`}
    </div>`;
  }

  return {reset,restore,request,chips,review,open,get auto(){return auto},get hasGrant(){return auto||roots.length>0}};
}
