"use strict";

function setupCodeCheck(){
  let currentCheck=null;
  function cleanup(){
    const s=currentCheck;
    currentCheck=null;
    s?.controller?.abort();
  }
  function open(input){
    if(!input||!ticket||!data.pc||data.workspace?.project!=='owner'||view!=='analysis')return;
    cleanup();
    popup('Check a sum with Python',
      '<p>Use the whole-number differences from <bdi>'+esc(input.name)+'</bdi>. Relay also tests the same code with an empty list.</p>'+
      '<label>Calculation<textarea rows="5" spellcheck="false" maxlength="2048" id="codeInput">print(sum(differences))</textarea></label>'+
      '<p class="small">An isolated Windows worker supports integer arithmetic, sum, len and one loop over differences. Return a single integer. Imports and file access are disabled.</p>'+
      '<div class="split"><button type="button" id="codeRun" class="primary">Run checks</button>'+
      '<button type="button" id="codeStop" class="secondary" hidden>Stop checks</button></div>'+
      '<p id="codeOutcome" role="status" aria-live="polite"></p>','codeCheck');
    const field=$('codeInput'),run=$('codeRun'),stop=$('codeStop'),out=$('codeOutcome');
    const s=currentCheck={ticket,scope:data.draftScope,version:data.workspace.version};
    const active=()=>currentCheck===s&&liveDialog==='codeCheck'&&ticket===s.ticket&&view==='analysis'&&
      data?.draftScope===s.scope&&data.workspace?.project==='owner'&&data.workspace.version===s.version&&field===$('codeInput');
    field.oninput=()=>{out.textContent='';$('msg').textContent=''};
    stop.onclick=()=>s.controller?.abort();
    run.onclick=async()=>{
      if(!active()||s.controller)return;
      const controller=s.controller=new AbortController();
      field.disabled=run.disabled=true;
      stop.hidden=false;
      out.textContent='Checking the selected rows and an empty list…';
      $('msg').textContent='';
      try{
        const {name,sha256,selections,unit}=input;
        const response=await api('analysis',{op:'code',name,sha256,selections,unit,program:field.value},null,controller.signal);
        if(!active())return;
        if(controller.signal.aborted)throw Error('Stopped.');
        const {result,empty,expected,count}=response;
        if(response.sha256!==sha256||!Array.isArray(input.differences)||count!==input.differences.length||
           ![result,empty,expected].every(v=>typeof v==='string'&&/^-?\d{1,19}$/.test(v))||
           !input.differences.every(Number.isSafeInteger)||
           String(input.differences.reduce((sum,n)=>sum+BigInt(n),0n))!==expected)
          throw Error('The report changed. Analyze the selected ranges again.');
        const ok=result===expected&&empty==='0';
        out.textContent=(ok?'Both examples match. ':'The examples disagree. ')+
          count+' rows returned '+result+' (expected '+expected+'). Empty input returned '+empty+' (expected 0).';
      }catch(error){
        if(!active())return;
        out.textContent=controller.signal.aborted?'Checks stopped.':'';
        if(!controller.signal.aborted)$('msg').textContent=error.message||'Could not check this code.';
      }finally{
        s.controller=null;
        if(active()){
          field.disabled=run.disabled=false;
          stop.hidden=true;
          run.focus();
        }
      }
    };
  }
  return {open,cleanup};
}
