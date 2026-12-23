"use strict";

// Memory manages the current project. Only a displayed revision can accompany
// an immediate text Chat. Reference IDs and file contents stay out of drafts.
function setupAssistantProfiles(){
  const profiles={
    tutor:['Tutor','Asks one short question to check your understanding, then offers hints before a solution.'],
    analyst:['Analyst','Separates evidence from assumptions, checks units and flags uncertainty.'],
    writer:['Writer','Keeps your voice and meaning, adapts to your audience and flags claims that need sources.'],
    builder:['Builder','Suggests practical steps, dependencies and checks you can perform yourself.']
  };
  const kind=id=>typeof id==='string'&&Object.hasOwn(profiles,id);
  const count=n=>Number.isSafeInteger(n)&&n>=0;
  const key=id=>typeof id==='string'&&/^[0-9a-f]{64}$/.test(id);
  let mounted=null,displayed=null;

  function scope(){
    const w=data?.workspace;
    if(!ticket||!data?.pc||!w||!/^(owner|space-[a-f0-9]{24})$/.test(w.project)
        ||!count(w.version)||!count(w.memoryRevision)||typeof w.memory!=='boolean')return null;
    return JSON.stringify([ticket,data.draftScope,data.offline,w.project,w.version,w.memory,w.memoryRevision]);
  }
  function token(){
    const p=data?.assistantProfile;
    if(!scope()||!data.workspace.memory||!kind(p?.kind)||!count(p.revision)||!p.revision
        ||p.memoryRevision!==data.workspace.memoryRevision||!count(p.count)||p.count>2)return null;
    return {kind:p.kind,revision:p.revision,memoryRevision:p.memoryRevision};
  }
  function eligible(){
    return ['new','chat'].includes(view)&&mode==='chat'&&!branchDraft&&!due&&!option
      &&!files.length&&!chatLinks.ids().length&&!pcFiles.hasGrant&&!pcFiles.request().targets?.length;
  }
  function badge(){
    displayed=null;
    const p=token();
    if(!p||!eligible())return '';
    displayed={scope:scope(),token:JSON.stringify(p)};
    const n=data.assistantProfile.count;
    return btn('memory',profiles[p.kind][0]+(n?' · '+n+' reference'+(n===1?'':'s'):''),'NotebookText','chip');
  }
  function request(body){
    if(!displayed||!eligible()||body.mode!=='chat'||body.draft||body.branch||body.due||body.option
        ||body.files?.length||body.targets?.length||body.links?.length)return {};
    const p=token();
    if(!p||displayed.scope!==scope()||displayed.token!==JSON.stringify(p))
      throw Error('Your Chat profile changed. Review it in Memory before sending.');
    return {assistantProfile:p};
  }
  function cleanup(){
    displayed=null;
    const s=mounted;
    if(!s)return;
    mounted=null;
    s.controller?.abort();
    s.root.onclick=null;
    s.root.replaceChildren();
  }
  function current(s){
    if(s!==mounted)return false;
    if(view==='memory'&&s.root===$('assistantProfilesPanel')&&s.scope===scope())return true;
    cleanup();
    return false;
  }
  function valid(v){
    const w=data.workspace;
    const rows=(a,max)=>Array.isArray(a)&&a.length<=max&&a.every(r=>key(r?.id)&&typeof r.name==='string')
      &&new Set(a.map(r=>r.id)).size===a.length;
    return v?.project===w.project&&v.memory===w.memory&&v.memoryRevision===w.memoryRevision
      &&count(v.revision)&&typeof v.saved==='boolean'&&typeof v.active==='boolean'
      &&(v.saved&&v.memory?kind(v.kind):v.kind===null)&&(!v.active||v.saved&&v.memory)
      &&rows(v.choices,82)&&rows(v.references,2)&&(!v.references.length||v.saved)
      &&(v.memory||!v.choices.length&&!v.references.length)
      &&v.references.every(r=>typeof r.current==='boolean'&&(!r.current
        ||v.choices.some(c=>c.id===r.id&&c.name===r.name)));
  }
  function selection(){
    return [$('apOne').value,$('apTwo').value].filter(Boolean);
  }
  function update(s){
    const id=$('apKind').value,refs=selection();
    $('apHelp').textContent=kind(id)?profiles[id][1]:'Select a profile for this project.';
    const warning=refs.some(k=>!s.value.choices.some(r=>r.id===k))?'Replace or unlink the unavailable reference.':
      new Set(refs).size!==refs.length?'Choose different references.':'';
    $('apWarning').textContent=warning;
    $('apSave').disabled=!kind(id)||!!warning;
  }
  function button(op,label,id=''){
    return '<button type="button" class="secondary mini'+(op==='clear'?' danger':'')+
      '" data-profile="'+op+'" data-id="'+id+'">'+label+'</button>';
  }
  function editor(s){
    const v=s.value;
    if(!v.memory)return '<p>Project memory is off. Relay won’t use a profile or read its references.</p>';
    const links=v.references.map(r=>'<li><span><bdi>'+esc(r.name)+'</bdi> · '+
      (r.current?'Current':'Changed or missing')+'</span>'+button('unlink','Unlink',r.id)+'</li>').join('');
    const choice=(id,index)=>'<label>Reference '+(index+1)+'<select id="'+id+'"><option value="">None</option>'+
      (v.references[index]?.current===false?'<option value="stale" disabled>Changed or missing</option>':'')+
      v.choices.map(r=>'<option value="'+r.id+'">'+esc(r.name)+'</option>').join('')+'</select></label>';
    return (v.saved&&!v.active?'<p class="hint">Memory changed. Review these choices and save to use them again.</p>':'')+
      (links?'<div><strong>Saved links</strong><ul>'+links+'</ul></div>':'')+
      '<label>Chat profile<select id="apKind"><option value="">Choose a profile</option>'+
      Object.entries(profiles).map(([id,entry])=>'<option value="'+id+'">'+entry[0]+'</option>').join('')+
      '</select></label><p id="apHelp" class="small"></p>'+
      '<div class="ap-choices">'+choice('apOne',0)+choice('apTwo',1)+'</div>'+
      '<p class="small">Optional · Choose up to two uploaded UTF-8 TXT or Markdown files of up to 2,000 characters each. '+
      'Each eligible chat sends their text to the local model. Answers can quote it.'+
      (v.limited?' Only the 80 newest uploads and current links are listed.':'')+'</p>'+
      (!v.choices.length?'<p class="small">No matching uploads. Add a short text file in Files.</p>':'')+
      '<p id="apWarning" class="err" role="alert"></p>';
  }
  function render(s){
    const v=s.value;
    const label=!v?'Checking…':!v.memory?'Memory off':!v.saved?'Off':!v.active?'Needs review':
      v.references.some(r=>!r.current)?'Check references':profiles[v.kind][0]+' active';
    $('apState').textContent=label;
    $('apEditor').innerHTML=(v?editor(s):'')+
      '<div class="ap-actions">'+(v?.memory?'<button type="button" id="apSave" class="primary" data-profile="save">Save profile</button>':'')+
      (v?.saved?button('clear','Turn off and unlink'):'')+button('get','Refresh')+'</div>';
    if(!v?.memory)return;
    $('apKind').value=v.kind||'';
    const pick=()=>{
      for(const [i,name] of ['apOne','apTwo'].entries()){
        const r=$('apKind').value===v.kind?v.references[i]:null;
        $(name).value=r?(r.current?r.id:'stale'):'';
      }
      update(s);
    };
    $('apKind').onchange=()=>{if(current(s))pick()};
    $('apOne').onchange=$('apTwo').onchange=()=>{if(current(s))update(s)};
    pick();
  }
  async function run(s,body){
    if(!current(s)||s.controller)return;
    s.controller=new AbortController();
    $('apEditor').disabled=true;
    $('apError').textContent='';
    $('apMessage').textContent=body.op==='get'?'Checking profile…':'Saving changes…';
    try{
      const v=await api('assistant_profiles',body,null,s.controller.signal);
      if(!current(s))return;
      if(!valid(v)||body.op==='clear'&&v.saved||body.op==='unlink'&&v.references.some(r=>r.id===body.id)
          ||body.op==='save'&&(!v.active||v.kind!==body.kind||
            JSON.stringify(v.references.map(r=>r.id))!==JSON.stringify(body.references)))
        throw Error('Relay could not confirm this profile.');
      s.value=v;
      data.assistantProfile=v.active?
        {kind:v.kind,revision:v.revision,memoryRevision:v.memoryRevision,count:v.references.length}:null;
      render(s);
      $('apMessage').textContent=({save:'Profile saved.',clear:'Profile and links removed.',
        unlink:'Reference unlinked. The file remains in Files.'})[body.op]||'';
    }catch(error){
      if(!current(s))return;
      $('apMessage').textContent='';
      $('apError').textContent=String(error?.message||'Could not reach Relay.').slice(0,250)+' Refresh to check the current settings.';
      if(!s.value)$('apState').textContent='Unavailable';
    }finally{
      if(current(s)){
        s.controller=null;
        $('apEditor').disabled=false;
      }
    }
  }
  function mount(){
    cleanup();
    const root=$('assistantProfilesPanel'),active=scope();
    if(!root||!active||view!=='memory')return;
    const s=mounted={scope:active,root};
    root.innerHTML='<section class="card stack ap-card"><div class="ap-actions"><h2>Assistant profile</h2>'+
      '<strong id="apState"></strong></div><p class="small">Applies to immediate text Chat in this project. Attachments, linked chats, PC tools and Temporary Chat skip it. Reply style stays separate.</p>'+
      '<p class="small">Changing or removing a profile stops pending profile chats. Existing messages and files remain.</p>'+
      '<fieldset class="stack" id="apEditor" aria-label="Assistant profile"></fieldset>'+
      '<p id="apMessage" role="status"></p><p id="apError" class="err" role="alert"></p></section>';
    render(s);
    root.onclick=event=>{
      const target=event.target.closest('button[data-profile]');
      if(!target||!root.contains(target)||!current(s)||s.controller)return;
      const {profile:op,id}=target.dataset,v=s.value;
      if(op==='get')return run(s,{op});
      if(!v||!['save','unlink','clear'].includes(op))return;
      const body={op,revision:v.revision,memoryRevision:v.memoryRevision};
      if(op==='save'){
        if(!v.memory||$('apSave').disabled)return;
        body.kind=$('apKind').value;
        body.references=selection();
        if(!kind(body.kind)||!body.references.every(k=>v.choices.some(r=>r.id===k))
            ||new Set(body.references).size!==body.references.length)return;
      }else if(!v.saved)return;
      else if(op==='unlink'){
        if(!v.memory||!v.references.some(r=>r.id===id))return;
        body.id=id;
      }
      return run(s,body);
    };
    return run(s,{op:'get'});
  }
  return {mount,cleanup,badge,request};
}
