"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const vm=require("node:vm");

const source=readFileSync(join(__dirname,"..","web","project-handoff-entry.js"),"utf8");

function setup(){
  const calls=[],context={
    localRelay:true,ticket:"synthetic",liveDialog:"",
    data:{pc:true,offline:false,repositoryCoding:true,draftSession:"opaque",workspace:{project:"owner",version:0}},
    Blob,
    api:(...args)=>{calls.push(["api",...args]);return Promise.resolve({});},
    saveDownload:(...args)=>calls.push(["save",...args]),
    popup:(...args)=>{calls.push(["popup",...args]);context.liveDialog=args[2];},
    $:name=>({name}),
    ProjectHandoffView:{mount(root,options){calls.push(["mount",root]);context.options=options;
      return {dispose(){calls.push(["dispose"]);}}}},
  };
  const entry=vm.runInNewContext(source+"\nProjectHandoffEntry",context);
  return {entry,context,calls};
}

test("the actual app bridge mounts only in connected local Personal and disposes the panel",()=>{
  const {entry,context,calls}=setup();
  for(const update of [
    {localRelay:false},{ticket:""},{data:{pc:false}},
    {data:{...context.data,workspace:{project:"space-example",version:0}}},
    {data:{...context.data,offline:true}},
  ]){
    const prior=Object.fromEntries(Object.keys(update).map(key=>[key,context[key]]));
    Object.assign(context,update);
    assert.equal(entry.available(),false);
    entry.open();
    assert.deepEqual(calls,[]);
    Object.assign(context,prior);
  }
  assert.equal(entry.available(),true);
  entry.open();
  assert.deepEqual(calls.map(call=>call[0]),["popup","mount"]);
  assert.equal(calls[0][3],"projectHandoff");
  const read=context.options.getScope();
  assert.equal(read.actor,"opaque");
  assert.equal(read.version,0);
  context.liveDialog="different";
  assert.equal(context.options.getScope(),null);
  entry.close();
  assert.equal(calls.at(-1)[0],"dispose");
});

test("the bridge maps only explicit local handoff operations and the normal Blob download",async()=>{
  const {entry,context,calls}=setup();
  entry.open();
  const host=context.options, signal={};
  const file=new Blob(["{}"],{type:"application/json"});
  await host.previewGoal(file,{signal});
  await host.importGoal("preview",{signal});
  await host.createDraft({taskId:"task",repoAlias:"repo"},{signal});
  await host.previewResult("task",{signal});
  await host.exportResult("export",{signal});
  host.download({name:"relay-result-task.json",text:"{}"});
  const routed=calls.filter(item=>item[0]==="api");
  assert.deepEqual(routed.map(item=>item[1]),[
    "project-handoff/preview-goal","project-handoff/import-goal","project-handoff/create-draft",
    "project-handoff/preview-result","project-handoff/release-result",
  ]);
  assert.equal(routed[0][3],file);
  assert.ok(routed.every(item=>item[4]===signal));
  assert.equal(JSON.stringify(routed[2][2]),'{"taskId":"task","repoAlias":"repo"}');
  const save=calls.at(-1);
  assert.equal(save[1],"relay-result-task.json");
  assert.equal(await save[2].text(),"{}");
});

test("opening a handoff draft selects the coding form only if the Personal selection is unchanged",async()=>{
  const {entry,context,calls}=setup();
  context.connections={open:(...args)=>calls.push(["coding",...args])};
  context.navigate=async view=>{context.view=view;context.liveDialog="";};
  entry.open();
  const draft={taskId:"task-123",goal:"Synthetic goal"};
  await context.options.openDraft(draft);
  assert.deepEqual(calls.at(-1),["coding",true,draft]);
  const previous=calls.length;
  entry.open();
  context.navigate=async view=>{
    context.view=view;
    context.data.workspace={project:"space-example",version:1};
  };
  await context.options.openDraft(draft);
  assert.deepEqual(calls.slice(previous).map(call=>call[0]),["dispose","popup","mount"]);
});
