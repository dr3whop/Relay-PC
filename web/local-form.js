"use strict";

// Main client. Open only on a click. No grant or job is created here.
function setupLocalForm(){
  const enabled=()=>data?.pc&&!data.offline&&data.workspace?.project==='owner'&&
    mode==='desktop'&&location.hostname==='127.0.0.1'&&!!ticket;
  function button(){
    if(!enabled())return '';
    return '<div class="stack"><button type="button" class="secondary" data-do="localForm">Open practice form</button>'+
      '<p class="small">A local window with three fields and no submit action. Choose access here, then send the sample command in Desktop.</p></div>';
  }
  async function open(){
    if(!enabled())return;
    const session=ticket,version=data.workspace.version;
    const tab=window.open('about:blank','_blank','popup=yes,width=580,height=720,resizable=yes,scrollbars=yes');
    if(!tab){notify('Allow a pop-up for this Relay window, then try again.');return}
    try{
      tab.opener=null;
      const result=await api('local_form',{op:'open'});
      if(tab.closed||!enabled()||session!==ticket||data.workspace.version!==version||
          result.version!==version||!/^[a-f0-9]{32}$/.test(result.claim))throw Error();
      // The one-use bootstrap belongs to the new tab. Never put a bearer
      // credential in a URL, a window title or a message to another origin.
      tab.sessionStorage.setItem('relay.practice',JSON.stringify({claim:result.claim,version}));
      tab.location.replace('/local-form');
    }catch{
      tab.close();
      notify('Could not open the practice form. Check your PC session and current Desktop task.');
    }
  }
  return {button,open};
}

// Only the dedicated practice document mounts this client. No main app,
// generic command dispatcher, user HTML, forms, navigation or input events.
function startPractice(){
  const status=document.getElementById('practiceStatus'),stop=document.getElementById('practiceStop');
  const names=['Part','Planned_g','Used_g'],path=()=>location.hostname==='127.0.0.1'&&
    location.pathname==='/local-form'&&!location.search&&!location.hash;
  const fields=()=>Array.from(document.querySelectorAll('input'));
  const inputs=fields();
  let auth='',version,page='',title='',timer,request,closed=false,active=false,verified=false;
  const disconnected='Disconnected. Open a new practice form from Desktop.';
  const keepFocus='The practice window changed. Check the draft before trying again.';
  function clear(){for(const input of inputs)input.value=''}
  function finish(message,op='close',erase=false){
    if(erase)clear();
    if(closed)return;
    closed=true;active=false;stop.disabled=true;clearTimeout(timer);
    request?.abort();
    status.textContent=message;
    if(page&&auth)post({op,page},true).catch(()=>{});
    page='';auth='';
  }
  function live(){
    if(closed||!path()||localStorage.getItem('relay.device')!==auth)throw Error();
  }
  async function post(body,closing=false){
    if(!closing)live();
    const req=new AbortController(),timeout=setTimeout(()=>req.abort(),5000);
    if(!closing)request=req;
    try{
      const result=await fetch('/api/local_form',{
        method:'POST',credentials:'omit',cache:'no-store',keepalive:closing,signal:req.signal,
        headers:{'X-Relay':'1','Content-Type':'application/json',Authorization:'Bearer '+auth,
          'X-Relay-Project':'owner','X-Relay-Version':String(version)},body:JSON.stringify(body)
      });
      if(closing)return;
      if(result.status===401)clear();
      if(!result.ok)throw Error();
      const response=await result.json();
      live();
      if(req.signal.aborted)throw Error();
      return response;
    }finally{clearTimeout(timeout)}
  }
  function observe(){
    live();
    const controls=fields();
    if(document.title!==title||document.visibilityState!=='visible'||!document.hasFocus()||
       controls.length!==3||document.querySelector('form, [form], button:not(#practiceStop)'))throw Error();
    const values=controls.map((el,i)=>{
      const style=getComputedStyle(el);
      if(el!==inputs[i]||el.id!==names[i]||el.type!=='text'||el.form||el.readOnly||el.matches(':disabled')||
         !el.isConnected||!el.getClientRects().length||style.visibility!=='visible'||style.opacity==='0'||
         !el.closest('#printPractice section')||document.querySelectorAll('#'+names[i]).length!==1||
         (el.checkVisibility&&!el.checkVisibility({opacityProperty:true,visibilityProperty:true})))throw Error();
      return {name:names[i],kind:'text',value:el.value,visible:true,editable:true};
    });
    return {fields:values,visible:true,focused:true,canSubmit:false,submitted:false};
  }
  function same(expected){
    if(JSON.stringify(observe())!==JSON.stringify(expected))throw Error();
  }
  async function fill(token){
    active=true;verified=false;
    status.textContent='Checking the three fields…';
    for(let i=0;i<=3;i++){
      // Read the real controls again after each mutation and paint.
      await new Promise(resolve=>requestAnimationFrame(resolve));
      const before=observe();
      const next=await post({op:'read',page,token,...before});
      same(before);
      if(next.state==='verified'){
        if(before.fields.some(f=>!f.value))throw Error();
        active=false;verified=true;
        status.textContent='Verified all three fields. Nothing was submitted.';
        return;
      }
      if(next.state!=='permit'||i===3)throw Error();
      const edit=await post({op:'permit',page,token:next.token});
      same(before);
      const {name,value}=edit.change||{},index=names.indexOf(name);
      if(edit.state!=='edit'||index<0||inputs[index].value||typeof value!=='string'||
         !(index===0?/^[A-Za-z0-9][A-Za-z0-9 _-]{0,63}$/:/^(?:0|[1-9][0-9]{0,5})$/).test(value))throw Error();
      inputs[index].value=value;
      token=edit.token;
    }
  }
  async function poll(){
    try{
      const response=await post({op:'poll',page});
      if(response.state==='read')await fill(response.token);
      else if(response.state!=='idle')throw Error();
      if(!closed)timer=setTimeout(poll,800);
    }catch{finish(active?keepFocus:disconnected)}
  }
  function lost(){if(active)finish(keepFocus)}
  stop.addEventListener('click',()=>finish('Stopped. Review any fields already filled.','stop'));
  window.addEventListener('blur',lost);
  window.addEventListener('pagehide',()=>finish(disconnected,'close',true));
  window.addEventListener('storage',event=>{
    if(event.key==='relay.device'||event.key===null)finish(disconnected,'close',true);
  });
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState!=='visible')lost()});
  document.addEventListener('submit',event=>{event.preventDefault();finish(keepFocus)},true);
  document.addEventListener('input',()=>{
    if(active)lost();
    else if(verified&&!closed){verified=false;status.textContent='Edited since the last check.'}
  });
  async function register(){
    try{
      const init=sessionStorage.getItem('relay.practice');
      sessionStorage.removeItem('relay.practice');
      if(!init||!path()||window.top!==window)throw Error();
      const bootstrap=JSON.parse(init);
      auth=localStorage.getItem('relay.device');version=bootstrap.version;
      if(!auth||!Number.isSafeInteger(version)||version<0)throw Error();
      const result=await post({op:'register',claim:bootstrap.claim});
      if(!/^[a-f0-9]{32}$/.test(result.page)||!/^Relay print draft [a-f0-9]{16}$/.test(result.title))throw Error();
      page=result.page;title=result.title;document.title=title;
      stop.disabled=false;
      status.textContent='Ready for a Desktop command for 10 minutes.';
      await poll();
    }catch{finish(disconnected)}
  }
  return register();
}
if(typeof document!=='undefined'&&document.getElementById('printPractice'))startPractice();
