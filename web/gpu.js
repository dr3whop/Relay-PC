"use strict";

// Settings only. The queue belongs to this Relay process. Optional device
// metrics cover all programs and say nothing about which models are loaded.
function setupGPU(){
  const kinds=new Map([
    ['chat','Chat'],['agent','Agent'],['desktop','Desktop'],['vision','Vision'],
    ['document','Document'],['voice','Dictation'],['render','Render'],['evaluation','Evaluation']
  ]);
  let generation=0,timer;
  function placeholder(){
    if(!ticket||data?.pc!==true)return '';
    return `<section id="gpuPanel" aria-labelledby="gpuTitle">
      <div class="gpu-line">
        <div><strong id="gpuTitle">Relay GPU queue</strong>
          <p id="gpuState" role="status">Checking the queue…</p></div>
        <button type="button" id="gpuToggle" class="secondary" aria-describedby="gpuHint" hidden></button>
      </div>
      <p class="small" id="gpuCounts" hidden></p>
      <p class="small" id="gpuMetrics" hidden></p>
      <p class="small" id="gpuHint">Models loaded by other apps stay loaded.</p>
    </section>`;
  }
  function deviceMetrics(raw){
    if(typeof raw!=='string'||raw.length>900)return '';
    const [header,...rows]=raw.trim().split(/\r?\n/);
    if(header!=='Name, free VRAM, total VRAM, GPU load')return '';
    const lines=[];
    for(const [i,row] of rows.entries()){
      // Discard the device name. Never echo raw diagnostic output.
      const fields=/^[^,]+,\s*(\d{1,8}) MiB,\s*(\d{1,8}) MiB,\s*(\d{1,3})\s*%$/.exec(row);
      if(!fields)continue;
      const free=Number(fields[1]),total=Number(fields[2]),load=Number(fields[3]);
      if(!total||free>total||load>100)continue;
      lines.push((rows.length===1?'Device':'GPU '+(i+1))+' load '+load+'% · '+free+' of '+total+' MiB VRAM free');
    }
    return lines.join('\n');
  }
  function describe(state){
    if(!state||!['busy','idle','yielding','closed'].every(k=>typeof state[k]==='boolean')||
      ![state.waiting,state.elapsed].every(n=>Number.isSafeInteger(n)&&n>=0)||
      (state.paused!==undefined&&typeof state.paused!=='boolean')||
      (!state.busy&&(state.idle||state.elapsed))||(state.yielding&&!state.idle))throw Error('Unavailable');
    const task=kinds.get(state.kind)||'Relay task';
    const running=state.yielding?'Background work stopping':(state.idle?'Background · ':'')+task+' running';
    if(state.closed)return 'Closed';
    if(state.paused)return state.busy?'New work paused · '+running:'Paused';
    return state.busy?running:state.waiting?'Waiting to start':'Idle';
  }
  function dispose(){
    generation++;
    clearTimeout(timer);
  }
  $('dialog').addEventListener('close',()=>{if(!$('dialog').open)dispose()});
  function mount(){
    dispose();
    const panel=$('gpuPanel'),owner=ticket,scope=data?.draftScope,version=generation;
    const active=()=>panel&&version===generation&&owner&&ticket===owner&&data?.pc===true&&
      data.draftScope===scope&&liveDialog==='settings'&&$('dialog').open&&panel===$('gpuPanel');
    if(!active())return;
    const toggle=$('gpuToggle'),status=$('gpuState'),counts=$('gpuCounts'),metrics=$('gpuMetrics');
    const set=(node,text)=>{
      if(node.textContent!==text)node.textContent=text;
      node.hidden=!text;
    };
    let action='',changing=false,serial=0;
    function later(){
      timer=setTimeout(()=>{
        if(!active())return;
        if(document.hidden)later();
        else return run('status');
      },5000);
    }
    async function run(op){
      if(!active()||changing||!op)return;
      clearTimeout(timer);
      const seq=++serial,live=()=>seq===serial&&active();
      changing=op!=='status';
      if(changing){
        toggle.disabled=true;
        set(status,op==='pause'?'Pausing new work…':'Resuming the queue…');
      }
      try{
        const state=await api('gpu',{op});
        if(!live())return;
        set(status,describe(state));
        panel.dataset.state=state.closed?'closed':state.paused?'paused':state.busy?'busy':'ready';
        const seconds=state.elapsed;
        const time=(seconds>=60?Math.floor(seconds/60)+'m ':'')+seconds%60+'s elapsed';
        set(counts,state.closed?'':state.waiting+' waiting'+(state.busy?' · '+time:''));
        set(metrics,deviceMetrics(state.metrics?.['NVIDIA graphics']));
        action=state.closed||typeof state.paused!=='boolean'?'':state.paused?'resume':'pause';
        set(toggle,!action?'':action==='pause'?'Pause queue':'Resume queue');
        set($('gpuHint'),(action?'Pause lets foreground work finish and asks background work to stop. Resume or restart Relay to allow new work. ':'')+
          'Models loaded by other apps stay loaded.');
        if(!state.closed)later();
      }catch{
        if(!live())return;
        panel.dataset.state='unknown';
        set(status,changing?'Change unconfirmed. Checking again soon.':'Queue unavailable. Retrying soon.');
        action='';set(toggle,'');set(counts,'');set(metrics,'');
        later();  // Recover by reading status only, never repeat a change.
      }finally{
        if(live()){changing=false;toggle.disabled=false}
      }
    }
    toggle.onclick=()=>run(action);
    return run('status');
  }
  return {placeholder,mount,dispose};
}
