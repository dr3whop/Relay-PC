"use strict";

// Conversation controls can edit metadata or return an unsent Chat draft.
// Only the composer can submit the draft and its read-only history pointer.
function setupConversations({startDraft}){
  let panel=null, generation=0, branching=false;
  const context=()=>({session:ticket,scope:data?.draftScope,topic:current,screen:view});
  const same=c=>!!(data&&ticket&&c.session===ticket&&c.scope===data.draftScope&&c.topic===current&&c.screen===view);
  const relevant=p=>panel===p&&same(p)&&liveDialog===p.dialog&&p.root.isConnected&&$('dialog').open;
  const usable=()=>!busy&&!isUploading&&!voice.active;
  const label=row=>row.title||'Untitled chat';
  function show(title,dialog,body){
    ++generation;
    popup(title,`<div class="stack" id="conversationPanel">${body}</div>`,dialog);
    panel={...context(),root:$('conversationPanel'),dialog};
    return panel;
  }
  $('dialog').addEventListener('close',()=>{
    if(!$('dialog').open){panel=null;generation++}
  });

  function result(row){
    const tags=[row.active&&'In progress',row.pinned&&'Pinned',row.archived&&'Archived'].filter(Boolean);
    return `<div class="conversation-result">
      <button type="button" data-do="conversationOpen" data-id="${esc(row.topic)}">
        <strong class="cut">${esc(label(row))}</strong>
        ${row.snippet?`<span>${esc(row.snippet)}</span>`:''}
        <small>${esc([...tags,when(row.ts)].join(' · '))}</small>
      </button>
      ${mini('conversationManage','Ellipsis','Manage '+label(row),row.topic)}
    </div>`;
  }
  async function open(query='',archive=false){
    if(!data||!ticket)return;
    const p=show('Search chats','conversationSearch',`
      <label>Find a title or message<input id="conversationQuery" type="search" maxlength="100"
        autocomplete="off" value="${esc(query)}" placeholder="Search this workspace"></label>
      <label class="row conversation-filter"><input type="checkbox" id="conversationArchived" ${archive?'checked':''}>Archived chats only</label>
      <small id="conversationCount" role="status"></small>
      <div id="conversationMatches" class="list" role="group" aria-label="Matching chats"></div>`);
    const input=$('conversationQuery'), archived=$('conversationArchived');
    const list=$('conversationMatches'), count=$('conversationCount');
    let timer, sequence=0;
    async function search(delay=0){
      clearTimeout(timer);
      const request=++sequence, valid=()=>request===sequence&&relevant(p);
      p.query=input.value.trim();p.archive=archived.checked;
      p.choices=new Map();
      list.innerHTML='';
      count.textContent='Searching…';
      async function load(){
        if(!valid())return;
        try{
          const {topics}=await api('conversations',{op:'search',search:p.query,...(p.archive?{archived:true}:{})});
          if(!valid())return;
          p.choices=new Map(topics.map(row=>[row.topic,row]));
          list.innerHTML=topics.map(result).join('');
          list.scrollTop=0;
          const scope=p.archive?'Archived':p.query?'Including archived chats':'Recent chats';
          count.textContent=topics.length?scope+' · '+topics.length+(topics.length===100?' shown':''):
            p.query?'No matching chats.':p.archive?'No archived chats.':'No recent chats.';
        }catch(error){
          if(valid())count.textContent=error.message;
        }
      }
      if(delay)timer=setTimeout(load,delay);
      else await load();
    }
    input.addEventListener('input',()=>search(180));
    archived.addEventListener('change',()=>search());
    input.addEventListener('keydown',event=>{
      if(event.isComposing||!['ArrowDown','Enter'].includes(event.key))return;
      const first=list.querySelector('button[data-do="conversationOpen"]');
      if(first){event.preventDefault();event.key==='Enter'?first.click():first.focus()}
    });
    input.focus();
    await search();
  }
  async function visit(topic){
    const p=panel;
    if(!p||p.dialog!=='conversationSearch'||!relevant(p)||!p.choices.has(topic))return;
    if(!usable())return notify('Finish the current upload, send or recording first.');
    const match=p.choices.get(topic), session=ticket;
    closePop();
    if(current!==topic||view!=='chat')await navigate('chat',topic);
    if(!p.query||!match.id||!data||ticket!==session||p.scope!==data.draftScope||current!==topic||liveDialog)return;
    const index=topicData.findIndex(j=>j.id===match.id);
    const message=$('page').querySelectorAll('.message')[index];
    if(message){
      message.tabIndex=-1;
      message.focus({preventScroll:true});
      message.scrollIntoView({block:'center'});
    }
  }
  function details(row,back,status='',focus='conversationName'){
    const p=show('Manage chat','conversationManage',`
      <label>Chat name<input id="conversationName" maxlength="85" autocomplete="off" value="${esc(label(row))}"></label>
      <div class="row wrap">
        ${btn('conversationRename','Rename','Pencil','primary')}
        ${btn('conversationPin',row.pinned?'Unpin':'Pin')}
        ${row.active&&!row.archived?'':btn('conversationArchive',row.archived?'Restore':'Archive')}
      </div>
      <p class="sub">${row.archived?'Restoring returns this chat to your history without rerunning any tasks.':
          row.active?'Finish or stop active work before archiving.':'Archived chats stay searchable. You can restore them here.'}</p>
      <div class="row wrap">
        ${back?btn('conversationBack','Back to search','ArrowLeft','mini'):''}
        ${row.canUndo?btn('conversationUndo','Undo last change','History','mini'):''}
      </div><small role="status">${esc(status)}</small>`);
    p.row=row;p.back=back;
    const input=$('conversationName');
    input.addEventListener('keydown',event=>{
      if(!event.isComposing&&event.key==='Enter'){
        event.preventDefault();p.root.querySelector('[data-do="conversationRename"]').click();
      }
    });
    (p.root.querySelector('[data-do="'+focus+'"]')||input).focus();
  }
  async function manage(topic=current){
    if(!data||!ticket||!topic)return;
    let back=null;
    if(liveDialog==='conversationSearch'){
      if(!panel||!relevant(panel)||!panel.choices.has(topic))return;
      back={query:panel.query,archive:panel.archive};
    }
    const p=show('Manage chat','conversationManage','<p class="sub" role="status">Loading chat details…</p>');
    try{
      const row=await api('conversations',{op:'info',topic});
      if(relevant(p)&&row.topic===topic)details(row,back);
    }catch(error){if(relevant(p))notify(error.message)}
  }
  async function change(action){
    const p=panel;
    if(!p?.row||!relevant(p)||p.pending)return;
    if(action==='conversationBack'){
      if(p.back)await open(p.back.query,p.back.archive);
      return;
    }
    const row=p.row, input=$('conversationName');
    const body={topic:row.topic,revision:row.revision};
    if(action==='conversationRename'){
      body.op='rename';body.title=input.value.trim();
      if(!body.title){input.focus();return notify('Enter a chat name.')}
    }else if(action==='conversationPin'){
      body.op='pin';body.enabled=!row.pinned;
    }else if(action==='conversationArchive'){
      if(row.active&&!row.archived)return;
      body.op='archive';body.enabled=!row.archived;
    }else if(action==='conversationUndo'&&row.canUndo)body.op='undo';
    else return;
    p.pending=true;
    input.readOnly=true;
    const pendingName=input.value!==label(row)&&body.op!=='rename'?input.value:null;
    try{
      const updated=await api('conversations',body);
      if(!same(p)||updated.topic!==row.topic)return;
      await refresh(true);
      if(!relevant(p))return;
      const status={rename:'Name saved.',pin:updated.pinned?'Chat pinned.':'Chat unpinned.',
                    archive:updated.archived?'Chat archived.':'Chat restored.',undo:'Change undone.'};
      details(updated,p.back,status[body.op],action);
      if(pendingName!==null)$('conversationName').value=pendingName;
    }catch(error){if(relevant(p))notify(error.message)}
    finally{p.pending=false;input.readOnly=false}
  }
  function actions(job){
    if(!job?.id||!['done','failed','cancelled'].includes(job.state))return '';
    return btn('conversationEdit','Edit in new chat','Pencil','mini small',job.id)+
      (job.state==='done'?btn('conversationBranch','Branch','MessagesSquare','mini small',job.id):'');
  }
  async function draft(action,id){
    if(!data||!ticket||!current||view!=='chat'||liveDialog||branching)return;
    const job=topicData.find(j=>j.id===id), op=action==='conversationEdit'?'edit':'branch';
    if(!actions(job)||(op==='branch'&&job.state!=='done'))return;
    if(!usable())return notify('Finish the current upload, send or recording first.');
    const c=context(), sequence=++generation, prompt=$('prompt').value;
    branching=true;
    try{
      const next=await api('conversations',{op,topic:c.topic,id});
      if(!same(c)||sequence!==generation||liveDialog||!usable()||$('prompt').value!==prompt)return;
      if(next.source?.topic!==c.topic||next.mode!=='chat'||next.branch?.id!==id||
         next.branch.include!==(op==='branch')||typeof next.prompt!=='string')return notify('Reopen this chat and try again.');
      await startDraft({mode:'chat',prompt:next.prompt,source:{topic:c.topic,title:next.source.title},
                        branch:{id,include:op==='branch'}});
    }catch(error){if(same(c)&&sequence===generation)notify(error.message)}
    finally{branching=false}
  }
  async function execute(action,id){
    if(action==='conversationSearch')await open();
    else if(action==='conversationManage')await manage(id||current);
    else if(action==='conversationOpen')await visit(id);
    else if(['conversationBack','conversationPin','conversationArchive','conversationRename','conversationUndo'].includes(action))await change(action);
    else if(action==='conversationEdit'||action==='conversationBranch')await draft(action,id);
    else return false;
    return true;
  }
  return {open,manage,actions,execute};
}
