"use strict";

// Selection belongs to this draft. Only a submitted message updates the saved links.
function setupLinks(onEdit=()=>{}){
  const limit=3, selected=new Map(), opener=$('linkChats');
  function reset(){
    selected.clear();
    opener.classList.remove('activebtn');
  }
  function restore(links){
    const previous=selected.size;
    reset();
    for(const {topic,title} of links||[]){
      if(topic&&topic!==current&&selected.size<limit)selected.set(topic,title);
    }
    if(previous||selected.size)changed();
  }
  function chip(topic,title,remove){
    const name=esc(title||'Untitled chat');
    const action=remove?`data-unlink="${esc(topic)}"`:`data-do="chat" data-id="${esc(topic)}"`;
    const label=(remove?'Unlink chat ':'Open linked chat ')+name;
    return `<button type="button" class="chip" ${action} title="${label}" aria-label="${label}">${I('Link')}<span class="cut">${name}</span>${remove?I('X'):''}</button>`;
  }
  const chips=()=>Array.from(selected,([topic,title])=>chip(topic,title,true)).join('');
  const badges=job=>(job.links||[]).map(({topic,title})=>chip(topic,title,false)).join('');

  function syncPicker(){
    $('linkCount').textContent=`${selected.size} of ${limit} linked`;
    $('linkSelection').hidden=!selected.size;
    $('linkSelection').innerHTML=chips();
    for(const box of $('linkResults').querySelectorAll('input')){
      box.checked=selected.has(box.value);
      box.disabled=!box.checked&&selected.size>=limit;
    }
  }
  function changed(){
    opener.classList.toggle('activebtn',selected.size>0);
    renderComposer();
    if(liveDialog==='links')syncPicker();
  }
  function unlink(event){
    const button=event.target.closest('button[data-unlink]');
    if(button&&selected.delete(button.dataset.unlink)){
      changed();onEdit();
      (liveDialog==='links'?$('linkSearch'):opener).focus();
    }
  }
  $('chips').addEventListener('click',unlink);
  opener.addEventListener('click',()=>{
    popup('Link chats',`<p class="sub">Use read-only excerpts from up to three completed chats. Relay saves your links when you send a message.</p>
      <label>Search chats<input type="search" id="linkSearch" maxlength="100" autocomplete="off" placeholder="Search completed chats"></label>
      <div class="row wrap" id="linkSelection"></div>
      <div id="linkResults" class="list" role="group" aria-label="Completed chats"></div>
      <div class="split"><span class="small" id="linkCount" role="status"></span>${btn('close','Done','Check','primary')}</div>`,'links');
    const input=$('linkSearch'), results=$('linkResults'), topic=current;
    let choices=new Map(), timer, sequence=0;
    $('linkSelection').addEventListener('click',unlink);
    results.addEventListener('change',event=>{
      const box=event.target;
      if(!box.checked)selected.delete(box.value);
      else if(choices.has(box.value)&&selected.size<limit)selected.set(box.value,choices.get(box.value));
      changed();onEdit();
    });
    function search(delay){
      clearTimeout(timer);
      const request=++sequence, query=input.value.trim();
      const relevant=()=>request===sequence&&input.isConnected&&liveDialog==='links'&&current===topic;
      results.innerHTML='<p class="hint" role="status">Searching…</p>';
      timer=setTimeout(async()=>{
        if(!relevant())return;
        try{
          const {topics}=await api('link_candidates',{topic,search:query});
          if(!relevant())return;
          const rows=topics.filter(item=>item.topic!==topic);
          choices=new Map(rows.map(item=>[item.topic,item.title]));
          results.innerHTML=rows.map(item=>`<div><label class="listrow">
            <input type="checkbox" value="${esc(item.topic)}">
            <span class="grow"><span class="cut row" title="${esc(item.title)}"><span class="cut">${esc(item.title||'Untitled chat')}</span></span>
            <small>${when(item.ts)}</small></span>
          </label></div>`).join('')||`<p class="hint" role="status">${query?'No matching chats. Try another search.':'No other completed chats yet.'}</p>`;
          results.scrollTop=0;
          syncPicker();
        }catch(error){
          if(relevant())results.innerHTML=`<p class="hint" role="alert">${esc(error.message)}</p>`;
        }
      },delay);
    }
    input.addEventListener('input',()=>search(180));
    syncPicker();search(0);input.focus();
  });
  return {reset,restore,ids:()=>[...selected.keys()],chips,badges};
}
