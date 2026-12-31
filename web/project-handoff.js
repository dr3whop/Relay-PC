"use strict";

// The host validates the original file with project_handoff.py and rechecks
// the PC session and selection for every operation. This view never runs a job.
const ProjectHandoffView = (() => {
  const maxBytes=16*1024, maxTime=253402300799999, sevenDays=7*86400000;
  const idPattern=/^task-[a-f0-9]{12}4[a-f0-9]{3}[89ab][a-f0-9]{15}$/;
  const refPattern=/^[a-f0-9]{32}$/;
  const outputs={
    repair_preview:"Repair preview", selected_test_result:"Selected test result",
    verified_save_receipt:"Verified save receipt",
  };
  const stages={
    unlinked:["planned","choose_repository_on_pc","Choose the repository on the PC."],
    draft:["planned","choose_repository_on_pc","Choose the repository on the PC."],
    ready:["planned","start_check_on_pc","Start the check on the PC."],
    running:["attempted","wait_for_check","Wait for the check."],
    review:["reviewed","review_candidate_on_pc","Review the candidate on the PC."],
    applying:["reviewed","wait_for_readback","Wait for working-file readback."],
    applied:["verified","inspect_verified_result","Inspect the verified result."],
    needs_reconnect:["blocked","reconnect_repository_on_pc","Reconnect the repository on the PC."],
    reconcile_required:["blocked","reconcile_save_on_pc","Reconcile the save on the PC."],
    stale:["blocked","start_new_task_on_pc","Start a new task on the PC."],
    failed:["blocked","inspect_failed_check_on_pc","Inspect the failed check on the PC."],
    stopped:["blocked","start_new_task_on_pc","Start a new task on the PC."],
    declined:["blocked","start_new_task_on_pc","Start a new task on the PC."],
  };
  const publications={
    review:["pending_approval"],applying:["pending_readback"],applied:["applied"],
    reconcile_required:["reconcile_required"],failed:["none","confirmed_no_write"],
    stopped:["none","confirmed_no_write"],stale:["none","confirmed_no_write"],
  };
  const outcomes={
    passed:"Passed",failed:"Failed",invalid_output:"Candidate rejected",timed_out:"Timed out",
    worker_unavailable:"Worker unavailable",interrupted:"Interrupted",cancelled:"Cancelled",
  };
  const labels={planned:"Planned",attempted:"Attempted",reviewed:"Reviewed",verified:"Verified",blocked:"Blocked"};
  const publicationLabels={
    none:"No publication recorded",pending_approval:"Awaiting approval",pending_readback:"Awaiting readback",
    applied:"Working file verified",reconcile_required:"Save outcome unresolved",
    confirmed_no_write:"Stopped before writing",
  };
  const errors={
    invalid_size:"Choose a JSON file between 1 byte and 16 KB.",
    unsupported_schema:"This handoff schema is unsupported.",
    duplicate_key:"This JSON file contains a repeated field.",
    invalid_document:"This file has an invalid handoff format.",
    unsafe_text:"The goal contains a path, encoded text, or a possible credential.",
    invalid_alias:"The repository label is invalid.",
    invalid_text:"The goal or criteria contain invalid text.",
    invalid_outputs:"The requested outputs are invalid.",
    invalid_criteria:"The acceptance criteria are invalid.",
    invalid_time:"The task dates are invalid.",
    future_task:"The task’s issue time is in the future.",
    expired_task:"This task has expired. Choose a fresh handoff file.",
    task_conflict:"This task ID already belongs to a different goal.",
    stale_preview:"The preview changed. Choose the file again.",
    stale_result:"The result changed. Preview it again.",
    unavailable:"This handoff is unavailable in the current scope.",
    quota_reached:"This session has reached its handoff limit.",
  };
  const disabledScope="Open Project Handoff in your signed-in Personal workspace.";
  const has=(object,key)=>typeof key==="string" && Object.hasOwn(object,key);
  const keys=(value,names)=>value!==null && typeof value==="object" && !Array.isArray(value) &&
    Object.keys(value).length===names.length && names.every(name=>Object.hasOwn(value,name));
  const integer=(value,min=0,max=maxTime)=>Number.isSafeInteger(value) && value>=min && value<=max;
  const matches=(pattern,value)=>typeof value==="string" && pattern.test(value);
  const escape=value=>String(value).replace(/[&<>"']/g,char=>
    ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));
  const safeText=(value,limit)=>typeof value==="string" && value.length>0 &&
    Array.from(value).length<=limit && value===value.trim() && value===value.normalize("NFKC") &&
    !/[\/\\\p{C}]/u.test(value) && !/%[a-f\d]{2}/i.test(value);

  function goalPreview(value){
    if(!keys(value,["previewId","alreadyImported","document"]) || !matches(refPattern,value.previewId) ||
      typeof value.alreadyImported!=="boolean")return null;
    const g=value.document;
    if(!keys(g,["schemaVersion","kind","taskId","repoAlias","issuedAtMs","expiresAtMs","goal","desiredOutputs",
      "acceptanceCriteria"]) || g.schemaVersion!==1 || g.kind!=="relay-project-goal" || !matches(idPattern,g.taskId) ||
      !matches(/^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/,g.repoAlias) || g.repoAlias.length>32 ||
      !integer(g.issuedAtMs,1) || !integer(g.expiresAtMs,g.issuedAtMs+1) || g.expiresAtMs-g.issuedAtMs>sevenDays ||
      !safeText(g.goal,2000) || !Array.isArray(g.desiredOutputs) || !g.desiredOutputs.length ||
      g.desiredOutputs.length>3 || !g.desiredOutputs.every(item=>has(outputs,item)) ||
      new Set(g.desiredOutputs).size!==g.desiredOutputs.length ||
      !Array.isArray(g.acceptanceCriteria) || !g.acceptanceCriteria.length || g.acceptanceCriteria.length>8 ||
      !g.acceptanceCriteria.every(item=>safeText(item,256)) ||
      new Set(g.acceptanceCriteria).size!==g.acceptanceCriteria.length)return null;
    return {previewId:value.previewId,alreadyImported:value.alreadyImported,document:{
      taskId:g.taskId,repoAlias:g.repoAlias,goal:g.goal,expiresAtMs:g.expiresAtMs,
      desiredOutputs:[...g.desiredOutputs],acceptanceCriteria:[...g.acceptanceCriteria],
    }};
  }

  function checkEvidence(check){
    if(check?.kind==="none")return keys(check,["kind"])?{kind:"none"}:null;
    if(!keys(check,["kind","outcome","count","observedAtMs"]) ||
      !["syntax","isolated_unittest"].includes(check.kind) || !has(outcomes,check.outcome) ||
      (check.count!==null && !integer(check.count,0,100000)) || !integer(check.observedAtMs) ||
      (check.kind==="syntax" && check.count!==0 && check.count!==null) ||
      (check.outcome==="passed" && (check.kind==="syntax"?check.count!==0:!integer(check.count,1,100000))))
      return null;
    return {kind:check.kind,outcome:check.outcome,count:check.count,observedAtMs:check.observedAtMs};
  }

  function receipt(value, taskId){
    if(!keys(value,["schemaVersion","kind","taskId","status","evidence","nextTasks"]) || value.schemaVersion!==1 ||
      value.kind!=="relay-project-result" || !matches(idPattern,value.taskId) || value.taskId!==taskId)return null;
    const e=value.evidence;
    if(!keys(e,["journalState","journalRevision","check","publication"]) || !has(stages,e.journalState))return null;
    const state=e.journalState, revision=e.journalRevision;
    const [status,next]=stages[state];
    if(value.status!==status || !Array.isArray(value.nextTasks) || value.nextTasks.length!==1 ||
      value.nextTasks[0]!==next || (state==="unlinked"?revision!==null:!integer(revision,1)))return null;
    const check=checkEvidence(e.check), p=e.publication;
    if(!check || (state==="unlinked" && check.kind!=="none") ||
      (["review","applying","applied","reconcile_required"].includes(state) && check.outcome!=="passed") ||
      !(publications[state]||["none"]).includes(p?.state))return null;
    let publication;
    if(state==="applied"){
      if(!keys(p,["state","readback","method","observedAtMs"]) || p.readback!=="verified" ||
        !["initial_readback","recovered_readback"].includes(p.method) ||
        !integer(p.observedAtMs,check.observedAtMs))return null;
      publication={state:p.state,readback:p.readback,method:p.method,observedAtMs:p.observedAtMs};
    }else{
      if(!keys(p,["state"]))return null;
      publication={state:p.state};
    }
    return {schemaVersion:1,kind:"relay-project-result",taskId,status,
      evidence:{journalState:state,journalRevision:revision,check,publication},nextTasks:[next]};
  }

  function time(value){
    const iso=new Date(value).toISOString();
    return '<time datetime="'+iso+'">'+iso.slice(0,19).replace("T"," ")+' UTC</time>';
  }

  function button(action,label){
    return '<button type="button" class="secondary" data-handoff-action="'+action+'">'+label+'</button>';
  }

  function goalMarkup(preview, imported, canImport, canDraft, drafted, canOpen){
    if(!preview)return "";
    const g=preview.document;
    return '<h3 tabindex="-1" data-handoff-goal-heading>Goal preview</h3>'+
      '<p dir="auto">'+escape(g.goal)+'</p><dl><dt>Task ID</dt><dd>'+escape(g.taskId)+'</dd>'+
      '<dt>Repository label</dt><dd><bdi>'+escape(g.repoAlias)+'</bdi></dd>'+
      '<dt>Expires</dt><dd>'+time(g.expiresAtMs)+'</dd></dl>'+
      '<p class="small">The label identifies the intended repository. Choose its folder on the PC when starting work.</p>'+
      '<h4>Requested outputs</h4><ul>'+g.desiredOutputs.map(item=>'<li>'+outputs[item]+'</li>').join("")+'</ul>'+
      '<h4>Acceptance criteria</h4><ul>'+g.acceptanceCriteria.map(item=>'<li dir="auto">'+escape(item)+'</li>').join("")+'</ul>'+
      (imported?'<p>Goal imported.</p>'+
        (canDraft && !drafted?button("create-draft","Create journal draft"):
          drafted && canOpen?button("open-draft","Open Code with Relay"):""):canImport?
        '<p class="small">Import saves this goal for review.</p>'+button("import","Import goal"):"");
  }

  function resultMarkup(taskId, result, readyToSave){
    if(!taskId)return "";
    let html='<h3>Result</h3>'+button("preview-result","Preview result");
    if(!result)return html;
    const {check,publication,journalState:state,journalRevision:revision}=result.evidence;
    html+='<h4 tabindex="-1" data-handoff-result-heading>Result preview</h4><dl><dt>Status</dt><dd>'+
      labels[result.status]+'</dd><dt>Publication</dt><dd>'+publicationLabels[publication.state]+'</dd>';
    if(revision!==null)html+='<dt>Journal revision</dt><dd>'+revision+'</dd>';
    if(check.kind!=="none"){
      const test=check.kind==="syntax"?"Python syntax":"Isolated unittest";
      const count=check.kind==="syntax"?" · 0 behavioral tests":
        (check.count===null?"":" · "+check.count+(check.count===1?" case":" cases"));
      html+='<dt>Check</dt><dd>'+test+count+' · '+outcomes[check.outcome]+' · '+time(check.observedAtMs)+'</dd>';
    }
    if(publication.state==="applied"){
      const method=publication.method==="recovered_readback"?"Recovered readback":"Initial readback";
      html+='<dt>Readback</dt><dd>'+method+' · '+time(publication.observedAtMs)+'</dd>';
    }
    html+='<dt>Next task</dt><dd>'+stages[state][2]+'</dd></dl>';
    return html+(readyToSave?button("download","Approve and download result"):"");
  }

  function mount(root,{getScope,previewGoal,importGoal,createDraft,openDraft,previewResult,exportResult,download,taskId}={}){
    function currentScope(){
      try{
        const value=typeof getScope==="function"?getScope():null;
        return value && value.project==="owner" && typeof value.actor==="string" &&
          value.actor.length>0 && integer(value.version)?value:null;
      }catch{return null;}
    }
    const initial=currentScope(), bound=initial && {actor:initial.actor,version:initial.version};
    root.innerHTML='<section class="stack" aria-label="Project Handoff">'+
      '<div data-handoff-controls></div><p role="status" aria-live="polite" aria-atomic="true" data-handoff-status></p></section>';
    const controls=root.querySelector("[data-handoff-controls]");
    const status=root.querySelector("[data-handoff-status]");
    const announce=value=>{if(status.textContent!==value)status.textContent=value;};
    let active=Boolean(bound), disposed=false, request=null, exclusive=false;
    let goal=null, imported=false, drafted=false, selected=matches(idPattern,taskId)?taskId:null, result=null, exportId=null;
    let picker, goalPanel, resultPanel;

    function invalidate(){
      if(disposed)return;
      active=false;
      request?.abort();
      request=null;
      goal=null;
      imported=false;
      drafted=false;
      selected=null;
      result=null;
      exportId=null;
      controls.innerHTML="";
      announce(disabledScope);
    }
    function scoped(){
      if(!active || disposed)return false;
      const scope=currentScope();
      if(scope && scope.actor===bound.actor && scope.version===bound.version)return true;
      invalidate();
      return false;
    }
    function busy(){
      if(!active)return;
      picker.disabled=exclusive;
      for(const item of controls.querySelectorAll("[data-handoff-action]"))item.disabled=Boolean(request);
    }
    function render(){
      goalPanel.innerHTML=goalMarkup(goal,imported,typeof importGoal==="function",typeof createDraft==="function",drafted,
        typeof openDraft==="function");
      resultPanel.innerHTML=resultMarkup(
        typeof previewResult==="function"?selected:null,result,
        Boolean(exportId) && typeof exportResult==="function" && typeof download==="function");
      busy();
    }
    async function perform(message, work, success, fail, {replace=false,confirm=false}={}){
      if(!scoped() || (request && (!replace || exclusive)))return;
      request?.abort();
      const controller=new AbortController();
      request=controller;
      exclusive=confirm;
      announce(message);
      busy();
      try{
        const value=await work(controller.signal);
        if(request===controller && scoped())success(value);
      }catch(error){
        if(request===controller && scoped()){
          if(error?.code==="unavailable" || error?.code==="scope_changed")invalidate();
          else fail(error);
        }
      }finally{
        if(request===controller){
          request=null;
          exclusive=false;
          if(scoped())busy();
        }
      }
    }
    const message=(error,fallback)=>has(errors,error?.code)?errors[error.code]:fallback;
    function onChange(event){
      if(event.target!==picker || !scoped() || exclusive)return;
      const file=picker.files?.[0];
      const last=picker.files?.length;
      picker.value="";
      request?.abort();
      request=null;
      goal=null;
      imported=false;
      drafted=false;
      selected=null;
      result=null;
      exportId=null;
      render();
      if(!file){announce("");return;}
      if(last!==1 || !integer(file.size,1,maxBytes) || !matches(/\.json$/i,file.name)){
        announce(errors.invalid_size);
        return;
      }
      if(typeof previewGoal!=="function"){announce("Goal preview is unavailable.");return;}
      return perform("Checking handoff file.",signal=>previewGoal(file,{signal}),value=>{
        goal=goalPreview(value);
        if(!goal){announce(errors.invalid_document);picker.focus();return;}
        imported=goal.alreadyImported;
        if(imported)selected=goal.document.taskId;
        render();
        announce(imported?"This goal was already imported.":"Review the goal before importing.");
        goalPanel.querySelector("[data-handoff-goal-heading]")?.focus();
      },error=>{announce(message(error,"Could not preview this file."));picker.focus();},{replace:true});
    }
    function onClick(event){
      const control=event.target?.closest?.("[data-handoff-action]");
      if(!control || !controls.contains(control) || !scoped() || request)return;
      const action=control.dataset.handoffAction;
      if(action==="open-draft" && imported && goal && drafted && typeof openDraft==="function"){
        const {taskId,goal:prompt}=goal.document;
        return openDraft({taskId,goal:prompt});
      }
      if(action==="import" && goal && !imported && typeof importGoal==="function"){
        const preview=goal;
        return perform("Importing reviewed goal.",signal=>importGoal(preview.previewId,{signal}),value=>{
          if(!keys(value,["taskId","replayed"]) || value.taskId!==preview.document.taskId ||
            typeof value.replayed!=="boolean"){
            goal=null;render();announce("Import could not be confirmed. Choose the file again.");picker.focus();return;
          }
          imported=true;
          selected=value.taskId;
          render();
          announce(value.replayed?"This goal was already imported.":"Goal imported for review.");
          goalPanel.querySelector("[data-handoff-goal-heading]")?.focus();
        },error=>{
          goal=null;
          render();
          announce(message(error,"Import could not be confirmed. Choose the file again."));
          picker.focus();
        },{confirm:true});
      }
      if(action==="create-draft" && imported && goal && !drafted && typeof createDraft==="function"){
        const {taskId,repoAlias}=goal.document;
        return perform("Creating journal draft.",signal=>createDraft({taskId,repoAlias},{signal}),value=>{
          if(!keys(value,["taskId","goalId","replayed"]) || value.taskId!==taskId ||
            !matches(refPattern,value.goalId) || typeof value.replayed!=="boolean"){
            announce("Could not confirm the journal draft.");
            return;
          }
          drafted=true;
          result=null;
          exportId=null;
          render();
          announce(value.replayed?"This journal draft already exists.":"Journal draft created for review.");
          goalPanel.querySelector("[data-handoff-goal-heading]")?.focus();
        },error=>announce(message(error,"Could not create the journal draft.")),{confirm:true});
      }
      if(action==="preview-result" && selected && typeof previewResult==="function"){
        result=null;
        exportId=null;
        return perform("Loading result preview.",signal=>previewResult(selected,{signal}),value=>{
          result=keys(value,["exportId","result"]) && matches(refPattern,value.exportId)?receipt(value.result,selected):null;
          exportId=result?value.exportId:null;
          render();
          announce(result?"Review the result before downloading.":"This result has an invalid format.");
          (result?resultPanel.querySelector("[data-handoff-result-heading]"):
            resultPanel.querySelector('[data-handoff-action="preview-result"]'))?.focus();
        },error=>{
          render();
          announce(message(error,"Could not preview this result."));
          resultPanel.querySelector('[data-handoff-action="preview-result"]')?.focus();
        });
      }
      if(action==="download" && selected && result && exportId &&
        typeof exportResult==="function" && typeof download==="function"){
        const preview=result, reference=exportId;
        exportId=null;
        return perform("Preparing the approved download.",signal=>exportResult(reference,{signal}),value=>{
          const exact=receipt(value,selected);
          if(!exact || JSON.stringify(exact)!==JSON.stringify(preview)){
            result=null;
            render();
            announce(errors.stale_result);
            resultPanel.querySelector('[data-handoff-action="preview-result"]')?.focus();
            return;
          }
          download({name:"relay-result-"+exact.taskId+".json",text:JSON.stringify(exact,null,2)+"\n"});
          render();
          announce("Result downloaded.");
          resultPanel.querySelector("[data-handoff-result-heading]")?.focus();
        },error=>{
          result=null;
          render();
          announce(message(error,"Could not download this result. Preview it again."));
          resultPanel.querySelector('[data-handoff-action="preview-result"]')?.focus();
        },{confirm:true});
      }
    }
    function dispose(){
      if(disposed)return;
      invalidate();
      disposed=true;
      root.removeEventListener("change",onChange);
      root.removeEventListener("click",onClick);
      root.innerHTML="";
    }
    if(active){
      controls.innerHTML='<label>Choose a Project Handoff JSON file <input type="file" accept=".json,application/json" data-handoff-file></label>'+
        '<div class="stack" data-handoff-goal></div><div class="stack" data-handoff-result></div>';
      picker=controls.querySelector("[data-handoff-file]");
      goalPanel=controls.querySelector("[data-handoff-goal]");
      resultPanel=controls.querySelector("[data-handoff-result]");
      root.addEventListener("change",onChange);
      root.addEventListener("click",onClick);
      render();
      picker.focus();
    }else invalidate();
    return {invalidate,dispose};
  }

  return Object.freeze({mount});
})();
