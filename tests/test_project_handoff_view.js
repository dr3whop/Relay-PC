"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const vm=require("node:vm");

const source=readFileSync(join(__dirname,"..","web","project-handoff.js"),"utf8");
const fixture=JSON.parse(readFileSync(join(__dirname,"fixtures","project-handoff-v1.fixture.json"),"utf8"));
const view=vm.runInNewContext(source+"\nProjectHandoffView",{AbortController});
const taskId=fixture.goal.taskId, previewId="b".repeat(32), exportId="e".repeat(32);
const privateBit="PRIVATE_CREDENTIAL_CANARY";
const owner={actor:"local-owner",project:"owner",version:1};

function preview(changes={}){
  return {previewId,alreadyImported:false,document:structuredClone(fixture.goal),...changes};
}
function result(name="verified"){
  return structuredClone(fixture.results[name]);
}
function pending(){
  let resolve;
  const promise=new Promise(done=>{resolve=done;});
  return {promise,resolve};
}

function surface(){
  const doc={activeElement:null}, handlers=new Map(), status={textContent:""};
  const picker={files:[],value:"",disabled:false,focus(){doc.activeElement=this;}};
  function panel(){
    let text="", items=[], heading;
    return {
      get innerHTML(){return text;},
      set innerHTML(value){
        if(items.includes(doc.activeElement) || doc.activeElement===heading)doc.activeElement=null;
        text=value;
        items=Array.from(value.matchAll(/<button[^>]+data-handoff-action="([^"]+)"/g),([,action])=>({
          dataset:{handoffAction:action},disabled:false,
          closest(){return this;},focus(){doc.activeElement=this;},
        }));
        heading=/data-handoff-(?:goal|result)-heading/.test(value)?{
          focus(){doc.activeElement=this;},kind:value.includes("data-handoff-goal-heading")?"goal":"result",
        }:null;
      },
      nodes:()=>items,
      querySelector(key){
        if(key.endsWith("-heading]"))return heading;
        return items.find(item=>key.includes('"'+item.dataset.handoffAction+'"'));
      },
    };
  }
  const goals=panel(), receipts=panel();
  let controlHtml="";
  const controls={
    get innerHTML(){return controlHtml;},
    set innerHTML(value){
      controlHtml=value;
      if(!value){
        goals.innerHTML="";
        receipts.innerHTML="";
        picker.files=[];
        if(doc.activeElement===picker)doc.activeElement=null;
      }
    },
    querySelector(key){
      return {"[data-handoff-file]":picker,"[data-handoff-goal]":goals,"[data-handoff-result]":receipts}[key];
    },
    querySelectorAll(){return [...goals.nodes(),...receipts.nodes()];},
    contains(node){return this.querySelectorAll().includes(node);},
  };
  const root={
    innerHTML:"",
    querySelector(key){return {"[data-handoff-controls]":controls,"[data-handoff-status]":status}[key];},
    addEventListener(name,listener){handlers.set(name,listener);},
    removeEventListener(name,listener){if(handlers.get(name)===listener)handlers.delete(name);},
  };
  const node=action=>controls.querySelectorAll().find(item=>item.dataset.handoffAction===action);
  const content=()=>[root.innerHTML,controls.innerHTML,goals.innerHTML,receipts.innerHTML].join("");
  return {
    doc,picker,root,status,goals,receipts,handlers,controls,node,content,
    choose(file){picker.files=Array.isArray(file)?file:[file];return handlers.get("change")?.({target:picker});},
    click(action){
      const target=node(action);
      if(target && !target.disabled)return handlers.get("click")?.({target});
    },
    // Native button activation as modeled by this DOM fixture.
    key(key){
      const target=doc.activeElement;
      if(controls.contains(target) && !target.disabled && (key==="Enter" || key===" "))
        return handlers.get("click")?.({target});
    },
  };
}

function setup(overrides={}){
  const page=surface(), calls={preview:[],import:[],result:[],export:[],save:[]};
  let scope=Object.hasOwn(overrides,"scope")?overrides.scope:{...owner};
  const panel=view.mount(page.root,{
    getScope:()=>scope,
    previewGoal:(file,opts)=>{calls.preview.push([file,opts]);return preview();},
    importGoal:(ref,opts)=>{calls.import.push([ref,opts]);return {taskId,replayed:false};},
    previewResult:(id,opts)=>{calls.result.push([id,opts]);return {exportId,result:result()};},
    exportResult:(ref,opts)=>{calls.export.push([ref,opts]);return result();},
    download:data=>calls.save.push(data),
    ...overrides,
  });
  return {page,panel,calls,setScope:value=>{scope=value;}};
}
const file={name:"review.json",size:321};

test("requires Personal ownership at opening and does not acquire it later",()=>{
  const f=setup({scope:null});
  assert.match(f.page.status.textContent,/signed-in Personal/);
  assert.doesNotMatch(f.page.content(),/type="file"|data-handoff-action/);
  f.setScope({...owner});
  f.page.choose(file);
  assert.equal(f.calls.preview.length,0);
  assert.doesNotMatch(f.page.content(),/type="file"|data-handoff-action/);
});

test("native file and button controls preview the exact goal before an explicit import",async()=>{
  const f=setup();
  assert.match(f.page.content(),/<label>.*<input type="file" accept=".json,application\/json"/);
  assert.match(f.page.content(),/role="status" aria-live="polite" aria-atomic="true"/);
  assert.equal(f.page.doc.activeElement,f.page.picker);
  await f.page.choose(file);
  const html=f.page.goals.innerHTML;
  assert.ok(html.includes(fixture.goal.goal));
  assert.match(html,/Repository label.*math-utils/);
  assert.match(html,/Choose its folder on the PC/);
  assert.match(html,/Acceptance criteria.*Both arguments contribute to the total/);
  assert.match(html,/<button type="button"[^>]+data-handoff-action="import">Import goal<\/button>/);
  assert.equal(f.page.doc.activeElement.kind,"goal");
  assert.equal(f.calls.import.length,0);
  assert.equal(f.calls.result.length,0);
  await f.page.click("import");
  assert.equal(f.calls.import.length,1);
  assert.equal(f.calls.import[0][0],previewId);
  assert.equal(f.page.status.textContent,"Goal imported for review.");
  assert.equal(f.page.doc.activeElement.kind,"goal");
  assert.equal(f.page.node("import"),undefined);
  assert.ok(f.page.node("preview-result"));
  assert.equal(f.calls.export.length,0);
  assert.doesNotMatch(f.page.content(),/grant|Run code|Send to Dot|<form/);
});

test("renders untrusted text as literal markup and omits unavailable actions",async()=>{
  const unsafeLooking={...fixture.goal,goal:'<img src=x onerror=alert(1)> Repair & verify'};
  const f=setup({previewGoal:()=>preview({document:unsafeLooking}),importGoal:undefined});
  await f.page.choose(file);
  assert.match(f.page.goals.innerHTML,/&lt;img src=x onerror=alert\(1\)&gt; Repair &amp; verify/);
  assert.doesNotMatch(f.page.goals.innerHTML,/<img|data-handoff-action="import"/);
});

test("duplicate preview and import race never offer another import",async()=>{
  const prior=setup({previewGoal:()=>preview({alreadyImported:true})});
  await prior.page.choose(file);
  assert.match(prior.page.status.textContent,/already imported/);
  assert.equal(prior.page.node("import"),undefined);
  assert.ok(prior.page.node("preview-result"));
  assert.equal(prior.calls.import.length,0);
  const racing=setup({importGoal:()=>({taskId,replayed:true})});
  await racing.page.choose(file);
  await racing.page.click("import");
  assert.match(racing.page.status.textContent,/already imported/);
  assert.equal(racing.page.node("import"),undefined);
});

test("rejects invalid file and provider data and uses safe conflict and stale messages",async()=>{
  const f=setup();
  await f.page.choose({...file,size:16385});
  await f.page.choose({...file,name:"archive.zip"});
  await f.page.choose([file,file]);
  assert.equal(f.calls.preview.length,0);
  assert.match(f.page.status.textContent,/16 KB/);
  for(const document of [
    {...fixture.goal,schemaVersion:2}, {...fixture.goal,grant:privateBit},
    {...fixture.goal,repoAlias:"C:\\Private"}, {...fixture.goal,goal:"Read /private"},
    {...fixture.goal,expiresAtMs:fixture.goal.issuedAtMs},
  ]){
    const invalid=setup({previewGoal:()=>preview({document})});
    await invalid.page.choose(file);
    assert.match(invalid.page.status.textContent,/invalid handoff format/);
    assert.equal(invalid.page.node("import"),undefined);
    assert.doesNotMatch(invalid.page.content(),new RegExp(privateBit));
  }
  for(const [code,pattern] of [
    ["task_conflict",/already belongs to a different goal/],
    ["expired_task",/has expired/], ["unsupported_schema",/schema is unsupported/],
    ["duplicate_key",/repeated field/], ["stale_preview",/Choose the file again/],
  ]){
    const denied=setup({previewGoal:()=>Promise.reject({code,message:privateBit})});
    await denied.page.choose(file);
    assert.match(denied.page.status.textContent,pattern);
    assert.doesNotMatch(denied.page.content()+denied.page.status.textContent,new RegExp(privateBit));
    assert.equal(denied.page.node("import"),undefined);
    assert.equal(denied.page.doc.activeElement,denied.page.picker);
  }
  const stale=setup({importGoal:async()=>{throw {code:"expired_task"};}});
  await stale.page.choose(file);
  await stale.page.click("import");
  assert.match(stale.page.status.textContent,/expired/);
  assert.equal(stale.page.node("import"),undefined);
  assert.equal(stale.page.doc.activeElement,stale.page.picker);
});

test("renders every typed status and requires separate approval for local download",async()=>{
  for(const [name,label] of [
    ["planned","Planned"],["attempted","Attempted"],["reviewed","Reviewed"],["blocked","Blocked"],["verified","Verified"],
  ]){
    const f=setup({taskId,previewResult:()=>({exportId,result:result(name)}),exportResult:()=>result(name)});
    await f.page.click("preview-result");
    const markup=f.page.receipts.innerHTML;
    assert.match(markup,new RegExp("<dt>Status</dt><dd>"+label+"</dd>"));
    assert.match(markup,/Next task/);
    assert.equal(f.page.doc.activeElement.kind,"result");
    assert.equal(f.calls.export.length,0);
    assert.equal(f.calls.save.length,0);
    assert.match(markup,/Approve and download result/);
    await f.page.click("download");
    assert.equal(f.calls.save.length,1);
    assert.deepEqual(JSON.parse(f.calls.save[0].text),result(name));
    assert.equal(f.calls.save[0].name,"relay-result-"+taskId+".json");
    assert.equal(f.page.status.textContent,"Result downloaded.");
    assert.equal(f.page.node("download"),undefined);
  }
  const f=setup({taskId});
  await f.page.click("preview-result");
  assert.match(f.page.receipts.innerHTML,/Isolated unittest · 2 cases · Passed/);
  assert.match(f.page.receipts.innerHTML,/Initial readback/);
  assert.match(f.page.receipts.innerHTML,/<time datetime=/);
  await f.page.click("download");
  assert.equal(f.calls.export[0][0],exportId);
});

test("rejects private result fields, contradictory claims, and a result that changes before export",async()=>{
  const verified=result();
  for(const invalid of [
    {...verified,taskId:"task-00000000000040008000000000000009"},
    {...verified,scope:privateBit},
    {...verified,evidence:{...verified.evidence,check:{...verified.evidence.check,raw:privateBit}}},
    {...verified,evidence:{...verified.evidence,publication:{state:"applied"}}},
    {...result("reviewed"),status:"verified"},
  ]){
    const f=setup({taskId,previewResult:()=>({exportId,result:invalid})});
    await f.page.click("preview-result");
    assert.match(f.page.status.textContent,/invalid format/);
    assert.equal(f.page.node("download"),undefined);
    assert.doesNotMatch(f.page.content(),new RegExp(privateBit));
  }
  const f=setup({taskId,exportResult:()=>result("blocked")});
  await f.page.click("preview-result");
  await f.page.click("download");
  assert.equal(f.calls.save.length,0);
  assert.equal(f.page.node("download"),undefined);
  assert.match(f.page.status.textContent,/result changed/);
});

test("changing selection aborts and discards the old preview",async()=>{
  const delayed=pending(), calls=[];
  const f=setup({previewGoal:(item,{signal})=>{
    calls.push(signal);
    return item.name==="old.json"?delayed.promise:preview({document:{...fixture.goal,goal:"Current goal."}});
  }});
  const old=f.page.choose({...file,name:"old.json"});
  await f.page.choose({...file,name:"new.json"});
  assert.equal(calls[0].aborted,true);
  assert.match(f.page.goals.innerHTML,/Current goal/);
  delayed.resolve(preview());
  await old;
  assert.match(f.page.goals.innerHTML,/Current goal/);
  assert.doesNotMatch(f.page.goals.innerHTML,/Repair the addition function/);
});

test("revoked scope clears import or export state and cannot be resurrected",async()=>{
  const accept=pending();
  let importSignal;
  const f=setup({importGoal:(ref,{signal})=>{importSignal=signal;return accept.promise;}});
  await f.page.choose(file);
  const saving=f.page.click("import");
  f.setScope(null);
  f.panel.invalidate();
  assert.equal(importSignal.aborted,true);
  f.setScope({...owner});
  accept.resolve({taskId,replayed:false});
  await saving;
  assert.doesNotMatch(f.page.content(),/Goal preview|type="file"|Preview result/);
  f.panel.dispose();
  assert.equal(f.page.handlers.size,0);

  const releasing=pending();
  const download=setup({taskId,exportResult:()=>releasing.promise});
  await download.page.click("preview-result");
  const approval=download.page.click("download");
  download.setScope({...owner,version:2});
  releasing.resolve(result());
  await approval;
  assert.equal(download.calls.save.length,0);
  assert.doesNotMatch(download.page.content(),/Result preview|type="file"|Approve and download/);
  download.setScope({...owner});
  await download.page.click("preview-result");
  assert.equal(download.calls.result.length,1);
  assert.match(download.page.status.textContent,/signed-in Personal/);
});
test("keyboard activation follows distinct import, preview and download controls",async()=>{
  const f=setup();
  await f.page.choose(file);
  assert.equal(f.page.doc.activeElement.kind,"goal");
  assert.match(f.page.goals.innerHTML,/<h3 tabindex="-1" data-handoff-goal-heading>/);
  f.page.node("import").focus();
  await f.page.key(" ");
  assert.equal(f.calls.import.length,1);
  assert.equal(f.calls.result.length,0);
  f.page.node("preview-result").focus();
  await f.page.key("Enter");
  assert.equal(f.page.doc.activeElement.kind,"result");
  assert.match(f.page.receipts.innerHTML,/<h4 tabindex="-1" data-handoff-result-heading>/);
  assert.equal(f.calls.export.length,0);
  f.page.node("download").focus();
  await f.page.key("Enter");
  assert.equal(f.calls.export.length,1);
  assert.equal(f.calls.save.length,1);
  assert.equal(f.page.doc.activeElement.kind,"result");
});

test("host authorization failure clears all content even before the scope snapshot changes",async()=>{
  const f=setup({previewResult:()=>Promise.reject({code:"unavailable",message:privateBit})});
  await f.page.choose(file);
  await f.page.click("import");
  assert.match(f.page.goals.innerHTML,/Acceptance criteria/);
  await f.page.click("preview-result");
  assert.match(f.page.status.textContent,/signed-in Personal/);
  assert.doesNotMatch(f.page.content(),/Goal preview|Acceptance criteria|type="file"/);
  f.setScope({...owner});
  await f.page.choose(file);
  assert.equal(f.calls.preview.length,1);
  assert.doesNotMatch(f.page.content(),/Goal preview|type="file"/);
});

test("import offers a separately confirmed draft and sends the reviewed label only",async()=>{
  const drafts=[];
  const f=setup({createDraft:(data,{signal})=>{
    drafts.push({data:{...data},signal});
    return {taskId,goalId:"d".repeat(32),replayed:false};
  }});
  await f.page.choose(file);
  assert.equal(f.page.node("create-draft"),undefined);
  await f.page.click("import");
  assert.equal(drafts.length,0);
  assert.ok(f.page.node("create-draft"));
  await f.page.click("create-draft");
  assert.deepEqual(drafts[0].data,{taskId,repoAlias:"math-utils"});
  assert.equal(drafts.length,1);
  assert.equal(f.page.node("create-draft"),undefined);
  assert.equal(f.page.status.textContent,"Journal draft created for review.");
  assert.equal(f.calls.result.length,0);
  assert.equal(f.calls.save.length,0);
});
