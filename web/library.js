"use strict";

// The server indexes the selected project only. File contents and quotations
// stay plain text. Neither a query nor its results are saved by this screen.
function setupLibrary(cache){
  let mounted=null;
  const supported=/\.(?:pdf|docx|pptx|xlsx|html|csv|tsv|txt|md|json|log)$/i;
  const inventory=()=>data.files.filter(f=>supported.test(f.name));
  const signature=()=>JSON.stringify(inventory().map(f=>[f.id,f.name,f.size,f.ts]));
  const number=n=>Number.isSafeInteger(n)&&n>=0?n.toLocaleString():'unknown';
  const count=(n,one)=>number(n)+' '+one+(n===1?'':'s');
  const dated=source=>new Date(source.indexedAt*1000).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
  const eligible=()=>!!ticket&&view==='library'&&data?.pc===true&&!!data.workspace;
  function active(s){
    return mounted===s&&eligible()&&ticket===s.session&&s.root===$('libraryPanel')
      &&data.workspace.project===s.project&&data.workspace.version===s.version;
  }
  function cleanup(){
    if(!mounted)return;
    const s=mounted;
    mounted=null;
    s.cancel?.abort();
    s.refresh?.abort();
    if(liveDialog==='libraryCitation'||liveDialog==='libraryForget')closePop();
    s.root.replaceChildren();
  }
  function sync(){
    if(!eligible())return cleanup();
    if(!mounted||!active(mounted))return mount();
    if(signature()!==mounted.signature)return mount($('knowledgeVaultPanel'));
  }
  function status(message,error=''){
    $('libraryStatus').textContent=message;
    $('libraryError').textContent=error;
  }
  function clearHits(s){
    s.hits=[];
    $('libraryMatches').innerHTML='';
  }
  function canSearch(s){
    return s.sources.some(row=>row.current&&row.count>0);
  }
  function updateControls(s){
    const name=$('libraryChoice').value;
    $('libraryAdd').disabled=!s.names.includes(name);
    $('libraryAdd').textContent=s.sources.some(row=>row.name===name)?'Reindex file':'Add file';
    $('libraryFind').disabled=!canSearch(s);
    $('libraryQuery').disabled=!canSearch(s);
  }
  function coverage(row){
    const c=row.coverage;
    if(!row.current||!c)return '<p class="library-warning">File changed or unavailable. Check the original before reindexing.</p>';
    const label=c.truncated?'Truncated':!row.count?'No searchable text':c.complete?'Indexed':'Partial coverage';
    const summary=number(c.withText)+' of '+number(c.total??c.visited)+(c.total==null?' inspected ':' ')+esc(c.unit)+' with text';
    const reasons=(c.reasons||[]).map(reason=>'<p class="library-warning">'+esc(reason)+'</p>').join('');
    const lines=[
      c.scope,
      c.ocrPages?.length?'OCR estimates on pages '+c.ocrPages.join(', '):'',
      number(c.visited)+' '+c.unit+' inspected'+(c.total==null?' · Total unknown':' of '+number(c.total)),
      c.noText?.length?(c.ocrPages?.length?'No text layer on ':'No text found on ')+c.noText.join(', '):'',
      c.skipped?.length?'Skipped '+c.skipped.join(', '):'',
      c.formulas?number(c.formulas)+' formulas excluded · '+number(c.uncached)+' without cached results':'',
      c.escaped?number(c.escaped)+' fields escaped as text':'',
      c.limits?'Per file · Up to '+number(c.limits.passages)+' passages and '+number(c.limits.chars)+' characters':''
    ].filter(Boolean);
    return '<div class="library-metrics"><strong class="'+(c.complete?'':'library-warning')+'">'+label+'</strong>'+
      '<span>'+summary+'</span><span>'+count(row.count,'passage')+'</span></div>'+
      reasons+'<details><summary>Coverage details</summary>'+lines.map(line=>'<p>'+esc(line)+'</p>').join('')+'</details>';
  }
  function ocrControl(row,i){
    const c=row.coverage;
    if(!row.current||!c||!row.name.toLowerCase().endsWith('.pdf')||!c.noText?.length)return '';
    if(c.total>160)return '<p>Windows OCR supports PDFs of up to 160 pages.</p>';
    const pages=c.noText.map(label=>Number(label.replace(/^Page /,''))).filter(n=>
      Number.isSafeInteger(n)&&n>0&&n<=160&&!c.ocrPages?.includes(n));
    if(!pages.length)return '<p>All pages without text have OCR estimates.</p>';
    return '<div class="library-actions"><label>Page without text <select id="ocrChoice'+i+'">'+
      pages.map(n=>'<option value="'+n+'">Page '+n+'</option>').join('')+'</select></label>'+
      '<button type="button" class="mini secondary" data-library="ocr" data-item="'+i+
      '" aria-label="Read page with OCR in '+esc(row.name)+'">Read page with OCR</button></div>';
  }
  function renderSources(s){
    $('librarySources').innerHTML=s.sources.length?s.sources.map((row,i)=>
      '<article class="card library-source"><div class="library-source-head"><div><h3><bdi>'+esc(row.name)+'</bdi></h3>'+
      '<p class="small">Indexed '+esc(dated(row))+'</p></div><div class="library-actions">'+
      (s.names.includes(row.name)?'<button type="button" class="secondary mini" data-library="reindex" data-item="'+i+
        '" aria-label="Reindex '+esc(row.name)+'">Reindex</button>':'')+
      '<button type="button" class="secondary mini" data-library="forget" data-item="'+i+
      '" aria-label="Forget '+esc(row.name)+'">Forget</button></div></div>'+coverage(row)+ocrControl(row,i)+'</article>'
    ).join(''):'<p class="hint">No indexed sources yet. Choose one file above to make its text searchable here.</p>';
    $('libraryCount').textContent=count(s.sources.length,'source');
    updateControls(s);
  }
  function renderHits(s,q,truncated,changes){
    const summary=(Array.isArray(changes)?changes:[]).map(row=>{
      const refs=[row.first,row.second];
      if(!refs.every(i=>Number.isSafeInteger(i)&&s.hits[i])||typeof row.text!=='string')return '';
      return '<div class="card"><strong>Comparison</strong><p>'+esc(row.text)+'</p><div class="library-actions">'+
        refs.map(i=>'<button type="button" class="mini secondary" data-library="reopen" data-item="'+i+
          '" aria-haspopup="dialog">'+esc(s.hits[i].name)+' · '+esc(s.hits[i].locator.label)+'</button>').join('')+
        '</div></div>';
    }).join('');
    const list=s.hits.map((row,i)=>{
      const excerpt=Array.from(row.quote);
      return '<button type="button" class="card library-hit" data-library="reopen" data-item="'+i+
        '" aria-haspopup="dialog"><span class="library-cite">'+I('BookOpen')+'<bdi>'+esc(row.name)+'</bdi>'+
        '<strong>'+esc(row.locator.label)+'</strong>'+I('ChevronRight')+'</span>'+
        '<span dir="auto">'+esc(excerpt.slice(0,260).join(''))+(excerpt.length>260?'…':'')+'</span></button>';
    }).join('');
    $('libraryMatches').innerHTML='<h2>Results for <bdi>'+esc(q)+'</bdi></h2>'+summary+
      (list||'<p>No matching passages in current sources. Try fewer words or refresh to check for changed files.</p>')+
      (truncated?'<p class="small">More matches are available. Narrow your search to see a different selection.</p>':'');
  }
  function verified(s,hit){
    return hit&&typeof hit.quote==='string'&&hit.quote.trim()&&typeof hit.locator?.label==='string'
      &&hit.locator.label&&Number.isSafeInteger(hit.passage)&&hit.passage>0
      &&s.sources.some(row=>row.current&&row.id===hit.id&&row.name===hit.name&&row.sha256===hit.sha256
                            &&row.count>=hit.passage);
  }
  function showCitation(s,hit){
    const source=s.sources.find(row=>row.id===hit.id);
    popup('Source passage','<div class="library-passage"><h3><bdi>'+esc(hit.name)+'</bdi></h3>'+
      '<p class="library-cite">'+esc(hit.locator.label)+'</p><blockquote dir="auto">'+esc(hit.quote)+'</blockquote>'+
      (hit.locator.ocr?'<p class="library-warning">Windows OCR estimate. Check spelling and numbers on the original page. The source file still matches.</p>':
      '<p class="small">Checked against the file indexed '+esc(dated(source))+'.</p>')+'</div>','libraryCitation');
  }
  function confirmForget(s,row){
    popup('Forget this source?','<p>Remove <bdi>'+esc(row.name)+'</bdi> and its indexed text from this project’s library. '+
      'The original stays in Files.</p><div class="library-actions">'+btn('close','Cancel')+
      '<button type="button" class="secondary danger" id="libraryConfirm">Forget source</button></div>','libraryForget');
    const confirm=$('libraryConfirm');
    confirm.onclick=()=>{
      if(!active(s)||s.busy||liveDialog!=='libraryForget'||$('libraryConfirm')!==confirm||!s.sources.includes(row))return;
      closePop();
      return request(s,{op:'forget',id:row.id});
    };
  }
  function cacheSources(s){
    cache?.set('library',{signature:s.signature,sources:s.sources});
  }
  async function revalidate(s){
    const controller=s.refresh=new AbortController();
    const deadline=setTimeout(()=>controller.abort(),12000);
    try{
      const result=await api('library',{op:'list'},null,controller.signal);
      if(!active(s)||s.busy||s.refresh!==controller)return;
      if(controller.signal.aborted)throw Error('The Library read timed out.');
      if(JSON.stringify(result.sources)===JSON.stringify(s.sources))return;
      // Hits and coverage must refer to the same source revision.
      clearHits(s);
      s.sources=result.sources;
      cacheSources(s);
      renderSources(s);
      status(s.sources.some(row=>!row.current)?'Some sources changed. Review the list below.':'');
    }catch{
      if(active(s)&&(!controller.signal.aborted||s.refresh===controller&&!s.busy))
        status('Showing saved sources. Refresh to check for changes.');
    }finally{
      clearTimeout(deadline);
      if(s.refresh===controller)s.refresh=null;
    }
  }
  async function request(s,body,prior=null){
    if(!active(s)||s.busy)return;
    const op=body.op;
    s.refresh?.abort();
    if(['index','ocr','forget','reopen'].includes(op))cache?.delete('library');
    const focus=s.root.contains(document.activeElement)?document.activeElement:null;
    let citation=null;
    s.busy=true;
    const controller=s.cancel=new AbortController();
    const reading=['list','search','reopen'].includes(op);
    const deadline=reading?setTimeout(()=>controller.abort(),12000):null;
    const stop=$('libraryStop');
    stop.hidden=op!=='ocr';
    stop.onclick=()=>{ if(active(s)&&op==='ocr')s.cancel?.abort() };
    if(op!=='reopen')clearHits(s);
    $('libraryControls').disabled=true;
    $('libraryControls').setAttribute('aria-busy','true');
    status({list:'Checking sources…',search:'Searching indexed text…',reopen:'Verifying the original…',
      ocr:'Reading one page with Windows OCR…',index:'Indexing this file…',forget:'Forgetting this source…'}[op]);
    try{
      const result=await api('library',body,null,controller.signal);
      if(!active(s))return;
      if(reading&&controller.signal.aborted)throw Error('The Library read timed out. Try again.');
      if(op==='list'){
        s.sources=result.sources;
        renderSources(s);
        cacheSources(s);
        status(s.sources.some(row=>!row.current)?'Some sources changed. Review the list below.':'');
      }else if(op==='index'||op==='ocr'){
        if(!result?.current||(op==='ocr'?result.id!==body.id:result.name!==body.name))
          throw Error('Check the selected source and refresh the library.');
        s.sources=[result,...s.sources.filter(row=>row.name!==result.name&&row.id!==result.id)];
        renderSources(s);
        cacheSources(s);
        status(op==='ocr'?'Page '+body.page+' indexed as an OCR estimate. Check numbers against the original.':
          result.name+' · '+count(result.count,'passage')+' indexed.'+
          (result.coverage?.complete?'':' Review the coverage below.'));
      }else if(op==='forget'){
        if(!result?.removed)throw Error('Refresh to check whether the source was removed.');
        s.sources=s.sources.filter(row=>row.id!==body.id);
        renderSources(s);
        cacheSources(s);
        status('Source forgotten. The original remains in Files.');
      }else if(op==='search'){
        if(!Array.isArray(result.hits)||!result.hits.every(hit=>verified(s,hit)))
          throw Error('The source list changed. Refresh the library before searching again.');
        s.hits=result.hits;
        renderHits(s,body.q,result.truncated,result.changes);
        status(count(s.hits.length,'matching passage')+' shown.');
      }else if(op==='reopen'){
        if(!verified(s,result)||result.id!==prior.id||result.passage!==prior.passage||
            result.locator.label!==prior.locator.label||result.quote!==prior.quote)
          throw Error('This passage changed. Check the original and reindex it.');
        status('');
        citation=result;
      }
    }catch(error){
      if(!active(s))return;
      clearHits(s);
      if(op==='list'){
        cache?.delete('library');
        s.sources=[];
        updateControls(s);
        $('libraryCount').textContent='';
        $('librarySources').textContent='Sources unavailable. Refresh to check again.';
      }
      if((op==='reopen'&&!controller.signal.aborted)||op==='index'){
        s.sources=s.sources.map(row=>(op==='reopen'?row.id===body.id:row.name===body.name)?
          {...row,current:false,coverage:null}:row);
        renderSources(s);
      }
      if(op==='ocr'&&controller.signal.aborted)status('Stopped waiting for OCR. Refresh to check whether the page finished.');
      else if(reading&&controller.signal.aborted)status('','The Library read timed out. Try again.');
      else status('',error.message||'Could not check these sources. Refresh the library.');
    }finally{
      clearTimeout(deadline);
      stop.hidden=true;
      stop.onclick=null;
      s.busy=false;
      s.cancel=null;
      if(active(s)){
        $('libraryControls').disabled=false;
        $('libraryControls').setAttribute('aria-busy','false');
        if(focus&&!liveDialog&&document.activeElement===document.body)
          (s.root.contains(focus)&&!focus.disabled?focus:$('libraryChoice')).focus({preventScroll:true});
        if(citation&&!liveDialog)showCitation(s,citation);
      }
    }
  }
  async function mount(retainedVault=null){
    // A file-list refresh in the same session and project must not discard a Vault answer.
    retainedVault?.remove();
    cleanup();
    if(!eligible())return;
    const w=data.workspace,projectName=w.spaces.find(row=>row.id===w.project)?.name;
    if(!projectName)return;
    const names=inventory().map(file=>file.name);
    screen('Library','Search local sources in <bdi>'+esc(projectName)+'</bdi>. Open a result to verify its passage.',
      btn('files','Go to Files','FolderClosed'),
      '<div id="libraryPanel"><p id="libraryStatus" role="status" aria-live="polite"></p>'+
      '<p class="err" id="libraryError" role="alert"></p>'+
      '<button type="button" id="libraryStop" class="secondary" hidden>Stop OCR</button>'+
      '<fieldset class="stack" id="libraryControls" aria-label="Project library">'+
      '<form id="librarySearch" class="library-bar" role="search">'+
      '<label>Search the library<input id="libraryQuery" type="search" maxlength="160" required autocomplete="off" '+
      'placeholder="Up to ten words or a filename" aria-describedby="libraryHelp"></label>'+
      '<button id="libraryFind" class="primary" type="submit">'+I('Search')+'Search</button></form>'+
      '<p class="small" id="libraryHelp">Search matches all words within one passage or its filename. Read scanned PDF pages individually with local Windows OCR (English US). Estimates can contain mistakes.</p>'+
      '<div id="libraryMatches" class="stack"></div>'+
      '<div class="library-source-head"><h2>Sources <span class="small" id="libraryCount"></span></h2>'+
      '<button class="secondary mini" type="button" data-library="refresh">'+I('RefreshCw')+'Refresh</button></div>'+
      '<form id="libraryIndex" class="library-bar"><label>Choose a Relay file<select id="libraryChoice" required'+
      (names.length?'':' disabled')+'><option value="">'+(names.length?'Select a file':'No compatible files')+'</option>'+
      names.map(name=>'<option value="'+esc(name)+'">'+esc(name)+'</option>').join('')+
      '</select></label><button id="libraryAdd" type="submit" class="secondary" disabled>Add file</button></form>'+
      '<p class="small">Add a PDF, Word, PowerPoint, Excel, CSV or text file. Only files you add are indexed.</p>'+
      '<div class="stack" id="librarySources"></div></fieldset>'+
      '<section id="knowledgeVaultPanel" aria-label="Knowledge Vault"></section></div>');
    const vault=$('knowledgeVaultPanel');
    if(retainedVault&&vault)vault.replaceWith(retainedVault);
    else if(typeof mountKnowledgeVault==='function')mountKnowledgeVault(vault);
    const s=mounted={session:ticket,project:w.project,version:w.version,root:$('libraryPanel'),
      names,signature:signature(),busy:false,sources:[],hits:[]};
    const choice=$('libraryChoice'),query=$('libraryQuery');
    updateControls(s);
    choice.onchange=()=>{if(active(s))updateControls(s)};
    query.oninput=()=>{
      if(active(s)&&!s.busy){clearHits(s);status('')}
    };
    $('libraryIndex').onsubmit=event=>{
      event.preventDefault();
      if(active(s)&&s.names.includes(choice.value))return request(s,{op:'index',name:choice.value});
    };
    $('librarySearch').onsubmit=event=>{
      event.preventDefault();
      if(!active(s)||s.busy||!canSearch(s))return;
      const q=query.value.trim();
      if(!q||q.length>160){clearHits(s);status('','Enter up to 160 characters.');return}
      return request(s,{op:'search',q});
    };
    s.root.onclick=event=>{
      const button=event.target.closest('button[data-library]');
      if(!button||!active(s)||s.busy)return;
      const {library:action,item}=button.dataset;
      if(action==='refresh')return request(s,{op:'list'});
      if(!/^\d+$/.test(item))return;
      const row=s.sources[item],hit=s.hits[item];
      if(action==='ocr'&&row&&row.current){
        const page=Number($('ocrChoice'+item)?.value);
        if(Number.isSafeInteger(page)&&row.coverage?.noText?.includes('Page '+page))
          return request(s,{op:'ocr',id:row.id,page});
      }
      if(action==='reopen'&&hit)return request(s,{op:'reopen',id:hit.id,passage:hit.passage},hit);
      if(action==='reindex'&&row&&s.names.includes(row.name))return request(s,{op:'index',name:row.name});
      if(action==='forget'&&row)confirmForget(s,row);
    };
    const prior=cache?.get('library');
    if(prior?.signature===s.signature){
      s.sources=prior.sources;
      renderSources(s);
      status(s.sources.some(row=>!row.current)?'Some sources changed. Review the list below.':'');
      await revalidate(s);
    }else await request(s,{op:'list'});
  }
  return {mount,cleanup,sync};
}
