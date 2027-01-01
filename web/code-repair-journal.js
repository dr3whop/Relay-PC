"use strict";

// This view displays owner-scoped server receipts. It never opens a repository,
// polls Relay, or renders a repair, approval, retry, or recovery control.
const CodeRepairJournalView = (() => {
  const states = {
    draft:"Draft", ready:"Ready to queue", running:"Repair in progress",
    review:"Ready for review", needs_reconnect:"Reconnect required",
    applying:"Waiting for file readback", reconcile_required:"Save needs reconciliation",
    applied:"Working file save verified", failed:"Repair stopped with an error",
    stopped:"Stopped", declined:"Declined. Relay did not save the proposed change.", stale:"Repository inputs changed",
  };
  const activeLabels = {
    drafting:"Writing a candidate", checking_original:"Checking the original",
    checking_candidate:"Checking candidates",
  };
  const publicationStates = {
    draft:["none"], ready:["none"], running:["none"], review:["pending_approval"],
    needs_reconnect:["none"], applying:["pending_readback"],
    reconcile_required:["reconcile_required"], applied:["applied"],
    failed:["none","confirmed_no_write"], stopped:["none","confirmed_no_write"],
    declined:["none"], stale:["none","confirmed_no_write"],
  };
  const approvalStates = ["pending_readback","reconcile_required","applied","confirmed_no_write"];
  const reconciliationStates = ["reconcile_required","applied","confirmed_no_write"];
  const publicationEvents = {
    approval_recorded:approvalStates, save_claimed:approvalStates,
    restart_reconcile:reconciliationStates, publication_uncertain:reconciliationStates,
    publication_verified:["applied"], publication_no_write:["confirmed_no_write"],
  };
  const outcomes = {
    claimed:"In progress", passed:"Passed", failed:"Failed", invalid_output:"Candidate rejected",
    timed_out:"Timed out", worker_unavailable:"Worker unavailable", interrupted:"Interrupted",
    cancelled:"Cancelled",
  };
  const eventLabels = {
    goal_created:"Goal created", scope_selected:"Repository scope confirmed", child_attached:"Task linked",
    run_started:"Repair started", attempt_claimed:"Attempt started", attempt_finished:"Attempt finished",
    review_ready:"Proposal ready for review", stopped:"Stopped", declined:"Proposal declined",
    restart_reconnect:"Relay restarted. Reconnect required.",
    restart_reconcile:"Relay restarted. Save needs reconciliation.",
    scope_stale:"Repository inputs changed", run_resumable:"Ready to queue after reconnect",
    review_reconnected:"Review restored after reconnect", attempt_budget_exhausted:"Attempt limit reached",
    baseline_interrupted:"Original check interrupted", approval_recorded:"Approval recorded",
    save_claimed:"Save attempt recorded", run_failed:"Check could not continue",
    publication_uncertain:"Save outcome unconfirmed", publication_verified:"Saved bytes verified",
    publication_no_write:"Save stopped before writing",
  };
  const actions = {
    draft:"select_scope_on_pc", ready:"queue_on_pc", running:"wait", review:"review_on_pc",
    needs_reconnect:"reconnect_on_pc", applying:"wait_for_readback",
    reconcile_required:"reconcile_on_pc", applied:"none", failed:"none", stopped:"none",
    declined:"none", stale:"new_goal",
  };
  const details = {
    review:"The diff is a proposal. Approval is pending.",
    needs_reconnect:"The journal kept the earlier checks. Reconnect in the original Personal session.",
    applying:"Approval was recorded. Relay is waiting for evidence from the working file.",
    reconcile_required:"The working file outcome is unknown. Use the original task to review the save.",
    applied:"Relay reopened the working file and verified the saved bytes at the recorded time.",
    stale:"The recorded checks apply to the earlier snapshot.",
  };
  const has = (object,key) => typeof key==="string" && Object.hasOwn(object,key);
  const permitsEvent = (publication,code) =>
    !has(publicationEvents,code) || publicationEvents[code].includes(publication.state);
  const natural = (value,max=Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(value) && value>=0 && value<=max;
  const stamp = value => natural(value,8640000000000000);
  const id = value => typeof value==="string" && /^[0-9a-f]{32}$/.test(value);
  const bounded = (value,max) => typeof value==="string" && value.length<=max;
  const kind = value => value==="syntax" || value==="isolated_unittest";
  const escape = value => value
    .replace(/[\u202a-\u202e\u2066-\u2069]/gu,char => "\\u"+char.charCodeAt(0).toString(16))
    .replace(/[&<>"']/g,char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));

  // Rebuild the wire summary from safe fields. No owner text, paths, digests,
  // diagnostics, task IDs or unrecognized fields enter this projection.
  function summary(receipt){
    if(receipt?.schemaVersion!==1 || !id(receipt.goalId) || !natural(receipt.revision) ||
      receipt.revision===0 || !has(states,receipt.state) || !Array.isArray(receipt.events) ||
      receipt.events.length>50 || !natural(receipt.nextCursor,receipt.revision) ||
      typeof receipt.hasMore!=="boolean")return null;
    const {goalId,revision,state,nextCursor,hasMore}=receipt;
    const check=receipt.check;
    if(!check || (check.kind!=="none" && (!kind(check.kind) || !has(outcomes,check.outcome) ||
      check.outcome==="claimed" || !stamp(check.observedAtMs) ||
      (check.count!==null && !natural(check.count,100000)) ||
      (check.kind==="syntax" && check.count!==null && check.count!==0) ||
      (check.outcome==="passed" && (check.kind==="syntax"?check.count!==0:!(check.count>0))))))return null;
    if(["review","applying","reconcile_required","applied"].includes(state) &&
      (!kind(check.kind) || check.outcome!=="passed"))return null;
    const publication=receipt.publication;
    if(!publication || !publicationStates[state].includes(publication.state))return null;
    if(state==="applied" && (publication.readback!=="verified" ||
      !["initial_readback","recovered_readback"].includes(publication.method) ||
      !stamp(publication.observedAtMs) || publication.observedAtMs<check.observedAtMs))return null;
    let previous=0;
    const events=[];
    for(const entry of receipt.events){
      if(!entry || !natural(entry.seq,revision) || !entry.seq || (previous && entry.seq!==previous+1) ||
        !has(eventLabels,entry.code) || !stamp(entry.atMs) || !permitsEvent(publication,entry.code))return null;
      previous=entry.seq;
      events.push({seq:entry.seq,code:entry.code,atMs:entry.atMs});
    }
    if((previous && previous!==nextCursor) || hasMore!==(nextCursor<revision) || (hasMore && !events.length))return null;
    return {
      schemaVersion:1,goalId,revision,state,
      check:check.kind==="none"?{kind:"none"}:{
        kind:check.kind,outcome:check.outcome,count:check.count,observedAtMs:check.observedAtMs,
      },
      publication:state==="applied"?{
        state:"applied",readback:"verified",method:publication.method,observedAtMs:publication.observedAtMs,
      }:{state:publication.state},
      nextAction:actions[state],events,nextCursor,hasMore,
    };
  }

  function time(value){
    const iso=new Date(value).toISOString();
    return '<time datetime="'+iso+'">'+iso.slice(0,19).replace("T"," ")+' UTC</time>';
  }
  function checkLabel(checkKind,count){
    if(checkKind==="syntax")return "Python syntax";
    if(count===null)return "Isolated unittest";
    return "Isolated unittest · "+count+(count===1?" case":" cases");
  }
  function attempts(rows,phase){
    if(!Array.isArray(rows) || rows.length>4)return "";
    const seen=new Set(),items=[];
    for(const row of rows){
      if(!row || !natural(row.slot,3) || seen.has(row.slot) || !kind(row.check_kind) ||
        !has(outcomes,row.status) || (row.case_count!==null && !natural(row.case_count,100000)))return "";
      seen.add(row.slot);
      const label=row.slot===0?"Original":("Candidate "+row.slot);
      if(row.status==="claimed"){
        const checking=(row.slot===0 && phase==="checking_original") ||
          (row.slot>0 && phase==="checking_candidate");
        const detail=checking?checkLabel(row.check_kind,null)+" · Trial started":
          row.slot>0 && phase==="drafting"?"Writing":"Attempt in progress";
        items.push('<li>'+label+' · '+detail+'</li>');
      }else{
        const count=row.check_kind==="syntax"?null:row.case_count;
        const detail=row.status==="invalid_output"?outcomes[row.status]:
          checkLabel(row.check_kind,count)+' · '+outcomes[row.status];
        items.push('<li>'+label+' · '+detail+'</li>');
      }
    }
    return items.length?'<h3>Attempts</h3><ol>'+items.join("")+'</ol>':"";
  }
  function hasRequirementCoverage(coverage,criteria){
    const rows=coverage?.requirements;
    return Array.isArray(rows) && rows.length===criteria.length+1 && rows.every((row,index)=>
      index===0?row?.source==="goal" && row.status==="not_separately_tested":
        row?.source==="criterion" && row.index===index-1 &&
        (row.status==="not_separately_tested" || row.status==="linked_selected_suite"));
  }

  function reviewedSuite(receipt){
    const check=receipt.requirementCoverage.reviewedCandidateCheck;
    if(!check || check.kind!=="isolated_unittest" || check.outcome!=="passed" ||
      !natural(check.count,100000) || check.count===0 || !stamp(check.observedAtMs) ||
      !natural(check.attemptSlot,3) || check.attemptSlot===0 || receipt.candidate?.slot!==check.attemptSlot ||
      !Array.isArray(receipt.attempts) || receipt.attempts.length>4)return null;
    const matches=receipt.attempts.filter(attempt=>attempt?.slot===check.attemptSlot);
    const attempt=matches[0];
    if(matches.length!==1 || attempt.check_kind!==check.kind || attempt.status!==check.outcome ||
      attempt.case_count!==check.count || attempt.finished_ms!==check.observedAtMs)return null;
    const manifestSha256=receipt.scope?.manifestSha256;
    const selectedTest=receipt.scope?.manifest?.test?.path;
    const sameScope=bounded(manifestSha256,64) && /^[0-9a-f]{64}$/.test(manifestSha256) &&
      attempt.manifest_sha256===manifestSha256;
    return {check,selectedTest:sameScope && bounded(selectedTest,180) && selectedTest?selectedTest:null};
  }

  function linksSelectedSuite(value,row,suite){
    if(row.status!=="linked_selected_suite" || !suite?.selectedTest ||
      row.attemptSlot!==suite.check.attemptSlot)return false;
    // Handoff encodes the validated repository path with dots. Never resolve a user path.
    if(!/^(?:[A-Za-z_][A-Za-z_0-9]*\/)*[A-Za-z_][A-Za-z_0-9]*\.py$/.test(suite.selectedTest))return false;
    const marker=" [selected-test:"+suite.selectedTest.replaceAll("/",".")+"]";
    if(!value.endsWith(marker))return false;
    const body=value.slice(0,-marker.length);
    return Boolean(body) && body===body.trimEnd() && !body.includes("[selected-test:");
  }

  function markup(receipt,safe,history,options){
    const goal=bounded(receipt.goalText,2000) && receipt.goalText.trim()?receipt.goalText:"Project goal";
    const criteria=Array.isArray(receipt.criteria) && receipt.criteria.length<=8 &&
      receipt.criteria.every(value=>bounded(value,256))?receipt.criteria:[];
    const phase=safe.state==="running" && has(activeLabels,receipt.activePhase)?receipt.activePhase:null;
    const diff=receipt.candidate?.diff;
    const {kind:checkKind,outcome,count,observedAtMs}=safe.check;
    const completedCheck=outcome==="passed"||outcome==="failed";
    let checkScope="The journal could not confirm that the check ran.";
    if(completedCheck&&checkKind==="syntax")checkScope="No behavior tests ran.";
    else if(outcome==="passed"&&count>0)
      checkScope="Only the selected tests ran. Review requirements outside their assertions.";
    const check=checkKind==="none"?"":'<p>'+checkLabel(checkKind,count)+
      ' · '+outcomes[outcome]+' · '+time(observedAtMs)+'</p>'+
      '<p class="small">'+checkScope+'</p>';
    const preview=safe.state==="review" && bounded(diff,524288) && diff.length?
      '<details data-journal-detail="proposal"><summary data-journal-focus="proposal">Proposed diff</summary>'+
      '<pre dir="ltr" tabindex="0" data-journal-focus="diff">'+escape(diff)+'</pre></details>':"";
    const saved=safe.state==="applied"?'<p>'+time(safe.publication.observedAtMs)+
      (safe.publication.method==="recovered_readback"?" · Verified during reconciliation":"")+'</p>':"";
    const activity=history.length?'<ol>'+history.map(event=>
      '<li>'+eventLabels[event.code]+' · '+time(event.atMs)+'</li>').join("")+'</ol>':
      '<p>No activity in this page.</p>';
    const more=safe.hasMore && options?.more?
      '<button type="button" class="secondary mini" data-journal-action="more" data-journal-focus="more">Load more activity</button>':"";
    const copy=options?.copy?'<button type="button" class="secondary mini" data-journal-action="copy" data-journal-focus="copy">Copy receipt</button>':"";
    const coverage=hasRequirementCoverage(receipt.requirementCoverage,criteria);
    const suite=coverage?reviewedSuite(receipt):null;
    const evidence=suite?.check;
    const suiteMarkup=evidence?'<p class="small">Reviewed candidate suite · Candidate '+evidence.attemptSlot+' · '+
      checkLabel(evidence.kind,evidence.count)+' · '+outcomes[evidence.outcome]+' · '+time(evidence.observedAtMs)+'</p>':"";
    const criterionRows=criteria.map((value,index)=>{
      const linked=coverage && linksSelectedSuite(value,receipt.requirementCoverage.requirements[index+1],suite);
      const status=coverage?'<span dir="ltr" class="small"> · Not separately tested'+
        (linked?" · Selected suite linked":"")+'</span>':"";
      return '<li dir="auto">'+escape(value)+status+'</li>';
    });
    return '<h2 dir="auto">'+escape(goal)+'</h2>'+
      (coverage?'<p class="small">Goal · Not separately tested</p>':"")+
      (criterionRows.length?'<ul aria-label="Acceptance criteria">'+criterionRows.join("")+'</ul>':"")+
      (details[safe.state]?'<p class="small">'+details[safe.state]+'</p>':"")+saved+check+
      suiteMarkup+attempts(receipt.attempts,phase)+preview+
      '<h3 tabindex="-1" data-journal-focus="activity">Activity</h3>'+activity+more+
      '<details data-journal-detail="receipt"><summary data-journal-focus="receipt">Shareable receipt</summary>'+
      '<pre dir="ltr" tabindex="0" data-journal-focus="json">'+escape(JSON.stringify(safe,null,2))+'</pre>'+copy+'</details>';
  }

  function mount(root,{isOwner,readPage,copySummary,onPageReceipt}={}){
    const allowed=()=>typeof isOwner==="function" && isOwner()===true;
    const unavailable="Journal unavailable.";
    root.innerHTML='<section class="card stack" aria-label="Code Repair Journal">'+
      '<p role="status" aria-live="polite" aria-atomic="true" data-journal-status></p>'+
      '<div class="stack" data-journal-body></div>'+
      '<p role="status" aria-live="polite" aria-atomic="true" data-journal-feedback></p></section>';
    const status=root.querySelector("[data-journal-status]");
    const body=root.querySelector("[data-journal-body]");
    const feedback=root.querySelector("[data-journal-feedback]");
    // A disputed page clears owner content and actions, but cannot reset the revision floor.
    let disputed=null;
    function sameOutcome(a,b){
      return a.state===b.state && a.publication.state===b.publication.state &&
        a.publication.readback===b.publication.readback && a.publication.method===b.publication.method &&
        a.publication.observedAtMs===b.publication.observedAtMs;
    }
    let current=null,history=[],generation=0,busy=false,disposed=false;
    function announce(element,message){
      if(element.textContent!==message)element.textContent=message;
    }
    function clear(message=""){
      if(disposed)return;
      generation++;
      current=null;
      history=[];
      busy=false;
      body.innerHTML="";
      announce(status,message);
      announce(feedback,"");
    }
    function shown(receipt,safe,append=false){
      const sameGoal=current?.goalId===safe.goalId;
      const opens=new Set(sameGoal?Array.from(body.querySelectorAll("details[open]"),item=>item.dataset.journalDetail):[]);
      const selected=body.ownerDocument.activeElement;
      const focus=sameGoal && body.contains(selected)?selected.dataset?.journalFocus:null;
      history=append?history.concat(safe.events):safe.events;
      current=safe;
      body.innerHTML=markup(receipt,safe,history,{more:typeof readPage==="function",copy:typeof copySummary==="function"});
      for(const disclosure of body.querySelectorAll("details")){
        if(opens.has(disclosure.dataset.journalDetail))disclosure.open=true;
      }
      if(focus){
        const replacement=Array.from(body.querySelectorAll("[data-journal-focus]"))
          .find(item=>item.dataset.journalFocus===focus);
        (replacement || body.querySelector('[data-journal-focus="activity"]'))?.focus({preventScroll:true});
      }
      announce(status,safe.state==="running" && has(activeLabels,receipt.activePhase)?
        activeLabels[receipt.activePhase]:states[safe.state]);
    }
    function show(receipt){
      if(disposed)return false;
      if(!allowed()){clear(unavailable);return false;}
      const safe=summary(receipt);
      if(!safe){clear(unavailable);return false;}
      if(disputed){
        if(safe.goalId!==disputed.goalId || safe.revision<disputed.revision ||
           safe.events[0]?.seq!==1 || (safe.revision===disputed.revision && !sameOutcome(safe,disputed)))
          return false;
        disputed=null;
      }
      if(current?.goalId===safe.goalId && safe.revision<current.revision)return false;
      generation++;
      busy=false;
      announce(feedback,"");
      shown(receipt,safe);
      return true;
    }
    async function activate(event){
      const button=event.target?.closest?.("button[data-journal-action]");
      if(!button || !body.contains(button) || !current || busy)return;
      if(!allowed()){clear(unavailable);return;}
      const action=button.dataset.journalAction;
      if(action!=="more" && action!=="copy")return;
      if(action==="more" && (!current.hasMore || typeof readPage!=="function"))return;
      if(action==="copy" && typeof copySummary!=="function")return;
      const start=generation,from=current;
      busy=true;
      button.setAttribute("aria-disabled","true");
      try{
        if(action==="copy"){
          await copySummary(JSON.stringify(from,null,2));
          if(start===generation && allowed())announce(feedback,"Receipt copied.");
        }else{
          announce(feedback,"Loading activity.");
          const receipt=await readPage({goalId:from.goalId,afterSequence:from.nextCursor,limit:50});
          if(start!==generation || !allowed())return;
          const safe=summary(receipt);
          // One revision has one publication outcome, even before its events are loaded.
          if(receipt?.goalId===from.goalId && receipt.revision===from.revision &&
             (!safe || !sameOutcome(safe,from))){
            disputed={goalId:from.goalId,revision:from.revision,state:from.state,publication:from.publication};
            clear(unavailable);
            onPageReceipt?.(null);
            announce(feedback,"Activity could not be loaded. Refresh the journal.");
            return;
          }
          if(!safe || safe.goalId!==from.goalId || safe.revision<from.revision ||
             !safe.events.length || safe.events[0].seq!==from.nextCursor+1 ||
             history.some(event=>!permitsEvent(safe.publication,event.code))){
            announce(feedback,"Activity could not be loaded. Refresh the journal.");
            return;
          }
          shown(receipt,safe,true);
          onPageReceipt?.(receipt);
          announce(feedback,"Activity loaded.");
        }
      }catch{
        if(start===generation && allowed())
          announce(feedback,action==="copy"?"Could not copy receipt.":"Activity could not be loaded.");
      }finally{
        if(start===generation){
          busy=false;
          button.removeAttribute("aria-disabled");
          if(!allowed())clear(unavailable);
        }
      }
    }
    root.addEventListener("click",activate);
    function dispose(){
      if(disposed)return;
      clear();
      disposed=true;
      root.removeEventListener("click",activate);
      root.innerHTML="";
    }
    return {show,clear,dispose};
  }

  return Object.freeze({summary,mount});
})();

// Connect the private view to the current Personal chat and existing host actions.
const CodeRepairJournalEntry=(()=>{
  let mounted=null;
  function close(){
    mounted?.dispose();
    mounted=null;
  }
  function open(id){
    const scope=data?.workspace;
    const job=topicData.find(row=>row.id===id&&row.mode==='code');
    if(!localRelay||!ticket||data?.pc!==true||data.offline||!data.repositoryCoding||
       scope?.project!=='owner'||view!=='chat'||!current||!job?.repairGoal)return;
    const session=ticket,topic=current,epoch=data.desktopEpoch,version=scope.version,goalId=job.repairGoal;
    popup('Repair journal',`<div id="repairJournalReceipt"></div>
      <div class="stack" id="repairJournalActions">
        <label id="repairJournalFolder" hidden>Granted repository<select id="repairJournalRoot"></select></label>
        <div class="row wrap">
          <button type="button" class="secondary" data-repair-action="reload">Refresh journal</button>
          <button type="button" class="secondary" data-repair-action="folders" hidden>Open coding folder access</button>
          <button type="button" class="primary" data-repair-action="reconnect" hidden>Reconnect review</button>
          <button type="button" class="primary" data-repair-action="reconcile" hidden>Verify saved file</button>
          <button type="button" class="primary" data-repair-action="approve" hidden>Save changes</button>
          <button type="button" class="secondary" data-repair-action="decline" hidden>Decline changes</button>
        </div><p class="hint" role="status" id="repairJournalMessage"></p>
      </div>`,'repairJournal');
    const panel=$('repairJournalActions'),select=$('repairJournalRoot'),folder=$('repairJournalFolder');
    const message=$('repairJournalMessage'),buttons=[...panel.querySelectorAll('button[data-repair-action]')];
    const controller=new AbortController(),requestIds=new Map();
    let receipt=null,busy=false;
    const active=()=>!controller.signal.aborted&&panel.isConnected&&liveDialog==='repairJournal'&&
      $('dialog').open&&session===ticket&&current===topic&&view==='chat'&&!changingProject&&
      data?.pc===true&&!data.offline&&data.desktopEpoch===epoch&&
      data.workspace?.project==='owner'&&data.workspace.version===version;
    const host=(op,params)=>api('code-repair-journal',{op,goalId,...params},null,controller.signal);
    const page=(afterSequence=0,limit=50)=>host('receipt',{afterSequence,limit});
    const journal=CodeRepairJournalView.mount($('repairJournalReceipt'),{
      isOwner:active,readPage:({afterSequence,limit})=>page(afterSequence,limit),
      copySummary:text=>navigator.clipboard.writeText(text),
      onPageReceipt(next){
        if(!active())return;
        receipt=next;
        paint();
        if(!next)buttons[0].focus({preventScroll:true});
      },
    });
    function dispose(){
      controller.abort();
      journal.dispose();
      panel.removeEventListener('click',click);
    }
    function paint(){
      const review=receipt?.state==='review'&&receipt.candidate;
      const reconnect=receipt?.state==='needs_reconnect'&&receipt.reconnectFrom==='review';
      const reconcile=receipt?.state==='reconcile_required';
      const show={reload:true,approve:review,decline:review,folders:reconnect||reconcile,reconnect,reconcile};
      folder.hidden=!(reconnect||reconcile);
      select.disabled=busy;
      for(const button of buttons){
        const action=button.dataset.repairAction;
        button.hidden=!show[action];
        button.disabled=busy||((action==='reconnect'||action==='reconcile')&&!select.value);
      }
    }
    async function load(){
      const next=await page();
      if(!active())return;
      receipt=next.goalId===goalId&&journal.show(next)?next:null;
      paint();
      if(folder.hidden)return;
      const found=await api('connections',{op:'list',topic,draft:''},null,controller.signal);
      if(!active())return;
      const prior=select.value;
      select.replaceChildren(new Option('Select a granted folder',''));
      for(const root of found.folders||[]){
        if(root.full===false&&root.write===true)select.add(new Option(root.path,root.id));
      }
      select.value=prior;
    }
    async function run(action,perform){
      busy=true;
      message.textContent=action==='reload'?'Loading journal…':'Checking the task outcome…';
      paint();
      let error='';
      try{if(perform)await perform();}catch(e){error=e.message||'Could not confirm the action.';}
      try{
        if(active())await load();
        if(active()&&perform)await updateChat(true,true);
      }catch(e){
        if(active()){
          receipt=null;
          journal.clear('Journal unavailable.');
          error=error||e.message||'Could not read the journal.';
        }
      }finally{
        busy=false;
        if(active()){
          message.textContent=error;
          paint();
          if(action!=='reload')buttons[0].focus({preventScroll:true});
        }
      }
    }
    function click(event){
      const button=event.target.closest('button[data-repair-action]');
      if(!active()||busy||!button||!panel.contains(button)||button.hidden||button.disabled)return;
      const action=button.dataset.repairAction;
      if(action==='reload')return void run(action);
      if(action==='folders')return void connections?.open(true);
      const {revision,candidate}=receipt,rootId=select.value;
      const key=action+':'+revision+':'+(action==='reconnect'?rootId:'');
      if(!requestIds.has(key))requestIds.set(key,
        Array.from(crypto.getRandomValues(new Uint8Array(16)),value=>value.toString(16).padStart(2,'0')).join(''));
      const requestId=requestIds.get(key);
      const requests={
        approve:()=>host('approve',{revision,requestId,candidateId:candidate.id,
          publishSha256:candidate.publish_sha256,diffSha256:candidate.diff_sha256}),
        decline:()=>api('action',{action:'decline',id,allowChat:false},null,controller.signal),
        reconnect:()=>host('reconnect',{revision,requestId,rootId}),
        reconcile:()=>host('reconcile',{revision,rootId}),
      };
      void run(action,requests[action]);
    }
    select.addEventListener('change',paint);
    panel.addEventListener('click',click);
    mounted={dispose};
    void run('reload');
  }
  return {open,close};
})();
