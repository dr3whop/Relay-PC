"use strict";

async function openDeviceConnections(){
  popup('Connections','<div id="deviceConnections" class="stack" aria-live="polite">Loading connections…</div>','deviceConnections');
  const panel=$('deviceConnections');
  const active=()=>panel.isConnected&&liveDialog==='deviceConnections';
  const categories={all:'All', '3d_printers':'3D printers', smart_home:'Smart home', ai_media:'AI & media', developer:'Developer'};
  const status={connected:'Connected',needs_setup:'Needs setup',offline:'Offline / error'};
  const action=(name,label,primary=false)=>`<button type="button" class="${primary?'primary':'secondary'}" data-device-action="${name}">${label}</button>`;
  let cards=[],manage=false,category='all',choice=null,working=false;
  const notice=message=>`<p role="status" class="device-notice">${esc(message)}</p>`;

  async function load(){
    const result=await api('connections/providers');
    cards=result.providers;manage=result.manage;
    if(active())list();
  }
  function list(message=''){
    choice=null;
    panel.innerHTML=`<label>Category<select id="deviceCategory">${Object.entries(categories).map(([key,label])=>
      `<option value="${key}"${key===category?' selected':''}>${label}</option>`).join('')}</select></label>
    ${manage?'':notice('Manage credentials on PC')}
    ${message?notice(message):''}
    ${cards.filter(card=>category==='all'||card.category===category).map(card=>`
      <article class="card device-card" data-provider="${esc(card.id)}">
        <h3>${esc(card.name)}</h3><p>${esc(card.summary)}</p>
        <p class="device-state" data-state="${esc(card.status)}">${esc(status[card.status])}</p>
        ${card.checked?'<p class="small">Last tested '+esc(new Date(card.checked*1000).toLocaleString())+'</p>':''}
        <div class="device-buttons">${manage?(card.checked?
          action('test-saved','Test')+action('connect','Edit')+action('confirm-disconnect','Disconnect'):
          action('connect','Connect',true)):''}${action('try','Try in Chat')}</div></article>`).join('')}
    ${action('integration-studio',manage?'Integration Studio':'Shared integration status')}
    ${manage?btn('legacyConnections','Files, code and snapshots','FolderClosed','secondary'):''}`;
  }
  function shell(title,body){
    panel.innerHTML=action('cancel','Back to connections')+`<h3>${esc(title)}</h3>`+body;
  }
  async function discover(card){
    choice={card,values:{},matches:[]};
    shell('1 of 3 · Find your device',notice('Looking for local devices…')+action('manual','Enter manually',true));
    const run=choice;
    try{
      const {candidates}=await api('connections/'+card.id+'/discover');
      if(!active()||choice!==run||run.manual)return;
      run.matches=candidates;
      shell('1 of 3 · Find your device',(candidates.length?
        `<div class="device-buttons">${candidates.map((entry,index)=>action('pick-'+index,esc(entry.label))).join('')}</div>`:
        notice('No candidate responded. Enter the address manually.'))+action('manual','Enter manually',true));
    }catch(error){if(active()&&choice===run&&!run.manual)shell('1 of 3 · Find your device',notice(error.message)+action('manual','Enter manually',true))}
  }
  function form(values){
    choice.manual=true;
    shell('2 of 3 · Enter settings',`<form id="deviceForm" class="stack">${choice.card.fields.map((f,i)=>`
      <div class="device-field"><label for="deviceField-${i}">${esc(f.label)}</label>
        <div class="device-buttons"><input id="deviceField-${i}" name="${esc(f.key)}"
          type="${esc(f.type)}" placeholder="${esc(f.placeholder)}" maxlength="4096" ${f.required?'required':''}
          value="${f.type==='password'?'':esc(values[f.key]||'')}" autocomplete="${f.type==='password'?'new-password':'off'}"
          aria-describedby="deviceHint-${i}">
        ${f.type==='password'?action('reveal-'+i,'Show'):''}</div>
        <p id="deviceHint-${i}" class="small">${esc(f.help_hint)}</p></div>`).join('')}
      <button class="primary" type="submit">Test connection</button></form>`);
  }
  async function verify(op){
    const run=choice;
    try{
      showBusy('3 of 3 · Verify connection',op==='save'?'Verifying and saving…':'Testing the device…');
      const result=await api('connections/'+run.card.id+'/'+op,run.values);
      if(!active()||choice!==run)return;
      if(!result.ok){
        run.values={};
        shell('3 of 3 · Verify connection',notice(result.message)+action('manual','Edit settings',true));
        return;
      }
      if(op==='save'){
        run.values={};
        await load();
        return;
      }
      shell('3 of 3 · Verify connection',notice('Connection verified.')+
        `<dl>${Object.entries(result.details).map(([key,value])=>`<dt>${esc(key)}</dt><dd>${esc(value)}</dd>`).join('')}</dl>`+
        action('manual','Edit settings')+action('save','Save connection',true));
    }catch(error){
      if(active()&&choice===run){
        run.values={};
        shell('3 of 3 · Verify connection',notice(error.message)+action('manual','Edit settings',true));
      }
    }finally{working=false}
  }
  function showBusy(title,message){
    working=true;
    shell(title,notice(message));
  }
  panel.addEventListener('change',event=>{
    if(event.target.id==='deviceCategory'){category=event.target.value;list()}
  });
  panel.addEventListener('submit',event=>{
    if(event.target.id!=='deviceForm'||!choice||working)return;
    event.preventDefault();
    choice.values=Object.fromEntries(new FormData(event.target));
    verify('test');
  });
  panel.addEventListener('click',async event=>{
    const el=event.target.closest('button[data-device-action]');
    if(!el)return;
    const cmd=el.dataset.deviceAction;
    const card=cards.find(item=>item.id===el.closest('[data-provider]')?.dataset.provider);
    if(cmd==='integration-studio'&&!working&&typeof openIntegrationStudio==='function')return openIntegrationStudio();
    if(cmd==='cancel'){if(!working)list();return}
    if(cmd==='connect'&&card){discover(card);return}
    if(cmd==='manual'&&choice){form(choice.values);choice.values={};return}
    if(cmd.startsWith('pick-')&&choice){form(choice.matches[Number(cmd.slice(5))].values);return}
    if(cmd.startsWith('reveal-')){
      const input=$('deviceField-'+cmd.slice(7)),reveal=input.type==='password';
      input.type=reveal?'text':'password';el.textContent=reveal?'Hide':'Show';return;
    }
    if(cmd==='save'&&!working&&choice){verify('save');return}
    if(cmd==='try'){
      if(!active()||busy||isUploading||voice.active)return;
      closePop();
      if($('prompt').value.trim()||files.length||chatLinks.ids().length||pcFiles.request().targets.length||due||branchDraft){
        notify('Your draft is still here. Open a new chat to try this connection.');
        return;
      }
      const session=ticket,generation=pageGeneration;
      await navigate('new');
      if(ticket!==session||pageGeneration!==generation+1||view!=='new'||$('prompt').value.trim())return;
      chooseMode('chat');
      $('prompt').value='Show my device connection status.';
      $('prompt').dispatchEvent(new Event('input',{bubbles:true}));
      focusPrompt();
      return;
    }
    if(working)return;
    try{
      if(cmd==='confirm-disconnect'&&card){
        choice={card};
        shell('Disconnect device',notice('Remove Relay’s saved connection?')+action('disconnect','Disconnect',true));
      }
      if(cmd==='disconnect'&&choice){
        showBusy('Disconnect device','Removing the connection…');
        await api('connections/'+choice.card.id+'/disconnect');
        if(active())await load();
      }
      if(cmd==='test-saved'&&card){
        showBusy('Verify connection','Testing the device…');
        const result=await api('connections/'+card.id+'/test',{saved:true});
        if(active()){
          await load();
          if(active())list(result.ok?'Connection verified.':result.message);
        }
      }
    }catch(error){if(active())list(error.message)}
    finally{working=false}
  });
  try{await load()}catch(error){if(active())panel.textContent=error.message}
}
