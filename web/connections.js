"use strict";

// PC-only settings. Export content is inert text, never chat HTML or a URL.
function setupConnections(){
  let generation=0;
  const scope=()=>({topic:current||'',draft:current?'':pcFiles.request().draft||''});
  const action=(op,label,icon,cls='secondary mini',index='')=>
    `<button type="button" class="${cls}" data-connection="${op}" data-index="${index}">${I(icon)}${esc(label)}</button>`;
  const stamp=t=>Number.isFinite(t)?esc(when(t)):'Unavailable';
  const count=s=>`${esc(s.count)} ${s.kind==='calendar'?'event':'message'}${s.count===1?'':'s'}${s.truncated?' · Limited preview':''}`;
  const back=()=>action('back','Connections','ArrowLeft','mini');
  const disconnect=i=>action('disconnect','Disconnect & clear','Unplug','mini danger',i);

  function imports(rows){
    return `<section class="card stack">
      <div class="row wrap"><h3 class="grow">Mail &amp; calendar</h3>
        ${action('import','Import','Upload','primary mini')}
        <input id="connectionFile" type="file" hidden accept=".eml,.mbox,.ics" aria-label="Choose a mail or calendar export">
      </div>
      <p class="sub">Import one EML, MBOX or ICS file up to 8 MB. Only a read-only preview stays on this PC. No syncing, sending or remote images.</p>
      ${rows.map((s,i)=>`<div class="stack">
        <div><p><strong><bdi>${esc(s.target)}</bdi></strong></p>
          <p class="small">${esc(s.format.toUpperCase())} · ${count(s)}</p>
          <p class="small">Imported ${stamp(s.imported)} · Last access ${stamp(s.last_access)}</p></div>
        <div class="row wrap">${action('preview','Preview','Eye','secondary mini',i)}${disconnect(i)}</div>
      </div>`).join('')}
      ${rows.length?'<p class="small">Disconnect clears the preview for all PC sessions. Your original file stays unchanged.</p>':'<p class="small">No snapshots imported.</p>'}
    </section>`;
  }

  function folders(rows,context){
    const hasChat=context.topic||context.draft;
    return `<section class="card stack">
      <div class="row wrap"><h3 class="grow">Folders &amp; Git</h3>
        ${hasChat?btn('accessPicker','Manage access','FolderOpen','secondary mini'):''}</div>
      ${rows.map((r,i)=>`<div><p><bdi>${esc(r.path)}</bdi></p>
        <div class="row wrap"><small>${r.full?'Entire drive · ':''}${r.write?'Read &amp; write':'Read only'}</small>
          ${r.full===false?action('git','Inspect Git','Code2','secondary mini',i):''}</div></div>`).join('')}
      <p class="small">${!hasChat?'Open a chat to manage folder access.':rows.length?
        'These grants apply to this chat until revoked, sign-out or restart. Inspect Git reads local branch pointers in a selected folder only.':
        'No folders shared with this chat. Grant a repository folder to inspect its local branches.'}</p>
    </section>`;
  }

  function outputs(){
    const flows=data.offline?[]:data.workflows||[];
    const comfy=data.offline?'Off in offline mode.':data.autoComfy===true?
      'Image and video prompts start ComfyUI on this PC. Relay downloads missing pinned models from Hugging Face (up to 65 GB). Custom workflows are optional.':flows.length?
      `${flows.length} local workflow${flows.length===1?'':'s'}. Review each prompt before it runs.`:
      'No local workflows configured.';
    return `<section class="card stack">
      <h3>Office files</h3>
      <div><p><b>Word &amp; Slides</b> · ${data.model?'Ready to draft':'Select a model in Settings'}</p>
        <p class="small">${data.documentCopies?'Create and save verifies a separate copy in Relay Files.':'Enable document copies in Settings to create a verified copy.'} Send drafts for review.</p></div>
      <div><p><b>Verified workbook copies</b> · ${data.workbookCopies?'On':'Off'}</p>
        <p class="small">${data.workbookCopies?'Save a separate, checked copy of a supported print log.':'Enable verified copies in Settings to save checked print logs.'}</p></div>
    </section>
    <section class="card stack"><h3>ComfyUI</h3><p class="sub">${comfy}</p>
      ${flows.length?`<details><summary>Trusted workflow files</summary>${flows.map(f=>`<p><bdi>${esc(f.name)}</bdi></p>`).join('')}</details>`:''}
    </section>`;
  }

  function entry(row,calendar,index){
    const dates=calendar?
      [row.start,row.end?'until '+row.end+(row.all_day?' (exclusive)':''):'',row.all_day?'All day':row.timezone||'No time zone specified',row.recurring?'Recurring series · occurrences omitted':'']:
      [row.received?'Received '+row.received:'',row.sent?'Sent '+row.sent:''];
    const notes=[row.truncated?'Text shortened':'',row.omitted_attachments?'Attachments omitted':''];
    return `<details ${index===0?'open':''}><summary><bdi>${esc(row.position)} · ${esc(row.title)}</bdi></summary>
      <div class="stack"><p class="small">${esc(dates.filter(Boolean).join(' · ')||'Date unavailable')}</p>
        <p class="prose" dir="auto">${esc(row.text||'No plain text available.')}</p>
        ${notes.some(Boolean)?`<p class="small">${notes.filter(Boolean).join(' · ')}</p>`:''}</div>
    </details>`;
  }

  function preview(s,index){
    return `<div class="row wrap">${back()}${disconnect(index)}</div>
      <div><p><strong><bdi>${esc(s.target)}</bdi></strong></p>
        <p class="small">${count(s)} · Read only · Imported ${stamp(s.imported)}</p>
        <p class="small">Last access ${stamp(s.last_access)}</p></div>
      <p class="hint">This is text from your export. Disconnect clears the saved preview for all PC sessions.</p>
      ${s.entries.map((r,i)=>entry(r,s.kind==='calendar',i)).join('')}`;
  }

  function repository(r){
    return `<div>${back()}</div>
      <div><p><strong>Local Git · <bdi>${esc(r.target)}</bdi></strong></p>
        <p class="small">Read only · Checked ${stamp(r.last_access)}</p></div>
      <div class="card stack"><p>${r.detached?'Detached HEAD':`Branch · <bdi>${esc(r.branch)}</bdi>`}</p>
        ${r.commit?`<code>${esc(r.commit)}</code>`:'<p class="small">No local commit ID for this branch.</p>'}
      </div>
      <p class="small">Local pointers only. Relay did not fetch remotes, verify objects or check unsaved changes.</p>
      ${r.refs.length?`<details open><summary>Local branches${r.truncated?' · First '+r.refs.length:''}</summary>
        ${r.refs.map(ref=>`<p><bdi>${esc(ref.name)}</bdi> · <code>${esc(ref.commit.slice(0,12))}</code></p>`).join('')}</details>`:''}`;
  }

  async function open(){
    if(!ticket||!data?.pc)return;
    const seq=++generation, session=ticket, context=scope();
    popup('Connections','<div class="stack" id="connectionPanel" tabindex="-1"></div>','connections');
    const panel=$('connectionPanel');
    let rows=[], roots=[], pending=false;
    function active(){
      if(seq!==generation||session!==ticket||!data?.pc||liveDialog!=='connections'||
         !$('dialog').open||panel!==$('connectionPanel')||!panel.isConnected)return false;
      const now=scope();
      return now.topic===context.topic&&now.draft===context.draft;
    }
    function show(html){
      panel.innerHTML=html;
      $('dialog').scrollTop=0;
      panel.focus({preventScroll:true});
    }
    async function list(message=''){
      const result=await api('connections',{op:'list',...context});
      if(!active())return;
      rows=result.snapshots;
      roots=result.folders;
      show(`<div class="split">${btn('settings','Settings','ArrowLeft','mini')}${action('back','Refresh','RefreshCw')}</div>
        <p class="small">Owner workspace · This PC${data.offline?' · Offline':''}</p>
        ${message?`<p class="hint" role="status">${esc(message)}</p>`:''}
        ${imports(rows)}${folders(roots,context)}${outputs()}`);
    }

    async function run(op,index,file){
      if(!active()||pending)return;
      const row=rows[index],root=roots[index];
      if(op==='import')return $('connectionFile').click();
      if(op==='upload'){
        if(!file)return;
        if(!/\.(eml|mbox|ics)$/i.test(file.name)||file.size<=0||file.size>8*1024*1024)
          return notify('Choose one nonempty EML, MBOX or ICS file up to 8 MB.');
      }
      if((op==='preview'||op==='disconnect')&&!row)return;
      if(op==='git'&&root?.full!==false)return;
      pending=true;
      $('msg').textContent='';
      show('<p class="sub" role="status">'+(op==='upload'?'Importing snapshot…':'Checking local connections…')+'</p>');
      try{
        if(op==='upload'){
          await api('import_snapshot?name='+encodeURIComponent(file.name),{},file);
          if(active())await list('Snapshot is ready to preview.');
        }else if(op==='git'){
          const result=await api('connections',{op,root:root.id,...context});
          if(!active())return;
          if(result.id!==root.id)throw Error('Folder access changed. Refresh Connections.');
          show(repository(result));
        }else if(op==='preview'||op==='disconnect'){
          const result=await api('connections',{op,id:row.id,revision:row.revision});
          if(!active())return;
          if(op==='disconnect')await list('Snapshot disconnected and cleared.');
          else if(result.id===row.id&&result.revision===row.revision)show(preview(result,index));
          else throw Error('The snapshot changed. Refresh Connections.');
        }else await list();
      }catch(error){
        if(active()){
          show(`<div>${back()}</div>`);
          notify(error.message||'Refresh Connections to check the result.');
        }
      }finally{
        pending=false;
      }
    }
    panel.addEventListener('click',event=>{
      const button=event.target.closest('button[data-connection]');
      if(button&&panel.contains(button))return run(button.dataset.connection,button.dataset.index);
    });
    panel.addEventListener('change',event=>{
      if(event.target!==$('connectionFile'))return;
      const file=event.target.files?.[0];
      event.target.value='';
      return run('upload',null,file);
    });
    await run('back');
  }
  return {open};
}
