"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const vm=require("node:vm");

const source=readFileSync(join(__dirname,"..","web","code-repair-journal.js"),"utf8");
const fixture=JSON.parse(readFileSync(join(__dirname,"fixtures","Code_Repair_Fixture_v1.json"),"utf8"));
const view=vm.runInNewContext(source+"\nCodeRepairJournalView",{});
const canary=fixture.privacyCanary;
const path="C:\\Users\\Private\\maths.py";
const digest=fixture.sourceSha256.acceptedCandidate;
const goalId=fixture.goal.id;

function receipt(){
  return {
    schemaVersion:1,goalId,revision:11,state:"review",
    check:{kind:"isolated_unittest",outcome:"passed",count:2,observedAtMs:1009,diagnostic:canary},
    publication:{state:"pending_approval",operationId:canary},
    nextAction:"review_on_pc",nextCursor:11,hasMore:false,
    events:fixture.expected.eventCodes.map((code,index)=>({seq:index+1,code,atMs:1000+index,note:canary})),
    goalText:"<img src=x onerror=alert(1)> Fix & check",
    criteria:['Keep "same" inputs'],
    attempts:fixture.trialObservations.map(({slot,checkKind,outcome,caseCount})=>({
      slot,check_kind:checkKind,status:outcome,case_count:caseCount,
      private_diagnostic:canary,staged_target_sha256:digest,
    })),
    candidate:{diff:"+ <script>try()</script>\n+ "+path+"\n",publish_sha256:digest,id:canary},
    scope:{privatePath:path,head:digest,jobId:canary},localPublication:{operation_id:canary},
  };
}

function changed(original,state,publication,code){
  const seq=original.revision+1;
  return {...original,state,publication,revision:seq,nextCursor:seq,
    events:[...original.events,{seq,code,atMs:1010+seq}]};
}

function surface(){
  const doc={activeElement:null};
  const status={textContent:""}, feedback={textContent:""}, listeners=new Map();
  let html="",nodes=[],disclosures=[];
  const body={
    ownerDocument:doc,
    get innerHTML(){return html;},
    set innerHTML(markup){
      html=markup;
      nodes=Array.from(markup.matchAll(/<[^>]+data-journal-focus="([^"]+)"[^>]*>/g),([tag,focus])=>{
        const action=/data-journal-action="([^"]+)"/.exec(tag)?.[1];
        return {
          dataset:{journalFocus:focus,journalAction:action},attributes:{},
          focus(){doc.activeElement=this;},
          closest(){return action?this:null;},
          setAttribute(key,value){this.attributes[key]=value;},
          removeAttribute(key){delete this.attributes[key];},
        };
      });
      disclosures=Array.from(markup.matchAll(/data-journal-detail="([^"]+)"/g),([,name])=>({
        dataset:{journalDetail:name},open:false,
      }));
    },
    contains(node){return nodes.includes(node);},
    querySelectorAll(selector){
      if(selector==="details[open]")return disclosures.filter(item=>item.open);
      return selector==="details"?disclosures:nodes;
    },
    querySelector(selector){return this.querySelectorAll("[data-journal-focus]").find(item=>
      selector.includes('"'+item.dataset.journalFocus+'"'));},
  };
  const root={
    innerHTML:"",
    querySelector(selector){return {"[data-journal-body]":body,"[data-journal-status]":status,
      "[data-journal-feedback]":feedback}[selector];},
    addEventListener(event,handler){listeners.set(event,handler);},
    removeEventListener(event,handler){if(listeners.get(event)===handler)listeners.delete(event);},
  };
  const node=key=>nodes.find(item=>item.dataset.journalFocus===key);
  return {root,body,status,feedback,doc,node,listeners,
    async click(key){return listeners.get("click")({target:node(key)});}};
}

test("renders an escaped owner goal, attempts, proposal and historical activity",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true});
  assert.equal(mounted.show(receipt()),true);
  const html=page.body.innerHTML;
  assert.match(page.root.innerHTML,/role="status" aria-live="polite" aria-atomic="true"/);
  assert.match(html,/&lt;img src=x onerror=alert\(1\)&gt; Fix &amp; check/);
  assert.match(html,/Original · Isolated unittest · 2 cases · Failed/);
  assert.match(html,/Candidate 2 · Isolated unittest · 2 cases · Passed/);
  assert.match(html,/<summary[^>]*>Proposed diff<\/summary>/);
  assert.match(html,/<pre dir="ltr" tabindex="0"[^>]*>\+ &lt;script&gt;/);
  assert.match(html,/Proposal ready for review.*<time datetime/);
  assert.doesNotMatch(html,/<img|<script|Working file save verified|<button|data-do|data-id/);
  assert.equal(page.status.textContent,"Ready for review");
});

test("a three-case review stays scoped to selected tests",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true});
  const initial=receipt();
  const review={...initial,check:{...initial.check,count:3},criteria:[
    "Reject contradictory older updates at the same revision.",
    "Reject an event with an extra key.",
  ],attempts:[
    {slot:0,check_kind:"isolated_unittest",status:"failed",case_count:3},
    {slot:1,check_kind:"isolated_unittest",status:"passed",case_count:3},
  ]};
  assert.equal(mounted.show(review),true);
  assert.equal(page.status.textContent,"Ready for review");
  assert.match(page.body.innerHTML,/Original · Isolated unittest · 3 cases · Failed/);
  assert.match(page.body.innerHTML,/Candidate 1 · Isolated unittest · 3 cases · Passed/);
  assert.match(page.body.innerHTML,/Only the selected tests ran\. Review requirements outside their assertions\./);
  assert.match(page.body.innerHTML,/The diff is a proposal\. Approval is pending\./);
  assert.doesNotMatch(page.body.innerHTML,/file save verified|Saved bytes verified/);
});

test("an unavailable worker or missing test count does not claim tests ran",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true});
  const original=receipt();
  const failed=changed(original,"failed",{state:"none"},"attempt_finished");
  for(const [kind,outcome,count,label] of [
    ["isolated_unittest","worker_unavailable",null,"Worker unavailable"],
    ["isolated_unittest","worker_unavailable",0,"Worker unavailable"],
    ["isolated_unittest","failed",0,"Failed"],
    ["isolated_unittest","failed",null,"Failed"],
    ["isolated_unittest","failed",3,"Failed"],
    ["isolated_unittest","timed_out",2,"Timed out"],
    ["syntax","worker_unavailable",null,"Worker unavailable"],
  ]){
    assert.equal(mounted.show({...failed,candidate:null,attempts:[],
      check:{kind,outcome,count,observedAtMs:1009}}),true);
    assert.ok(page.body.innerHTML.includes(label));
    assert.match(page.body.innerHTML,/The journal could not confirm that the check ran\./);
    assert.doesNotMatch(page.body.innerHTML,/Only the selected tests ran|No behavior tests ran|file save verified/);
  }
});

test("declining an unsaved proposal confirms no save and keeps the check scope",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true});
  const review=receipt();
  assert.equal(mounted.show(review),true);
  const declined=changed(review,"declined",{state:"none"},"declined");
  assert.equal(mounted.show(declined),true);
  assert.equal(page.status.textContent,"Declined. Relay did not save the proposed change.");
  assert.match(page.body.innerHTML,/Proposal declined/);
  assert.match(page.body.innerHTML,/Only the selected tests ran/);
  assert.doesNotMatch(page.body.innerHTML,/Proposed diff|file save verified|Saved bytes verified/);
  assert.deepEqual(JSON.parse(JSON.stringify(view.summary(declined).publication)),{state:"none"});
});

test("verified readback, applying and reconciliation remain distinct from proposal",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true});
  const review=receipt();
  const applying=changed(review,"applying",{state:"pending_readback"},"approval_recorded");
  const claimed=changed(applying,"applying",{state:"pending_readback"},"save_claimed");
  const unresolved=changed(claimed,"reconcile_required",{state:"reconcile_required"},"publication_uncertain");
  const saved=changed(unresolved,"applied",{state:"applied",readback:"verified",
    method:"recovered_readback",observedAtMs:1040},"publication_verified");
  assert.equal(mounted.show(applying),true);
  assert.equal(page.status.textContent,"Waiting for file readback");
  assert.equal(mounted.show(claimed),true);
  assert.match(page.body.innerHTML,/Save attempt recorded/);
  assert.doesNotMatch(page.body.innerHTML,/Proposed diff|Working file save verified/);
  assert.equal(mounted.show(unresolved),true);
  assert.match(page.body.innerHTML,/working file outcome is unknown/);
  assert.equal(page.status.textContent,"Save needs reconciliation");
  assert.equal(mounted.show(saved),true);
  assert.equal(page.status.textContent,"Working file save verified");
  assert.match(page.body.innerHTML,/Verified during reconciliation/);
  assert.doesNotMatch(page.body.innerHTML,/Proposed diff|<button/);
  assert.equal(mounted.show(review),false);
  assert.equal(page.status.textContent,"Working file save verified");
  const forged={...saved,publication:{state:"applied"}};
  assert.equal(mounted.show(forged),false);
  assert.equal(page.body.innerHTML,"");
  assert.equal(page.status.textContent,"Journal unavailable.");
});

test("contradictory approval or save events cannot claim an effect in a proposal",()=>{
  const page=surface(),mounted=view.mount(page.root,{isOwner:()=>true});
  const proposal=receipt(), pending=proposal.publication, none={state:"none"};
  for(const [state,publication] of [["review",pending],["failed",none]]){
    for(const code of ["approval_recorded","save_claimed","publication_verified","publication_no_write"]){
      const forged=changed(proposal,state,publication,code);
      assert.equal(view.summary(forged),null);
      assert.equal(mounted.show(proposal),true);
      assert.equal(mounted.show(forged),false);
      assert.equal(page.body.innerHTML,"");
      assert.equal(page.status.textContent,"Journal unavailable.");
    }
  }

  const applying=changed(proposal,"applying",{state:"pending_readback"},"approval_recorded");
  const restart=changed(applying,"reconcile_required",{state:"reconcile_required"},"restart_reconcile");
  const stopped=changed(restart,"stopped",{state:"confirmed_no_write"},"publication_no_write");
  assert.equal(mounted.show(stopped),true);
  assert.match(page.body.innerHTML,/Approval recorded/);
  assert.match(page.body.innerHTML,/Save stopped before writing/);
  assert.doesNotMatch(page.body.innerHTML,/Saved bytes verified/);
});

test("continuation pages cannot contradict approval already in the activity history",async()=>{
  const page=surface(),proposal=receipt();
  const applying=changed(proposal,"applying",{state:"pending_readback"},"approval_recorded");
  const forged=changed(applying,"review",{state:"pending_approval"},"review_reconnected");
  const mounted=view.mount(page.root,{isOwner:()=>true,readPage:async()=>({...forged,
    events:forged.events.slice(-1),
  })});
  assert.equal(mounted.show({...applying,revision:forged.revision,hasMore:true}),true);
  await page.click("more");
  assert.equal(page.status.textContent,"Journal unavailable.");
  assert.equal(page.feedback.textContent,"Activity could not be loaded. Refresh the journal.");
  assert.doesNotMatch(page.body.innerHTML,/Review restored|Proposed diff/);
});


test("same-revision disputes clear publication evidence and disable copy until refresh",async()=>{
  const review=receipt();
  const applying=changed(review,"applying",{state:"pending_readback"},"approval_recorded");
  const claimed=changed(applying,"applying",applying.publication,"save_claimed");
  const saved=changed(claimed,"applied",{state:"applied",readback:"verified",
    method:"initial_readback",observedAtMs:1040},"publication_verified");
  for(const [full,cursor,overrides,code] of [
    [review,10,{state:"applied",publication:saved.publication},"publication_verified"],
    [saved,11,{state:"review",publication:review.publication},"review_reconnected"],
    [saved,12,{state:"review",publication:review.publication},"review_reconnected"],
    [saved,12,{publication:{...saved.publication,observedAtMs:1041}},"publication_verified"],
    [saved,12,{publication:{...saved.publication,method:"recovered_readback"}},"publication_verified"],
    [review,10,{},"publication_verified"],
    [review,10,{state:"failed",publication:{state:"none"}},"run_failed"],
  ]){
    const page=surface(),copies=[],receipts=[];
    const mounted=view.mount(page.root,{isOwner:()=>true,copySummary:async text=>copies.push(text),
      onPageReceipt:next=>receipts.push(next),
      readPage:async()=>({...full,...overrides,events:full.events.slice(cursor).map(e=>({...e,code}))})});
    assert.ok(mounted.show({...full,nextCursor:cursor,hasMore:true,events:full.events.slice(0,cursor)}));
    const oldCopy=page.node("copy");
    await page.click("more");
    assert.equal(page.status.textContent,"Journal unavailable.");
    assert.equal(page.body.innerHTML,"");
    assert.deepEqual(receipts,[null]);
    assert.match(page.feedback.textContent,/Refresh the journal/);
    await page.listeners.get("click")({target:oldCopy});
    assert.equal(copies.length,0);
    assert.ok(mounted.show(full));
    await page.click("copy");
    assert.equal(copies.length,1);
    assert.equal(JSON.parse(copies[0]).publication.state,full.publication.state);
  }
});

test("consistent approval, save and confirmed no-write pages remain copyable",async()=>{
  const review=receipt();
  const applying=changed(review,"applying",{state:"pending_readback"},"approval_recorded");
  const claimed=changed(applying,"applying",applying.publication,"save_claimed");
  const saved=changed(claimed,"applied",{state:"applied",readback:"verified",
    method:"initial_readback",observedAtMs:1040},"publication_verified");
  const stopped=changed(claimed,"stopped",{state:"confirmed_no_write"},"publication_no_write");
  for(const [first,full] of [[review,review],[applying,applying],[saved,saved],[stopped,stopped],[applying,saved]]){
    const page=surface(),copies=[],receipts=[];
    const mounted=view.mount(page.root,{isOwner:()=>true,copySummary:async text=>copies.push(text),
      onPageReceipt:next=>receipts.push(next),
      readPage:async()=>({...full,events:full.events.slice(10)})});
    assert.ok(mounted.show({...first,nextCursor:10,hasMore:true,events:first.events.slice(0,10)}));
    await page.click("more");
    assert.equal(page.feedback.textContent,"Activity loaded.");
    assert.deepEqual(receipts.map(next=>next.publication.state),[full.publication.state]);
    assert.equal(page.body.innerHTML.includes("Saved bytes verified"),full===saved);
    if(full===stopped)assert.match(page.body.innerHTML,/Save stopped before writing/);
    await page.click("copy");
    assert.equal(JSON.parse(copies[0]).publication.state,full.publication.state);
  }
});

test("syntax-only evidence and restart keep check, preview and save states separate",()=>{
  const page=surface(),mounted=view.mount(page.root,{isOwner:()=>true});
  const syntax={...receipt(),check:{kind:"syntax",outcome:"passed",count:0,observedAtMs:1009},attempts:[]};
  assert.equal(mounted.show(syntax),true);
  assert.match(page.body.innerHTML,/Python syntax · Passed/);
  assert.match(page.body.innerHTML,/No behavior tests ran\./);
  assert.doesNotMatch(page.body.innerHTML,/Isolated unittest|selected tests|file save verified/);
  assert.equal(mounted.show(changed(syntax,"needs_reconnect",{state:"none"},"restart_reconnect")),true);
  assert.equal(page.status.textContent,"Reconnect required");
  assert.match(page.body.innerHTML,/earlier checks/);
  assert.doesNotMatch(page.body.innerHTML,/Proposed diff|<button/);
});

test("the shareable preview and copied payload contain only the typed allowlist",async()=>{
  const page=surface(),copied=[];
  const mounted=view.mount(page.root,{isOwner:()=>true,copySummary:async value=>copied.push(value)});
  mounted.show(receipt());
  await page.click("copy");
  assert.equal(copied.length,1);
  for(const secret of [canary,path,digest,"maths.py","<img","diagnostic","publish_sha256","jobId"]){
    assert.ok(!copied[0].includes(secret),"leaked "+secret);
  }
  const parsed=JSON.parse(copied[0]);
  assert.deepEqual(Object.keys(parsed),["schemaVersion","goalId","revision","state","check","publication",
    "nextAction","events","nextCursor","hasMore"]);
  assert.deepEqual(Object.keys(parsed.events[0]),["seq","code","atMs"]);
  assert.deepEqual(parsed.publication,{state:"pending_approval"});
  assert.equal(page.feedback.textContent,"Receipt copied.");
  assert.match(page.body.innerHTML,/<summary[^>]*>Shareable receipt<\/summary>/);
  const sanitizedHtml=page.body.innerHTML.split("Shareable receipt")[1];
  for(const secret of [canary,digest,"maths.py"])assert.ok(!sanitizedHtml.includes(secret));
});

test("loads persisted activity pages and keeps native disclosure and keyboard focus",async()=>{
  const page=surface(),requests=[],full=receipt();
  const mounted=view.mount(page.root,{isOwner:()=>true,readPage:async input=>{
    requests.push({...input});
    return {...full,events:full.events.slice(input.afterSequence)};
  }});
  mounted.show({...full,events:full.events.slice(0,2),nextCursor:2,hasMore:true});
  page.body.querySelectorAll("details")[0].open=true;
  page.node("more").focus();
  await page.click("more");
  assert.deepEqual(requests,[{goalId,afterSequence:2,limit:50}]);
  const html=page.body.innerHTML;
  assert.match(html,/Goal created.*<time/);
  assert.match(html,/Proposal ready for review.*<time/);
  assert.equal((html.match(/Goal created/g)||[]).length,1);
  assert.equal(page.body.querySelectorAll("details")[0].open,true);
  assert.equal(page.doc.activeElement.dataset.journalFocus,"activity");
  assert.equal(page.feedback.textContent,"Activity loaded.");
  assert.doesNotMatch(html,/<button/);
});

test("blocks late pages after scope loss and removes owner data on teardown",async()=>{
  const page=surface(),full=receipt();
  let owner=true,resolve;
  const pending=new Promise(callback=>{resolve=callback;});
  const mounted=view.mount(page.root,{isOwner:()=>owner,readPage:()=>pending});
  mounted.show({...full,events:full.events.slice(0,2),nextCursor:2,hasMore:true});
  const loading=page.click("more");
  owner=false;
  resolve({...full,events:full.events.slice(2)});
  await loading;
  assert.equal(page.body.innerHTML,"");
  assert.equal(page.status.textContent,"Journal unavailable.");
  assert.equal(mounted.show(full),false);
  mounted.dispose();
  assert.equal(page.listeners.has("click"),false);
  assert.equal(page.root.innerHTML,"");
  assert.equal(mounted.show(full),false);
});

test("rejects invalid cursors, unknown event types and pass claims without evidence",()=>{
  const full=receipt();
  for(const invalid of [
    {...full,schemaVersion:2}, {...full,goalId:"C:\\Private"},
    {...full,check:{...full.check,count:0}},
    {...full,events:[{seq:11,atMs:1010,code:canary}]},
    {...full,nextCursor:2},
    {...full,hasMore:true}, {...full,events:[full.events[0],full.events.at(-1)]},
    {...full,publication:{state:"applied",readback:"verified"}},
    {...full,events:[{seq:11,atMs:1e18,code:"review_ready"}]},
  ])assert.equal(view.summary(invalid),null);
});

test("scope change clears a mounted private proposal and rejects its late page",async()=>{
  const page=surface(),full=receipt();
  const owner={actor:"session-a",project:"owner",version:1};
  let current={...owner},finish;
  const pending=new Promise(resolve=>{finish=resolve;});
  const mounted=view.mount(page.root,{
    isOwner:()=>current.actor===owner.actor && current.project===owner.project && current.version===owner.version,
    readPage:()=>pending,
  });
  assert.equal(mounted.show({...full,events:full.events.slice(0,2),nextCursor:2,hasMore:true}),true);
  assert.match(page.body.innerHTML,/Proposed diff/);
  const inFlight=page.click("more");
  current={...owner,project:"space-other",version:2};
  mounted.clear();
  assert.equal(page.body.innerHTML,"");
  finish({...full,events:full.events.slice(2)});
  await inFlight;
  assert.equal(page.body.innerHTML,"");
  current={...owner,version:3};
  assert.equal(mounted.show(full),false);
  assert.equal(page.body.innerHTML,"");
});


function coverageReceipt(){
  const row=receipt(), observedAtMs=row.check.observedAtMs;
  return {...row,
    criteria:["Reject contradictory updates.","Reject an extra <key>."],
    candidate:{...row.candidate,slot:2},
    attempts:[{slot:2,check_kind:"isolated_unittest",status:"passed",case_count:2,finished_ms:observedAtMs}],
    requirementCoverage:{
      requirements:[{source:"goal",status:"not_separately_tested"},
        {source:"criterion",index:0,status:"not_separately_tested"},
        {source:"criterion",index:1,status:"not_separately_tested"}],
      reviewedCandidateCheck:{attemptSlot:2,...row.check},
    },
  };
}

test("owner coverage labels every requirement and separates exact candidate suite evidence",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true}), row=coverageReceipt();
  assert.equal(mounted.show(row),true);
  const html=page.body.innerHTML;
  assert.match(html,/Goal · Not separately tested/);
  assert.match(html,/Reject contradictory updates\.<span[^>]+> · Not separately tested/);
  assert.match(html,/Reject an extra &lt;key&gt;\.<span[^>]+> · Not separately tested/);
  assert.match(html,/Reviewed candidate suite · Candidate 2 · Isolated unittest · 2 cases · Passed · <time/);
  assert.doesNotMatch(html,/Requirements satisfied|criteria passed|<key>/);
  assert.equal(Object.hasOwn(view.summary(row),"requirementCoverage"),false);
  assert.doesNotMatch(html.split("Shareable receipt")[1],/requirementCoverage|Reject an extra/);

  const applied=changed(row,"applied",{state:"applied",readback:"verified",
    method:"initial_readback",observedAtMs:1040},"publication_verified");
  assert.equal(mounted.show(applied),true);
  assert.match(page.body.innerHTML,/Goal · Not separately tested/);
  assert.match(page.body.innerHTML,/Reviewed candidate suite/);
  assert.equal(page.status.textContent,"Working file save verified");
});

test("a selected-suite link keeps every criterion untested individually and requires an exact binding",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true}), base=coverageReceipt();
  const manifestSha256="a".repeat(64);
  const selectedTest="checks/test_maths.py";
  const coverage=base.requirementCoverage;
  const requirements=coverage.requirements.map((row,index)=>index===1?
    {...row,status:"linked_selected_suite",attemptSlot:2}:row);
  const row={...base,criteria:["Keep totals. [selected-test:checks.test_maths.py]","Reject extra keys."],
    attempts:[{...base.attempts[0],manifest_sha256:manifestSha256}],
    scope:{manifest:{test:{path:selectedTest}},manifestSha256},
    requirementCoverage:{...coverage,requirements},
  };
  assert.equal(mounted.show(row),true);
  assert.match(page.body.innerHTML,/Goal · Not separately tested/);
  assert.match(page.body.innerHTML,/Keep totals\..*Not separately tested · Selected suite linked/);
  assert.match(page.body.innerHTML,/Reject extra keys\.<span[^>]+> · Not separately tested<\/span>/);
  assert.match(page.body.innerHTML,/Reviewed candidate suite · Candidate 2 · Isolated unittest · 2 cases · Passed/);
  assert.doesNotMatch(page.body.innerHTML.split("Shareable receipt")[1],/requirementCoverage|Selected suite linked/);

  const root={...row,criteria:["Keep totals. [selected-test:test_maths.py]",row.criteria[1]],
    scope:{manifest:{test:{path:"test_maths.py"}},manifestSha256}};
  assert.equal(mounted.show(root),true);
  assert.match(page.body.innerHTML,/Selected suite linked/);
  const corrupt=[
    ...["checks/test_maths.py","test_maths.py","Checks.test_maths.py","checks.test_maths.py ",
      "checks..test_maths.py","checks.test_maths.py] [selected-test:checks.test_maths.py"].map(ref=>
      ({...row,criteria:["Keep totals. [selected-test:"+ref+"]",row.criteria[1]]})),
    {...row,criteria:["Bad.[selected-test:x.py] [selected-test:checks.test_maths.py]",row.criteria[1]]},
    {...row,criteria:["Bad.  [selected-test:checks.test_maths.py]",row.criteria[1]]},
    {...row,scope:{manifest:{test:{path:"checks.test_maths.py"}},manifestSha256}},
    {...row,requirementCoverage:{...row.requirementCoverage,
      requirements:[requirements[0],{...requirements[1],attemptSlot:1},requirements[2]]}},
    {...row,scope:{...row.scope,manifestSha256:"b".repeat(64)}},
    {...row,criteria:["Keep totals. [selected-test:wrong.py]",row.criteria[1]]},
    {...row,criteria:["Keep totals. [selected-test:wrong.py] [selected-test:"+selectedTest+"]",row.criteria[1]]},
    {...row,attempts:[{...row.attempts[0],finished_ms:1008}]},
  ];
  for(const broken of corrupt){
    assert.equal(mounted.show(broken),true);
    assert.equal((page.body.innerHTML.match(/Not separately tested/g)||[]).length,3);
    assert.doesNotMatch(page.body.innerHTML,/Selected suite linked/);
  }
});

test("optional owner coverage tolerates old receipts and rejects a wrong requirement mapping",()=>{
  let owner=true;
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>owner}), row=coverageReceipt();
  const legacy={...row};
  delete legacy.requirementCoverage;
  assert.equal(mounted.show(legacy),true);
  assert.match(page.body.innerHTML,/Reject contradictory updates/);
  assert.doesNotMatch(page.body.innerHTML,/Not separately tested|Reviewed candidate suite/);

  const evidence=row.requirementCoverage;
  const invalidRows=[{...evidence,requirements:evidence.requirements.slice(0,2)},
    {...evidence,requirements:[evidence.requirements[0],evidence.requirements[1],evidence.requirements[1]]},
    {...evidence,requirements:[{source:"goal",status:"passed"},...evidence.requirements.slice(1)]}];
  for(const invalid of invalidRows){
    assert.equal(mounted.show({...row,requirementCoverage:invalid}),true);
    assert.doesNotMatch(page.body.innerHTML,/Not separately tested|Reviewed candidate suite/);
  }
  owner=false;
  assert.equal(mounted.show(row),false);
  assert.equal(page.body.innerHTML,"");
});

test("goal-only receipts and unmatched, absent or syntax-only candidate checks do not claim suite evidence",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true}), row=coverageReceipt();
  const evidence=row.requirementCoverage;
  for(const check of [null,{...evidence.reviewedCandidateCheck,attemptSlot:1},
    {...evidence.reviewedCandidateCheck,count:3},{...evidence.reviewedCandidateCheck,observedAtMs:1010},
    {...evidence.reviewedCandidateCheck,kind:"syntax",count:0}]){
    assert.equal(mounted.show({...row,criteria:[],requirementCoverage:{
      requirements:[evidence.requirements[0]],reviewedCandidateCheck:check,
    }}),true);
    assert.match(page.body.innerHTML,/Goal · Not separately tested/);
    assert.doesNotMatch(page.body.innerHTML,/Reviewed candidate suite/);
  }
});

test("running owner receipt distinguishes writing from testing and keeps the phase private",()=>{
  const page=surface(), mounted=view.mount(page.root,{isOwner:()=>true});
  const running={
    ...receipt(),state:"running",candidate:null,publication:{state:"none"},check:{kind:"none"},
    attempts:[{slot:2,status:"claimed",check_kind:"isolated_unittest",case_count:null}],
    events:[{seq:11,code:"attempt_claimed",atMs:1009}],
  };
  assert.equal(mounted.show(running),true);
  assert.equal(page.status.textContent,"Repair in progress");
  assert.match(page.body.innerHTML,/Attempt started/);
  assert.doesNotMatch(page.body.innerHTML,/Trial started|Isolated unittest/);
  assert.equal(mounted.show({...running,activePhase:"drafting"}),true);
  assert.equal(page.status.textContent,"Writing a candidate");
  assert.match(page.body.innerHTML,/Candidate 2 · Writing/);
  assert.doesNotMatch(page.body.innerHTML,/Trial started|Isolated unittest/);
  const checking={...running,activePhase:"checking_candidate"};
  assert.equal(mounted.show(checking),true);
  assert.equal(page.status.textContent,"Checking candidates");
  assert.match(page.body.innerHTML,/Candidate 2 · Isolated unittest · Trial started/);
  assert.equal(Object.hasOwn(view.summary(checking),"activePhase"),false);
  const stopped=changed(checking,"stopped",{state:"none"},"stopped");
  assert.equal(mounted.show({...stopped,attempts:[{...running.attempts[0],status:"cancelled"}]}),true);
  assert.equal(page.status.textContent,"Stopped");
  assert.doesNotMatch(page.body.innerHTML,/Trial started/);
});

test("after a dispute only an authoritative equal or newer refresh restores controls",async()=>{
  const review=receipt();
  const applying=changed(review,"applying",{state:"pending_readback"},"approval_recorded");
  const claimed=changed(applying,"applying",applying.publication,"save_claimed");
  const saved=changed(claimed,"applied",{state:"applied",readback:"verified",
    method:"initial_readback",observedAtMs:1040},"publication_verified");
  const stopped=changed(claimed,"stopped",{state:"confirmed_no_write"},"publication_no_write");
  for(const [first,fresh] of [[saved,saved],[applying,stopped],[applying,saved]]){
    const page=surface(),copies=[],updates=[];
    const mounted=view.mount(page.root,{isOwner:()=>true,copySummary:async x=>copies.push(JSON.parse(x)),
      onPageReceipt:row=>updates.push(row),
      readPage:async()=>({...review,revision:first.revision,hasMore:true,events:review.events.slice(3)})});
    assert.ok(mounted.show({...first,events:first.events.slice(0,3),nextCursor:3,hasMore:true}));
    await page.click("more");
    assert.deepEqual(updates,[null]);
    assert.equal(mounted.show(review),false);
    assert.equal(mounted.show({...review,revision:first.revision,hasMore:true}),false);
    assert.equal(mounted.show({...fresh,events:fresh.events.slice(3)}),false);
    await page.click("copy");
    assert.equal(copies.length,0);
    assert.equal(page.body.innerHTML,"");
    assert.ok(mounted.show(fresh));
    await page.click("copy");
    assert.equal(copies[0].revision,fresh.revision);
    assert.equal(page.body.innerHTML.includes("Saved bytes verified"),fresh===saved);
    if(fresh===stopped)assert.match(page.body.innerHTML,/Save stopped before writing/);
  }
});
