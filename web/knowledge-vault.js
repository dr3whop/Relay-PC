"use strict";

// Read-only responses are kept in the mounted panel. Project or account changes
// invalidate in-flight rendering and the selected citation.
function mountKnowledgeVault(root, paired = false) {
  if (!root) return;
  const session = ticket, workspace = data?.workspace;
  const active = () => root.isConnected && ticket === session &&
    (paired ? data?.pc === false :
      data?.pc && data.workspace?.project === workspace?.project &&
      data.workspace?.version === workspace?.version);
  const call = (op, body = {}) => api('knowledge-vault', {op, ...body});
  const heading = paired ? 'Shared project knowledge' : 'What Relay knows';
  const states = {proposed:'Proposed',confirmed:'Confirmed',conflicting:'Conflict',
    stale:'Source changed',retracted:'Retracted'};
  root.innerHTML = '<details class="card stack"><summary>'+heading+'</summary>'+
    '<p role="status" data-vault-status class="small"></p><div data-vault-body class="stack"></div></details>';
  const details = root.querySelector('details');
  const status = root.querySelector('[data-vault-status]');
  const body = root.querySelector('[data-vault-body]');
  let snapshot, preview, editing, busy=false;
  let questionId=null,expansion=0;
  const buttons = (label, action, index='') =>
    '<button type="button" class="secondary" data-vault="'+action+'" data-item="'+esc(index)+'">'+esc(label)+'</button>';
  const citation = (hit) => {
    if(!active()||(paired&&!details.open))return;
    popup('Verified source passage',
      '<h3><bdi>'+esc(hit.name)+'</bdi></h3><p>'+esc(hit.locator.label)+'</p>'+
      '<blockquote dir="auto">'+esc(hit.quote)+'</blockquote>'+
      (hit.locator.ocr ? '<p class="library-warning">OCR estimate. Check numbers on the original page.</p>' : ''),
      'libraryCitation');
  };
  const factCard = (item, index, projectIndex) =>
    '<article class="card stack"><div><strong><bdi>'+esc(item.subject)+'</bdi></strong> · '+
    esc(states[item.status] || item.status)+' · '+esc(item.kind)+'</div>'+
    (item.value ? '<p dir="auto">'+esc(item.value)+'</p>' : '<p>The original has changed or was forgotten.</p>')+
    '<p class="small">'+(item.locator ? esc(item.locator.name+' · '+item.locator.locator.label) : 'User entry')+
    '</p><div class="library-actions">'+
    (item.status!=='stale'&&item.source?buttons('Open source passage','passage',projectIndex+':'+index):'')+
    (!paired?buttons('Edit entry','edit',index)+buttons('Remove entry','remove',index):'')+'</div></article>';

  function render() {
    if (paired) {
      body.innerHTML = buttons('Refresh shared knowledge','refresh')+
        (snapshot.projects.map((project,p) => '<h3><bdi>'+esc(project.name)+'</bdi></h3>'+
          (project.facts.map((item,i)=>factCard(item,i,p)).join('')||'<p>No confirmed entries are shared here.</p>')).join('')
        ||'<p>No project knowledge is shared with this phone.</p>');
      return;
    }
    body.innerHTML =
      '<p>Review sources, decisions, and facts for this project. Entries are '+(snapshot.recall?'available for Vault questions.':'paused for recall in Memory.')+'</p>'+
      '<div>'+btn('memory','Manage recall in Memory','NotebookText','secondary')+'</div>'+
      '<form class="library-bar" data-vault-form="ask"><label>Ask about these sources'+
      '<input name="question" maxlength="650" required></label><button type="submit" class="primary">Ask Vault</button></form>'+
      '<div data-vault-answer class="stack"></div>'+
      '<div class="library-source-head"><h3>Sources</h3>'+buttons('Refresh Vault','refresh')+'</div>'+
      (snapshot.sources.map((source,i) => '<div class="listrow"><div><bdi>'+esc(source.name)+'</bdi>'+
       '<p class="small">'+(source.current?'Indexed '+esc(new Date(source.indexedAt*1000).toLocaleDateString()):'Source changed or unavailable')+
       '</p></div>'+(source.current&&source.count?buttons('Open first passage','source',i):'')+'</div>').join('')||
       '<p>Add a source in the Library to verify passages.</p>')+
      '<details><summary>Add from a PC folder</summary><p>Review supported top-level files up to 4 MiB. Hidden, linked and private items are excluded.</p>'+
      '<form class="library-bar" data-vault-form="folder"><label>Project folder path<input name="path" autocomplete="off" required></label>'+
      '<button type="submit" class="secondary">Preview folder</button></form><div data-vault-preview></div>'+
      snapshot.folders.map((row,i)=>'<div class="listrow"><bdi>'+esc(row.name)+'</bdi>'+buttons('Unlink file','unlink',i)+'</div>').join('')+'</details>'+
      '<div class="library-source-head"><h3>Remembered facts and decisions</h3><div class="library-actions">'+
      buttons('Add entry','edit')+buttons('Export entries','export')+'</div></div><div data-vault-editor></div>'+
      (snapshot.facts.map((item,i)=>factCard(item,i,'pc')).join('')||'<p>No entries for this project yet.</p>')+
      '<h3>Share confirmed entries</h3><p>Paired phones can read confirmed entries and their cited passages. Manage sharing on the PC.</p>'+
      (snapshot.devices.map((device,i) => '<div class="listrow"><span>Paired browser · '+esc(new Date(device.created*1000).toLocaleString())+
       '</span>'+buttons(snapshot.shares.includes(device.id)?'Stop sharing':'Share knowledge','share',i)+'</div>').join('')||
       '<p>No active paired browsers.</p>');
  }
  async function refresh() {
    const result=await call(paired?'shared':'list');
    if (!active()||(paired&&!details.open)) return;
    snapshot=result;
    render();
    status.textContent='';
  }
  function editor(item) {
    editing=item;
    const current=snapshot.sources.filter(source=>source.current&&source.count);
    const section=body.querySelector('[data-vault-editor]');
    section.innerHTML='<form class="card stack" data-vault-form="save">'+
      '<label>Subject<input name="subject" maxlength="100" required value="'+esc(item?.subject)+'"></label>'+
      '<label>Entry<textarea name="value" required maxlength="500" rows="3">'+esc(item?.value)+'</textarea></label>'+
      '<label>Kind<select name="kind"><option value="fact">Fact</option><option value="decision">Decision</option>'+
      '<option value="inference">Inference</option></select></label>'+
      '<label>Review status<select name="status"><option value="proposed">Proposed</option><option value="confirmed">Confirmed</option>'+
      '<option value="retracted">Retracted</option></select></label>'+
      '<label>Source<select name="source"><option value="">User entry</option>'+
      current.map(row=>'<option value="'+esc(row.id)+'">'+esc(row.name)+'</option>').join('')+'</select></label>'+
      '<label>Source passage number<input name="passage" type="number" min="1" step="1" value="'+esc(item?.passage)+'"></label>'+
      '<div class="library-actions"><button type="submit" class="primary">Save entry</button>'+
      buttons('Cancel edit','cancel-edit')+'</div></form>';
    const form=section.querySelector('form');
    form.elements.kind.value=item?.kind||'fact';
    form.elements.status.value=item?.status==='conflicting'?'confirmed':
      (['confirmed','retracted'].includes(item?.status)?item.status:'proposed');
    form.elements.source.value=current.some(row=>row.id===item?.source)?item.source:'';
    form.elements.subject.focus();
  }
  async function showAnswer(job) {
    questionId=job.id;
    for(let i=0;i<180&&active()&&questionId===job.id;i++){
      const result=await api('progress',{id:job.id});
      if(!active()||questionId!==job.id)return;
      if(result.state==='done'){
        const target=body.querySelector('[data-vault-answer]');
        target.innerHTML='<div class="card"><h3>Answer from project sources</h3>'+rich(result.answer)+'</div>';
        for(const ref of result.vaultCitations||[]){
          const button=document.createElement('button');
          button.type='button';
          button.className='secondary';
          button.textContent=ref.name+' · '+ref.locator.label;
          button.onclick=()=>run(async()=>{
            const hit=await api('library',{op:'reopen',id:ref.id,passage:ref.passage});
            if(hit.sha256!==ref.sha256)throw Error('This passage changed. Review the original.');
            citation(hit);
          });
          target.append(button);
        }
        status.textContent='';
        return;
      }
      if(!['queued','running'].includes(result.state))throw Error('The Vault answer ended. Review the task in Activity.');
      status.textContent=result.stage||'Queued in Relay…';
      await new Promise(resolve=>setTimeout(resolve,1000));
    }
    if(active())status.textContent='The job remains in Relay. Open Activity to check its progress.';
  }
  async function run(action) {
    if (!active()||busy)return;
    busy=true;
    try { await action(); }
    catch(error) { if(active())status.textContent=error.message; }
    finally { busy=false; }
  }
  let sharedRefresh;
  details.addEventListener('toggle',()=>{
    clearTimeout(sharedRefresh);
    if(paired)expansion++;
    if(details.open){
      run(refresh);
      if(paired)scheduleSharedRefresh();
    }else if(paired){
      snapshot=null;
      body.replaceChildren();
      if(liveDialog==='libraryCitation')closePop();
    }
  });
  function scheduleSharedRefresh(){
    sharedRefresh=setTimeout(async()=>{
      if(!active()||!details.open)return;
      await run(async()=>{
        try{
          const latest=await call('shared');
          if(!active()||!details.open)return;
          if(JSON.stringify(latest)!==JSON.stringify(snapshot)){
            if(liveDialog==='libraryCitation')closePop();
            snapshot=latest;
            render();
          }
        }catch(error){
          if(active()){
            snapshot=null;body.replaceChildren();
            if(liveDialog==='libraryCitation')closePop();
          }
          throw error;
        }
      });
      if(active()&&details.open)scheduleSharedRefresh();
    },5000);
  }
  body.addEventListener('click',event=>{
    const button=event.target.closest('button[data-vault]');
    if (!button||!snapshot)return;
    const {vault:action,item}=button.dataset;
    run(async()=>{
      if(action==='refresh')return refresh();
      if(action==='passage'){
        const [p,i]=item.split(':');
        if(paired){
          const project=snapshot.projects[p],fact=project?.facts[i],turn=expansion;
          if(!details.open||!fact)return;
          const hit=await call('shared-passage',{project:project.id,id:fact.id});
          if(turn===expansion)citation(hit);
        }else{
          const fact=snapshot.facts[i];
          if(fact)citation(await api('library',{op:'reopen',id:fact.source,passage:fact.passage}));
        }
        return;
      }
      if(paired)return;
      if(action==='source'){
        const ref=snapshot.sources[item];
        return citation(await api('library',{op:'reopen',id:ref.id,passage:1}));
      }
      if(action==='edit')return editor(snapshot.facts[item]);
      if(action==='cancel-edit'){body.querySelector('[data-vault-editor]').replaceChildren();return;}
      if(action==='remove'){
        const ref=snapshot.facts[item];
        if(!window.confirm('Remove this entry from the current project?'))return;
        await call('remove',{id:ref.id,revision:ref.revision});
      }
      if(action==='unlink'){
        if(!window.confirm('Unlink this file and forget its Library index?'))return;
        await call('folder-remove',{name:snapshot.folders[item].name});
      }
      if(action==='share'){
        const device=snapshot.devices[item].id;
        const enabled=!snapshot.shares.includes(device);
        if(enabled&&!window.confirm('Share this project’s confirmed entries and cited passages with this browser?'))return;
        await call('share',{device,enabled});
      }
      if(action==='export'){
        const result=await call('export');
        if(!active())return;
        const url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));
        const link=document.createElement('a');
        link.href=url;link.download='relay-vault-entries.json';link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
        return;
      }
      return refresh();
    });
  });
  body.addEventListener('submit',event=>{
    const form=event.target;
    if(!form.matches('[data-vault-form]')||paired)return;
    event.preventDefault();
    const values=new FormData(form);
    run(async()=>{
      const kind=form.dataset.vaultForm;
      if(kind==='ask'){
        const job=await call('ask',{question:values.get('question')});
        if(active())void showAnswer(job).catch(error=>{if(active())status.textContent=error.message;});
      }else if(kind==='save'){
        const source=values.get('source');
        await call('save',{id:editing?.id||null,revision:editing?.revision||null,
          subject:values.get('subject'),value:values.get('value'),kind:values.get('kind'),status:values.get('status'),
          source:source||null,passage:source?Number(values.get('passage')):null});
        return refresh();
      }else if(kind==='folder'){
        const result=await call('folder-preview',{root:values.get('path')});
        if(!active())return;
        preview=result;
        const target=body.querySelector('[data-vault-preview]');
        target.innerHTML='<form class="stack" data-vault-form="approve">'+
          result.files.map(file=>'<label><input type="checkbox" name="file" value="'+esc(file.name)+'"> '+esc(file.name)+
            ' · '+Number(file.bytes).toLocaleString()+' bytes</label>').join('')+
          (result.files.length?'<button class="secondary" type="submit">Approve selected files</button>':'<p>No compatible files found.</p>')+
          '</form>';
      }else if(kind==='approve'){
        const result=await call('folder-index',{root:preview.root,preview:preview.preview,files:values.getAll('file')});
        await refresh();
        if(active())status.textContent=result.results.map(item=>item.name+' · '+(item.error||'Indexed')).join(' ');
      }
    });
  });
}
