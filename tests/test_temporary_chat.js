// Synthetic dialog and manually settled requests. Never open a real browser.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','temporary-chat.js'),'utf8');
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
  .replaceAll('"','&quot;').replaceAll("'",'&#39;');
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function fixture(){
  const events={},nodes={},calls=[],copies=[],alerts=[];
  const document={activeElement:null,body:{}};
  const listen=(event,action)=>{events[event]=action};
  const inaccessible=()=>assert.fail('Unexpected persistence or ordinary composer access');
  const env={AbortController,esc,document,window:{addEventListener:listen},ticket:'test',
    data:{pc:true,draftScope:'personal',offline:false,model:'local',workspace:{project:'owner',version:0}},
    navigator:{clipboard:{async writeText(text){copies.push(text)}}},
    liveDialog:'',notify:message=>alerts.push(message),$:id=>nodes[id],
    saveDraft:inaccessible,submit:inaccessible,preference:inaccessible,uploadFiles:inaccessible,
    popup(title,html,id){
      ui.cleanup();
      env.liveDialog=id;
      nodes.dialog.open=true;
      nodes.dialog.html=html;
      for(const [,key] of html.matchAll(/ id="(\w+)"/g)){
        nodes[key]={value:'',textContent:'',hidden:false,innerHTML:'',scrollHeight:60,
          classList:{toggle(){}},focus(){document.activeElement=this},
          replaceChildren(){this.innerHTML='';this.cleared=true},contains:b=>b.parent===nodes[key]};
      }
    },
    closePop(){
      ui.cleanup();
      nodes.dialog.open=false;
      env.liveDialog='';
    },
    api:(route,body,file,signal)=>new Promise((resolve,reject)=>{
      calls.push({route,body:structuredClone(body),file,signal,reject,
        finish:(answer='A useful answer.',extra={})=>resolve({project:body.project,version:body.version,
          answer,model:'loaded',elapsedMs:1250,...extra})});
    })
  };
  for(const property of ['indexedDB','localStorage','sessionStorage']){
    Object.defineProperty(env,property,{get:inaccessible});
    Object.defineProperty(env.window,property,{get:inaccessible});
  }
  nodes.dialog={open:false,addEventListener:listen};
  const ui=vm.runInNewContext(source+'\nsetupTemporaryChat()',env);
  function type(value){
    nodes.temporaryMessage.value=value;
    nodes.temporaryMessage.oninput();
  }
  function start(prompt){
    type(prompt);
    nodes.temporarySend.onclick();
    return calls.at(-1);
  }
  function copy(index){
    const button={parent:nodes.temporaryLog,dataset:{tempCopy:String(index)}};
    return nodes.temporaryLog.onclick({target:{closest:()=>button}});
  }
  return {ui,nodes,env,events,calls,copies,alerts,start,type,copy,document};
}

test('only a signed-in PC with current project metadata can open the private composer',()=>{
  const {env,ui,nodes,calls,document}=fixture();
  const original=structuredClone(env.data);
  for(const patch of [{pc:false},{workspace:null},{workspace:{project:'paired-test',version:0}},
      {workspace:{project:'owner',version:false}}]){
    env.data={...original,...patch};
    ui.open();
    assert.equal(nodes.dialog.open,false);
  }
  env.data=original;
  env.ticket='';
  ui.open();
  assert.equal(nodes.dialog.open,false);
  env.ticket='session';
  env.data.model='';
  assert.throws(()=>ui.open(),/Select a Chat model/);
  env.data.model='<svg onload="test">';
  ui.open();
  assert.match(nodes.dialog.html,/LM Studio may log/);
  assert.match(nodes.dialog.html,/autocomplete="off"/);
  assert.match(nodes.dialog.html,/spellcheck="false"/);
  assert.match(nodes.dialog.html,/&lt;svg/);
  assert.doesNotMatch(nodes.dialog.html,/<svg|data-do|id="prompt"|<form/);
  assert.equal(document.activeElement,nodes.temporaryMessage);
  assert.equal(nodes.temporarySend.disabled,true);
  assert.equal(calls.length,0);
});

test('each send is explicit, plain text stays inert and clipboard requires a click',async()=>{
  const {ui,nodes,env,calls,copies,start,copy}=fixture();
  ui.open();
  const original=structuredClone(env.data);
  const request=start('<img src="never">');
  assert.equal(request.route,'temporary_chat');
  assert.equal(request.file,null);
  assert.deepEqual(request.body,{project:'owner',version:0,prompt:'<img src="never">',turns:[]});
  assert.equal(nodes.temporaryMessage.readOnly,true);
  assert.equal(nodes.temporaryStop.hidden,false);
  nodes.temporarySend.onclick();
  ui.sync();
  assert.equal(calls.length,1);
  const answer='<button data-do="send">untrusted</button>';
  request.finish(answer);
  await tick();
  assert.match(nodes.temporaryLog.innerHTML,/&lt;img/);
  assert.match(nodes.temporaryLog.innerHTML,/&lt;button data-do=&quot;send/);
  assert.doesNotMatch(nodes.temporaryLog.innerHTML,/<img|<button data-do/);
  assert.deepEqual(copies,[]);
  await copy(0);
  assert.deepEqual(copies,[answer]);
  const next=start('Continue');
  assert.deepEqual(next.body.turns,[{prompt:request.body.prompt,answer}]);
  next.finish();
  await tick();
  assert.deepEqual(env.data,original);
  assert.equal(nodes.temporaryMessage.value,'');
  nodes.temporaryClear.onclick();
  assert.equal(nodes.temporaryLog.innerHTML,'');
  assert.deepEqual(start('Fresh').body.turns,[]);
  ui.cleanup();
});

test('normal Enter and IME never send, the deliberate shortcut works and drops cannot upload',async()=>{
  const {ui,nodes,type,calls}=fixture();
  ui.open();
  type('A line');
  const key=nodes.temporaryMessage.onkeydown;
  key({key:'Enter'});
  key({key:'Enter',ctrlKey:true,isComposing:true});
  key({key:'Enter',ctrlKey:true,repeat:true});
  let blocked=0,stopped=0;
  const event={preventDefault:()=>blocked++,stopPropagation:()=>stopped++};
  nodes.temporaryChat.onpaste({...event,clipboardData:{files:[]}});
  nodes.temporaryChat.onpaste({...event,clipboardData:{files:[{}]}});
  nodes.temporaryChat.ondrop(event);
  assert.deepEqual([blocked,stopped,calls.length],[2,3,0]);
  key({...event,key:'Enter',metaKey:true});
  assert.equal(calls.length,1);
  calls[0].finish();
  await tick();
  assert.equal(nodes.temporaryMessage.value,'');
});

test('keep at most eight whole recent pairs and 16,000 Unicode characters including the new question',async()=>{
  const {ui,nodes,start,calls}=fixture();
  ui.open();
  for(const invalid of [' ', 'a'.repeat(4001), '\u0000', '\ud800'])start(invalid);
  assert.equal(calls.length,0);
  for(let i=0;i<10;i++){
    const request=start('P'+i);
    assert.equal(request.body.turns.length,Math.min(8,i));
    if(i===9)assert.equal(request.body.turns[0].prompt,'P1');
    request.finish('A'+i);
    await tick();
  }
  assert.equal(nodes.temporaryNotice.hidden,false);
  assert.doesNotMatch(nodes.temporaryLog.innerHTML,/>P1</);
  nodes.temporaryClear.onclick();
  for(let i=0;i<2;i++){
    start('🌙'.repeat(2000)).finish(String(i).repeat(4000));
    await tick();
  }
  const exact=start('Z'.repeat(4000));
  assert.equal(exact.body.turns.length,2);
  exact.finish('X'.repeat(6000));
  await tick();
  const clipped=start('next');
  assert.equal(clipped.body.turns.length,1);
  assert.equal(clipped.body.turns[0].answer,'X'.repeat(6000));
  ui.cleanup();
});

test('Stop aborts the transport and preserves the unsent message, Clear also forgets it',async()=>{
  const {ui,nodes,start}=fixture();
  ui.open();
  const old=start('Keep this prompt');
  nodes.temporaryStop.onclick();
  assert.ok(old.signal.aborted);
  assert.equal(nodes.temporaryMessage.value,'Keep this prompt');
  const current=start('Replacement');
  old.finish('Late response');
  await tick();
  assert.equal(nodes.temporaryLog.innerHTML,'');
  assert.equal(nodes.temporaryStop.hidden,false);
  nodes.temporaryClear.onclick();
  assert.ok(current.signal.aborted);
  current.finish('Also late');
  await tick();
  assert.equal(nodes.temporaryLog.innerHTML,'');
  assert.equal(nodes.temporaryMessage.value,'');
});

test('closing, navigation, pagehide, sign-out and profile changes wipe and abort the old view',async()=>{
  for(const action of ['closePop','cancel','close','popstate','pagehide','signout','scope','model',
                       'offline','project','version','new dialog']){
    const {ui,nodes,env,events,start}=fixture();
    ui.open();
    start('Prior').finish();
    await tick();
    const oldInput=nodes.temporaryMessage,oldLog=nodes.temporaryLog;
    const request=start('Sensitive');
    if(action==='closePop')env.closePop();
    else if(action==='close'){nodes.dialog.open=false;events.close()}
    else if(events[action])events[action]();
    else if(action==='signout')env.ticket='';
    else if(action==='scope')env.data.draftScope='another';
    else if(action==='model')env.data.model='different';
    else if(action==='offline')env.data.offline=true;
    else if(action==='project')env.data.workspace.project='space-'+'a'.repeat(24);
    else if(action==='version')env.data.workspace.version=1;
    else env.popup('Settings','<p>Other dialog</p>','settings');
    ui.sync();
    assert.ok(request.signal.aborted,action);
    assert.equal(oldInput.value,'',action);
    assert.equal(oldLog.innerHTML,'',action);
    request.finish('Stale');
    await tick();
    assert.equal(oldLog.innerHTML,'',action);
    if(action==='new dialog')assert.equal(env.liveDialog,'settings');
  }
});

test('a late response after reopen cannot populate a new temporary conversation',async()=>{
  const {ui,env,nodes,events,start}=fixture();
  ui.open();
  const first=start('One');
  env.closePop();
  ui.open();
  events.close();
  const next=start('New');
  assert.deepEqual(next.body.turns,[]);
  next.finish('Newest');
  first.finish('Old');
  await tick();
  assert.match(nodes.temporaryLog.innerHTML,/Newest/);
  assert.doesNotMatch(nodes.temporaryLog.innerHTML,/Old/);
});

test('mismatched or malformed replies and transport errors are neither retained nor executed',async()=>{
  const {ui,nodes,start}=fixture();
  ui.open();
  for(const change of [{project:'different'},{version:1},{model:null},{elapsedMs:-1},
      {tools:[]},{answer:'<think>trace</think>'},{answer:'A'.repeat(6001)},{answer:[]}]){
    const request=start('Try');
    assert.deepEqual(request.body.turns,[]);
    request.finish('Ignore',change);
    await tick();
    assert.equal(nodes.temporaryLog.innerHTML,'');
    assert.equal(nodes.temporaryMessage.value,'Try');
  }
  start('Retry').reject(Error('PRIVATE REQUEST'));
  await tick();
  assert.doesNotMatch(nodes.temporaryStatus.textContent,/PRIVATE/);
  start('Retry').reject(Error('GPU work is paused.'));
  await tick();
  assert.match(nodes.temporaryStatus.textContent,/paused/);
  start('Retry').reject(Error('This project changed. Refresh Relay and try again.'));
  await tick();
  assert.equal(nodes.dialog.open,false);
  assert.equal(nodes.temporaryMessage.value,'');
});
