"use strict";

// This browser stores only the selected mode and the user's formatting instructions.
function setupVoiceModes(){
  const key='relay.voiceModes';
  const presets=[
    {id:'verbatim',label:'Verbatim',hint:'Keep the original Whisper transcript.'},
    {id:'cleanup',label:'Clean up',hint:'Remove fillers and false starts, then tidy punctuation.'},
    {id:'smart',label:'Smart prompt',hint:'Turn a rough idea into a clear request with the details you gave.'},
    {id:'agent',label:'Agent prompt',hint:'Organize the goal, requirements and deliverables. This does not switch chat modes.'}
  ];
  const controls=new Set();
  let custom=[],choice='verbatim',dialog;
  const all=()=>[...presets,...custom];
  const find=id=>all().find(item=>item.id===id);
  const nameTaken=(label,id)=>all().some(item=>item.id!==id&&item.label.toLowerCase()===label.toLowerCase());
  try{
    const saved=JSON.parse(localStorage.getItem(key));
    if(Array.isArray(saved?.custom)){
      for(const item of saved.custom){
        if(typeof item?.id!=='string'||!/^custom-\d+$/.test(item.id)||find(item.id))continue;
        if(typeof item.label!=='string'||typeof item.instructions!=='string')continue;
        const label=item.label.trim(),instructions=item.instructions.trim();
        if(label&&label.length<=40&&instructions&&instructions.length<=2000&&!nameTaken(label)){
          custom.push({id:item.id,label,instructions});
        }
      }
    }
    if(find(saved?.choice))choice=saved.choice;
  }catch{} // Storage can be unavailable or contain an outdated setting.

  function selected(){
    const item=find(choice);
    return {mode:item.instructions?'custom':item.id,label:item.label,instructions:item.instructions||''};
  }

  function render(select){
    const option=item=>`<option value="${item.id}" title="${esc(item.hint||item.label)}">${esc(item.label)}</option>`;
    select.innerHTML=presets.map(option).join('')+
      (custom.length?`<optgroup label="My modes">${custom.map(option).join('')}</optgroup>`:'')+
      '<option value="new">+ New custom mode…</option><option value="manage">Manage modes…</option>';
    select.value=choice;
    const item=find(choice);
    select.title='Dictation · '+item.label+(item.hint?' · '+item.hint:'');
  }

  function commit(next,items=custom){
    try{localStorage.setItem(key,JSON.stringify({choice:next,custom:items}))}
    catch{
      const message='Could not save dictation modes. Check browser storage and try again.';
      if(dialog?.open)dialog.querySelector('[role="alert"]').textContent=message;
      else notify(message);
      return;
    }
    choice=next;
    custom=items;
    for(const select of controls){
      if(select.isConnected===false)controls.delete(select);
      else render(select);
    }
    close();
  }

  function bind(select){
    if(!select)return;
    for(const previous of controls){
      if(previous.isConnected===false)controls.delete(previous);
    }
    render(select);
    if(controls.has(select))return;
    controls.add(select);
    select.addEventListener('change',()=>{
      const next=select.value;
      select.value=choice;
      if(next==='new')edit();
      else if(next==='manage')manage();
      else if(find(next))commit(next);
    });
  }

  // A separate top-layer dialog leaves Settings and the Steer draft mounted underneath.
  function close(){
    if(dialog?.open)dialog.close();
  }
  function page(title,content){
    if(!dialog){
      dialog=document.createElement('dialog');
      dialog.className='voice-editor';
      dialog.setAttribute('aria-labelledby','voiceEditorHeading');
      document.body.appendChild(dialog);
      dialog.addEventListener('close',()=>{if(!dialog.open)dialog.replaceChildren()});
    }
    dialog.innerHTML=`<div class="stack">
      <div class="split"><h2 id="voiceEditorHeading">${title}</h2>
      <button class="icon" type="button" aria-label="Close dictation modes" data-vm="close">${I('X')}</button></div>
      ${content}
      <p class="err" role="alert"></p>
    </div>`;
    dialog.querySelector('[data-vm="close"]').onclick=close;
    if(!dialog.open)dialog.showModal();
    dialog.scrollTop=0;
  }

  function manage(){
    const rows=all().map(item=>`<div class="vm-row">
      <button type="button" class="vm-choice" data-use="${item.id}" aria-pressed="${item.id===choice}">
        <span><strong>${esc(item.label)}</strong><small>${esc(item.hint||item.instructions)}</small></span>
        ${item.id===choice?I('Check'):''}
      </button>
      ${item.instructions?`<button type="button" class="secondary mini" data-edit="${item.id}" aria-label="Edit ${esc(item.label)}">Edit</button>`:''}
    </div>`).join('');
    page('Dictation modes',`<p class="sub">Choose how Relay prepares your words before you send them. The same choice applies to messages and Steer in this browser.</p>
      <div class="vm-list">${rows}</div>
      <button type="button" data-vm="new" class="primary">${I('Plus')}New custom mode</button>
      <p class="small">Verbatim uses Whisper alone. Other modes also use a local language model. You can review the text before sending.</p>`);
    dialog.querySelector('[data-vm="new"]').onclick=()=>edit(null,manage);
    for(const button of dialog.querySelectorAll('[data-use]')){
      button.onclick=()=>commit(button.dataset.use);
    }
    for(const button of dialog.querySelectorAll('[data-edit]')){
      button.onclick=()=>edit(find(button.dataset.edit),manage);
    }
    dialog.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
  }

  function edit(item=null,back=close){
    page(item?'Edit dictation mode':'New dictation mode',`<form class="stack" novalidate>
      <label>Mode name<input name="label" maxlength="40" placeholder="Meeting notes" required></label>
      <label>Formatting instructions<textarea name="instructions" maxlength="2000" rows="5" placeholder="Group my notes into decisions and next steps. Include owners and dates only when I mention them." required></textarea></label>
      <p class="small">Describe how to format each recording. Relay saves these instructions in this browser.</p>
      <div class="row wrap vm-actions">
        ${item?'<button type="button" class="danger" data-vm="delete">Delete</button>':''}
        <span class="grow"></span>
        <button type="button" data-vm="back">Cancel</button>
        <button type="submit" class="primary">Save &amp; use</button>
      </div>
      ${item?`<div class="hint" hidden>
        <p>Delete “${esc(item.label)}” from this browser?${choice===item.id?' Relay will switch to Verbatim.':''}</p>
        <div class="row wrap"><button type="button" data-vm="keep">Keep mode</button>
        <button type="button" class="danger secondary" data-vm="confirm">Delete mode</button></div>
      </div>`:''}
    </form>`);
    const form=dialog.querySelector('form'),name=form.elements.label,body=form.elements.instructions;
    const button=action=>form.querySelector('[data-vm="'+action+'"]');
    name.value=item?.label||'';
    body.value=item?.instructions||'';
    name.focus();
    button('back').onclick=back;
    if(item){
      const confirm=form.querySelector('.hint'),actions=form.querySelector('.vm-actions');
      button('delete').onclick=()=>{actions.hidden=true;confirm.hidden=false;button('keep').focus()};
      button('keep').onclick=()=>{actions.hidden=false;confirm.hidden=true;button('delete').focus()};
      button('confirm').onclick=()=>commit(choice===item.id?'verbatim':choice,custom.filter(m=>m.id!==item.id));
    }
    form.onsubmit=event=>{
      event.preventDefault();
      if(form.querySelector('.vm-actions').hidden)return;
      const label=name.value.trim(),instructions=body.value.trim();
      const alert=dialog.querySelector('[role="alert"]');
      if(!label||label.length>40||nameTaken(label,item?.id)){
        alert.textContent='Choose a unique mode name of up to 40 characters.';
        name.focus();
        return;
      }
      if(!instructions||instructions.length>2000){
        alert.textContent='Enter formatting instructions of up to 2,000 characters.';
        body.focus();
        return;
      }
      let index=1;
      while(find('custom-'+index))index++;
      const next={id:item?.id||'custom-'+index,label,instructions};
      commit(next.id,item?custom.map(m=>m.id===item.id?next:m):[...custom,next]);
    };
  }
  return {bind,selected,manage,close};
}
