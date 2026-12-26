"use strict";
const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm');
const src=require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'web/code-check.js'),'utf8');
const data={pc:true,workspace:{project:'owner',version:1},draftScope:'first'};
const selection={name:'print.csv',sha256:'a'.repeat(64),unit:'g',selections:[{sheet:'CSV',range:'A1:C4'}],differences:[12,66,12]};
const good={result:'90',empty:'0',expected:'90',count:3,sha256:selection.sha256};
function fixture(reply=good){
  const nodes={},calls=[];
  const env={view:'analysis',ticket:'one',data:structuredClone(data),AbortController,esc:String,
    $:id=>nodes[id]??=( {textContent:'',value:'',focus(){}} ),
    popup(title,body,id){env.liveDialog=id},
    api(route,body,file,signal){calls.push({route,body:structuredClone(body),signal});return reply}
  };
  const ui=vm.runInNewContext(src+'\nsetupCodeCheck()',env);
  ui.open(selection);
  nodes.codeInput.value='sum(differences)';
  return {ui,calls,nodes,env};
}
test('code test sends only current selection and program and checks both results',async()=>{
  const {nodes,calls}=fixture();
  await nodes.codeRun.onclick();
  assert.match(nodes.codeOutcome.textContent,/Both examples match/);
  assert.match(nodes.codeOutcome.textContent,/3 rows returned 90/);
  assert.equal(calls[0].route,'analysis');
  assert.equal(calls[0].body.program,'sum(differences)');
  assert.equal('differences' in calls[0].body,false);
  nodes.codeInput.oninput();
  assert.equal(nodes.codeOutcome.textContent,'');
});
test('one mismatched result never receives a pass, including the empty control',async()=>{
  for(const bad of [{empty:'90'},{result:'75'},{expected:'49'},{sha256:'b'.repeat(64)},{count:9}]){
    const {nodes}=fixture({...good,...bad});
    await nodes.codeRun.onclick();
    assert.doesNotMatch(nodes.codeOutcome.textContent,/Both examples match/);
    assert.ok(nodes.msg.textContent||nodes.codeOutcome.textContent.includes('disagree'));
  }
});
test('Stop and close abort work and stale results cannot replace a project',async()=>{
  for(const action of ['stop','close','switch']){
    let finish;
    const {nodes,calls,ui,env}=fixture(new Promise(resolve=>finish=resolve));
    const request=nodes.codeRun.onclick();
    if(action==='stop')nodes.codeStop.onclick();
    if(action==='close')ui.cleanup();
    if(action==='switch')env.data.workspace.version++;
    finish(good);
    await request;
    if(action!=='switch')assert.equal(calls[0].signal.aborted,true);
    assert.doesNotMatch(nodes.codeOutcome.textContent,/Both examples match/);
  }
});
