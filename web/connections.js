"use strict";

// PC-only settings. Export content is inert text, never chat HTML or a URL.
function setupConnections(ready=()=>true){
  let generation=0;
  const scope=()=>({topic:current||'',draft:current?'':pcFiles.request().draft||''});
  const coding=()=>data?.pc&&!data.offline&&data.repositoryCoding===true&&data.workspace?.project==='owner'&&ready();
  const action=(op,label,icon,cls='secondary mini',index='',accessibleName='')=>
    `<button type="button" class="${cls}" data-connection="${op}" data-index="${index}"${accessibleName?` aria-label="${esc(accessibleName)}"`:''}>${I(icon)}${esc(label)}</button>`;
  const stamp=t=>Number.isFinite(t)?esc(when(t)):'Unavailable';
  const count=s=>`${esc(s.count)} ${s.kind==='calendar'?'event':'message'}${s.count===1?'':'s'}${s.truncated?' · Limited preview':''}`;
  const back=(codeOnly=false)=>action('back',codeOnly?'Folders':'Connections','ArrowLeft','mini');
  const inspectGit=(root,index,label='Inspect Git')=>
    action('git',label,'Code2','secondary mini',index,label+' for '+root.path);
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

  function folders(rows,context,codeOnly){
    const hasChat=context.topic||context.draft;
    const places=rows.map((r,i)=>codeOnly&&(r.full||!r.write)?'':`<div><p><bdi>${esc(r.path)}</bdi></p>
      <div class="row wrap"><small>${r.full?'Entire drive · ':''}${r.write?'Read &amp; write':'Read only'}</small>
        ${r.full===false?inspectGit(r,i):''}</div></div>`).join('');
    if(codeOnly)return `<p class="sub">Choose a local Git repository. Relay can write Python, test a copy and try fixes. It leaves changes in the working folder without committing or pushing.</p>
      ${places?`<section class="card stack"><h3>Writable folders in this chat</h3>${places}</section>`:''}
      <section class="card stack">
        <label>Repository folder<input id="repoRoot" autocomplete="off" spellcheck="false" placeholder="C:\\Projects\\example"></label>
        <div class="row wrap">${data.repositoryCopy?action('self','Use Relay copy','Code2'):''}
          ${action('pick','Choose folder','FolderOpen')}${action('grant','Grant read & write','Plus','primary mini')}</div>
        <p class="small">Choose a trusted clone. This gives the chat access to the entire folder and turns off automatic saves. To edit Relay itself, use a separate clone.</p>
        ${btn('accessPicker','Manage access','FolderOpen','secondary mini')}
      </section>`;
    return `<section class="card stack">
      <div class="row wrap"><h3 class="grow">Folders &amp; Git</h3>
        ${hasChat?btn('accessPicker','Manage access','FolderOpen','secondary mini'):''}</div>
      ${places}
      ${hasChat&&coding()?btn('connections','Code with Relay','Code2','secondary mini','code'):''}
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

  function codeForm(){
    return `<fieldset class="card stack" id="repoForm">
      <legend>Code with Relay</legend>
      <label>What should change?<textarea id="repoGoal" rows="3" maxlength="2000" placeholder="Fix rounding when the invoice contains a discount."></textarea></label>
      <label>Python file to edit or create<input id="repoPath" maxlength="180" spellcheck="false" autocomplete="off" placeholder="billing.py"></label>
      <p class="small">Enter paths relative to the repository. Use existing folders and UTF-8 files. To edit Relay itself, use a separate clone.</p>
      <label>Test file (optional)<input id="repoTest" maxlength="180" spellcheck="false" autocomplete="off" placeholder="tests/test_billing.py"></label>
      <p class="small">Choose a unittest file that imports your code. Relay tries up to three versions in isolation. Leave this blank to check syntax only and review before saving.</p>
      <details><summary>Focus on a function or include other files</summary><div class="stack">
        <label>Function, method or class<input id="repoSymbol" maxlength="120" spellcheck="false" autocomplete="off" placeholder="Invoice.round"></label>
        <p class="small">Select a symbol for a large file. The selected code can contain up to 12,000 characters.</p>
        <label>Other Python files<textarea id="repoSupport" maxlength="730" rows="3" spellcheck="false" placeholder="tax.py"></textarea></label>
        <p class="small">Add up to four dependencies, one path per line. Tests can use the selected files and part of the Python standard library.</p>
      </div></details>
      <label class="row"><input type="checkbox" id="repoJournal"><span>Keep a private repair journal</span></label>
      <label class="row"><input type="checkbox" id="repoSave" disabled><span>Save without review if the selected tests pass</span></label>
      <p class="small">Only skip review for trusted changes. Tests can miss bugs and unsafe behavior.</p>
      <button type="button" class="primary" data-connection="code" id="repoRun">Check &amp; review</button>
    </fieldset>`;
  }

  function manifestForm(){
    return `<fieldset class="stack"><legend>Inspect selected files</legend>
      <label>Two to four relative Python paths, one per line
        <textarea id="connectionManifestPaths" rows="4" maxlength="1800"></textarea>
      </label>
      ${action('git-manifest','Read file manifest','FileText')}
      <div id="connectionManifestResult" role="status"></div>
    </fieldset>`;
  }

  function repository(r,editable,codeOnly,manifestAvailable){
    return `<div>${back(codeOnly)}</div>
      <div><p><strong>Local Git · <bdi>${esc(r.target)}</bdi></strong></p>
        <p class="small">${editable?'Working files writable':'Read only'} · Checked ${stamp(r.last_access)}</p>
        <p>${r.detached?'Detached HEAD':`Branch · <bdi>${esc(r.branch)}</bdi>`}</p>
        ${r.commit?`<p><code>${esc(r.commit)}</code></p>`:'<p class="small">No local commit ID for this branch.</p>'}
      </div>
      ${editable?codeForm():coding()?'<p class="hint">To code here, grant read and write access to a repository on a branch with at least one commit.</p>':''}
      ${manifestAvailable?manifestForm():''}
      <p class="small">Local pointers only. Relay did not fetch remotes, verify objects or check unsaved changes.</p>
      ${r.refs.length?`<details ${editable?'':'open'}><summary>Local branches${r.truncated?' · First '+r.refs.length:''}</summary>
        ${r.refs.map(ref=>`<p><bdi>${esc(ref.name)}</bdi> · <code>${esc(ref.commit.slice(0,12))}</code></p>`).join('')}</details>`:''}`;
  }

  async function open(codeOnly=false,handoff=null){
    if(!ticket||!data?.pc)return;
    const session=ticket, context=scope(), version=data.workspace?.version, project=data.workspace?.project;
    if(codeOnly&&(!coding()||!(context.topic||context.draft)))return;
    const seq=++generation;
    popup(codeOnly?'Code with Relay':'Connections','<div><div class="hint" id="connectionGitStatus" role="status"></div>'+
      '<div class="stack" id="connectionPanel" tabindex="-1"></div></div>','connections');
    const panel=$('connectionPanel'),gitStatus=$('connectionGitStatus');
    let rows=[], roots=[], pending=false, inspected=null, submission=null, manifestRoot=null;
    function sameChat(){
      if(seq!==generation||session!==ticket||!data?.pc||
         version!==data.workspace?.version||project!==data.workspace?.project)return false;
      const now=scope();
      return now.topic===context.topic&&now.draft===context.draft;
    }
    const active=()=>sameChat()&&liveDialog==='connections'&&$('dialog').open&&panel===$('connectionPanel')&&panel.isConnected;
    function show(html){
      panel.innerHTML=html;
      $('dialog').scrollTop=0;
      panel.focus({preventScroll:true});
    }
    const meshLabels={inference:'Text inference',library:'Personal Library',video:'Video renders',music:'Music renders'};
    function meshCard(){
      return `<details class="stack"><summary>Advanced · Mesh Satellite Nodes</summary>
        <p class="small">Give one Tailscale peer selected ways to use this PC. Keys expire after eight hours and are revoked if Relay restarts.</p>
        ${action('mesh-list','Find private peers','Link')}
        <div id="meshStatus" class="stack" role="status"></div></details>`;
    }
    function meshList(result){
      return `<p class="small">Private HTTPS endpoint · ${esc(result.origin)}</p>
        ${result.peers.length?`<label>Satellite device<select id="meshPeer">${result.peers.map(peer=>
          `<option value="${esc(peer.id)}">${esc(peer.label)}</option>`).join('')}</select></label>
          <fieldset id="meshScopes"><legend>Allow this node to use</legend>${Object.entries(meshLabels).map(([scope,label])=>
          `<label><input type="checkbox" value="${scope}"> ${label}</label>`).join('')}</fieldset>
          ${action('mesh-grant','Create node key','KeyRound')}`:'<p>No eligible peers detected.</p>'}
        ${result.nodes.map(node=>`<div class="split"><p><strong>${esc(node.label)}</strong> ·
          ${esc(node.scopes.map(scope=>meshLabels[scope]).join(', '))}</p>
          ${action('mesh-revoke','Revoke','X','secondary mini',esc(node.id))}</div>`).join('')}`;
    }
    async function meshAction(op,index){
      pending=true;
      const status=$('meshStatus');
      try{
        if(op==='grant'){
          const scopes=[...status.querySelectorAll('#meshScopes input:checked')].map(input=>input.value);
          if(!scopes.length)throw Error('Choose at least one scope.');
          const value=await api('mesh_settings',{op,peer:$('meshPeer').value,scopes});
          if(!active())return;
          const config=JSON.stringify({base_url:value.endpoint,api_key:value.key,scopes:value.scopes},null,2);
          status.innerHTML=`<p>Copy the settings to that satellite. The key is shown once.</p>
            <label>Satellite settings<textarea readonly autocomplete="off" spellcheck="false">${esc(config)}</textarea></label>
            ${action('mesh-list','Return to node grants','ArrowLeft')}`;
          status.querySelector('textarea').select();
          return;
        }
        if(op==='revoke')await api('mesh_settings',{op,id:index});
        const value=await api('mesh_settings',{op:'list'});
        if(active())status.innerHTML=meshList(value);
      }catch(error){if(active())notify(error.message)}
      finally{pending=false}
    }
    function localApiCard(){
      return `<details class="stack"><summary>Advanced · Local API</summary>
        <p class="small">Connect a trusted app on this PC to Personal Chat. The app can read results and start Relay tasks using your current permissions.</p>
        <div class="split">${action('local-api-share','Copy Local API Endpoint & Key','Copy')}${action('local-api-stop','Revoke local API key','X')}</div>
        <div id="localApiStatus" class="stack" role="status"></div></details>`;
    }
    async function localApiAction(op){
      pending=true;
      try{
        const result=await api('local_api_settings',{op});
        if(!active())return;
        const status=$('localApiStatus');
        if(op==='stop'){status.textContent='Local API key revoked.';return;}
        const config=JSON.stringify({base_url:result.endpoint,api_key:result.key,model:result.model},null,2);
        let copied=false;
        try{await navigator.clipboard.writeText(config);copied=true;}catch{}
        if(active())status.innerHTML=`<p>${copied?'Local API settings copied.':'Copy the highlighted local API settings.'} Treat the access key like a password.</p>
          <label>Local API settings<textarea readonly spellcheck="false" autocomplete="off">${esc(config)}</textarea></label>`;
        if(active()&&!copied)status.querySelector('textarea').select();
      }catch(error){if(active())$('localApiStatus').textContent=error.message;}
      finally{pending=false;}
    }
    function mcpCard(){
      return `<details class="stack"><summary>Advanced · Connect other apps with MCP</summary>
        <p class="small">Choose which local apps Relay can use and which Relay tools those apps can call.</p>
        <p class="small">Choose Show setup for the file location. Save the approved tool names there, then choose Find tools.
        To connect a client to Relay, list the tools to share and choose Create access key.</p>
        <details><summary>Example setup file</summary><pre>{
  "servers": {},
  "exports": ["library_search"]
}</pre></details>
        <div class="split">${action('mcp-status','Show setup','Link')}${action('mcp-discover','Find tools','RefreshCw')}
        ${action('mcp-share','Create access key','KeyRound')}${action('mcp-stop','Stop sharing','X')}</div>
        <div id="mcpStatus" class="stack" role="status"></div></details>`;
    }
    async function mcpAction(op){
      pending=true;
      try{
        const result=await api('mcp_settings',{op});
        if(!active())return;
        $('mcpStatus').innerHTML=`<p class="small">Private setup file <code>${esc(result.config)}</code></p>
          <p>${result.tools.length?esc(result.tools.join(', ')):'No connected tools.'}</p>
          ${result.errors.length?`<p>Check ${esc(result.errors.join(', '))}.</p>`:''}
          <p>${result.sharing?'Sharing approved tools on this PC.':'Sharing is off.'}
          ${result.exports.length?esc(result.exports.join(', ')):''}</p>
          ${result.token?`<label>Local endpoint<input readonly value="${esc(result.endpoint)}"></label>
            <label>Access key<input readonly autocomplete="off" value="${esc(result.token)}"></label>`:''}`;
      }catch(error){if(active())$('mcpStatus').textContent=error.message;}
      finally{pending=false;}
    }
    async function list(message=''){
      const result=await api('connections',{op:'list',...context});
      if(!active())return;
      rows=result.snapshots;
      roots=result.folders;
      if(codeOnly)return show(`${message?`<p class="hint" role="status">${esc(message)}</p>`:''}${folders(roots,context,true)}`);
      show(`<div class="split">${btn('settings','Settings','ArrowLeft','mini')}${action('back','Refresh','RefreshCw')}</div>
        <p class="small">Owner workspace · This PC${data.offline?' · Offline':''}</p>
        ${message?`<p class="hint" role="status">${esc(message)}</p>`:''}
        ${imports(rows)}${folders(roots,context)}${outputs()}${data.offline?'':mcpCard()+localApiCard()+(project==='owner'?meshCard():'')}`);
    }

    async function connect(op){
      if(!codeOnly||!coding())return;
      const input=$('repoRoot'),path=input.value.trim();
      if(op==='self'){
        if(data.repositoryCopy)input.value=data.repositoryCopy;
        return;
      }
      if(op==='grant'&&!path)return notify('Choose a repository folder first.');
      pending=true;
      input.disabled=true;
      $('msg').textContent='';
      try{
        if(op==='pick'){
          const result=await api('access',{op,...context});
          if(active()&&result.path)input.value=result.path;
        }else{
          const access=await api('access',{op:'add',...context,path,write:true});
          if(sameChat())pcFiles.restore(access);
          if(active())await list('Folder shared with this chat. Choose Inspect Git to start.');
        }
      }catch(error){if(active())notify(error.message)}
      finally{pending=false;input.disabled=false}
    }

    async function startCode(){
      if(!inspected||!coding())return;
      const form=$('repoForm'),prompt=$('repoGoal').value.trim(),path=$('repoPath').value.trim();
      const symbol=$('repoSymbol').value.trim(),test=$('repoTest').value.trim();
      const support=$('repoSupport').value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
      if(!prompt||!path)return notify('Enter the change and a relative Python file path.');
      if(support.length>4)return notify('Choose up to four other Python files.');
      const journal=Boolean(handoff)||$('repoJournal')?.checked===true;
      const save=!journal&&!!test&&!$('repoSave').disabled&&$('repoSave').checked;
      const body={...context,...inspected,prompt,path,symbol,test,support,save,...(journal?{journal:true}:{}),
        ...(handoff?{handoffTaskId:handoff.taskId}:{})};
      const signature=JSON.stringify(body);
      if(submission?.signature!==signature)submission={signature,
        requestId:Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('')};
      pending=true;
      form.disabled=true;
      $('msg').textContent='';
      try{
        const job=await api('repository',{...body,requestId:submission.requestId});
        if(active()&&coding())await showRepositoryJob(job);
      }catch(error){
        if(active())notify(error.name==='TypeError'?'Could not confirm the request. Check Tasks before trying again.':error.message);
      }
      finally{pending=false;form.disabled=false}
    }

    async function readManifest(){
      if(!manifestRoot||codeOnly||project!=='owner')return;
      const paths=$('connectionManifestPaths'),result=$('connectionManifestResult');
      const selection=paths.value;
      const files=selection.split(/\r?\n/).map(path=>path.trim()).filter(Boolean);
      result.textContent='';
      if(files.length<2||files.length>4){
        result.textContent='Enter two to four relative Python paths.';
        return;
      }
      pending=true;
      try{
        const snapshot=await api('connections',{op:'git-manifest',...context,...manifestRoot,files});
        if(!active()||paths.value!==selection)return;
        if(snapshot.kind!=='observed_snapshot')throw Error('File manifest unavailable.');
        result.innerHTML=`<p>Observed snapshot · <bdi>${esc(snapshot.branch)}</bdi> · <code>${esc(snapshot.commit)}</code></p>
          <ul>${snapshot.files.map(file=>`<li><bdi>${esc(file.path)}</bdi> · ${esc(file.bytes)} bytes · SHA-256 <code>${esc(file.sha256)}</code></li>`).join('')}</ul>`;
      }catch(error){
        if(active()&&paths.value===selection)result.textContent=error.message||'Could not read the file manifest.';
      }finally{
        pending=false;
      }
    }

    async function run(op,index,file){
      if(!active()||pending)return;
      if(op.startsWith('mcp-'))return mcpAction(op.slice(4));
      if(op.startsWith('mesh-'))return meshAction(op.slice(5),index);
      if(op.startsWith('local-api-'))return localApiAction(op.slice(10));
      if(op==='pick'||op==='grant'||op==='self')return connect(op);
      if(op==='code')return startCode();
      if(op==='git-manifest')return readManifest();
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
      inspected=submission=manifestRoot=null;
      $('msg').textContent='';
      const gitButtons=op==='git'?[...(panel.querySelectorAll?.('button[data-connection]:enabled')||[])]:null;
      let retryGit=false;
      if(gitButtons){
        panel.focus({preventScroll:true});
        for(const button of gitButtons)button.disabled=true;
        panel.setAttribute('aria-busy','true');
        gitStatus.textContent='Inspecting Git for '+root.path+'…';
      }else show('<p class="sub" role="status">'+(op==='upload'?'Importing snapshot…':'Checking local connections…')+'</p>');
      try{
        if(op==='upload'){
          await api('import_snapshot?name='+encodeURIComponent(file.name),{},file);
          if(active())await list('Snapshot is ready to preview.');
        }else if(op==='git'){
          const result=await api('connections',{op,root:root.id,...context});
          if(!active())return;
          if(result.id!==root.id)throw Error('Folder access changed. Check the '+(codeOnly?'Folders':'Connections')+' list.');
          if(coding()&&root.write===true&&result.branch&&!result.detached&&result.commit)
            inspected={root:root.id,branch:result.branch,commit:result.commit};
          if(!codeOnly&&project==='owner'&&result.branch&&!result.detached&&result.commit)
            manifestRoot={root:root.id,branch:result.branch,commit:result.commit};
          show(repository(result,!!inspected,codeOnly,!!manifestRoot));
          if(inspected&&handoff){
            $('repoGoal').value=handoff.goal;
            $('repoGoal').readOnly=true;
            $('repoJournal').checked=true;
            $('repoJournal').disabled=true;
          }
        }else if(op==='preview'||op==='disconnect'){
          const result=await api('connections',{op,id:row.id,revision:row.revision});
          if(!active())return;
          if(op==='disconnect')await list('Snapshot disconnected and cleared.');
          else if(result.id===row.id&&result.revision===row.revision)show(preview(result,index));
          else throw Error('The snapshot changed. Refresh Connections.');
        }else await list();
      }catch(error){
        if(active()){
          show(`<div class="row wrap">${back(codeOnly)}${gitButtons?inspectGit(root,index,'Retry Git inspection'):''}</div>`);
          retryGit=Boolean(gitButtons);
          notify(error.message||'Could not check the connection. Try again.');
        }
      }finally{
        pending=false;
        if(gitButtons){
          for(const button of gitButtons)button.disabled=false;
          panel.setAttribute('aria-busy','false');
          gitStatus.textContent='';
          if(retryGit&&active())panel.querySelector?.('button[data-connection="git"]')?.focus();
        }
      }
    }
    panel.addEventListener('click',event=>{
      const button=event.target.closest('button[data-connection]');
      if(button&&!button.disabled&&panel.contains(button))return run(button.dataset.connection,button.dataset.index);
    });
    panel.addEventListener('input',event=>{
      if(!active())return;
      if(event.target===$('connectionManifestPaths')){
        $('connectionManifestResult').textContent='';
        return;
      }
      if(!inspected)return;
      const save=$('repoSave');
      if(event.target!==save)save.checked=false;
      save.disabled=Boolean(handoff)||$('repoJournal')?.checked===true||!$('repoTest').value.trim();
      $('repoRun').textContent=save.checked?'Test & save':'Check & review';
    });
    panel.addEventListener('change',event=>{
      if(event.target!==$('connectionFile'))return;
      const file=event.target.files?.[0];
      event.target.value='';
      return run('upload',null,file);
    });
    await run('back');
  }
  return {open,coding};
}
