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
