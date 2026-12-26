"use strict";
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'web/assistant-profiles.js'),'utf8');
const first={id:'a'.repeat(64),name:'notes.md'},second={id:'b'.repeat(64),name:'sample.txt'};
const empty={project:'owner',memory:true,memoryRevision:0,revision:0,saved:false,active:false,
  kind:null,references:[],choices:[first,second],limited:false};
const active={...empty,kind:'tutor',revision:1,saved:true,active:true,references:[{...first,current:true}]};

function fixture(){
  const nodes={},calls=[],replies=[],signals=[];
  function node(id){
    return nodes[id]={
      value:'',textContent:'',disabled:false,
      set innerHTML(html){
        this.html=html;
        for(const [,child] of html.matchAll(/\bid="([^"]+)"/g))node(child);
      },
      get innerHTML(){return this.html},
      contains(t){return t.inside},
      replaceChildren(){this.cleared=true}
    };
  }
  const root=node('assistantProfilesPanel');
  const env={
    ticket:'private',view:'memory',mode:'chat',due:0,files:[],option:'',branchDraft:null,AbortController,
    chatLinks:{ids:()=>[]},pcFiles:{hasGrant:false,request:()=>({targets:[]})},
    data:{pc:true,offline:false,draftScope:'draft-scope',workspace:{project:'owner',version:0,memory:true,memoryRevision:0}},
    $:id=>nodes[id],esc:t=>String(t??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
    btn:(op,msg)=>'<button data-do="'+op+'">'+msg+'</button>',
    api:async(name,body,file,signal)=>{
      assert.equal(name,'assistant_profiles');
      assert.equal(file,null);
      calls.push(structuredClone(body));signals.push(signal);
      const next=replies.shift();
      if(!next||next instanceof Error)throw next||Error('Unexpected request');
      return next;
    }
  };
  const ui=vm.runInNewContext(source+'\nsetupAssistantProfiles()',env);
  const mount=(value=empty)=>{replies.push(value);return ui.mount()};
  const click=(profile,id='')=>root.onclick({target:{closest:()=>({inside:true,dataset:{profile,id}})}});
  const set=(name,value)=>{nodes[name].value=value;nodes[name].onchange()};
  const send=(fields={})=>structuredClone(ui.request({mode:'chat',...fields}));
  return {ui,env,nodes,root,calls,replies,signals,mount,click,set,send};
}

test('Memory picker requires a signed-in PC and a current project',async()=>{
  const {ui,env,calls}=fixture();
  env.ticket='';await ui.mount();
  env.ticket='x';env.data.pc=false;await ui.mount();
  env.data.pc=true;env.data.workspace.project='legacy';await ui.mount();
  env.data.workspace.project='owner';env.view='new';await ui.mount();
  assert.deepEqual(calls,[]);
  assert.equal(ui.badge(),'');
});

test('Only the selected profile and two distinct opaque IDs are sent, never custom instructions',async()=>{
  const {mount,nodes,calls,click,replies,set,root}=fixture();
  await mount();
  assert.match(root.innerHTML,/role="alert"/);
  assert.match(nodes.apEditor.innerHTML,/Tutor.*Analyst.*Writer.*Builder/);
  assert.equal(nodes.apSave.disabled,true);
  set('apKind','tutor');
  assert.match(nodes.apHelp.textContent,/hints before/);
  set('apOne',first.id);
  set('apTwo',first.id);
  assert.match(nodes.apWarning.textContent,/different/);
  await click('save');
  assert.equal(calls.length,1);
  set('apTwo',second.id);
  replies.push({...active,references:[{...first,current:true},{...second,current:true}]});
  await click('save');
  assert.deepEqual(calls[1],{op:'save',revision:0,memoryRevision:0,kind:'tutor',references:[first.id,second.id]});
  assert.equal(nodes.apState.textContent,'Tutor active');
  set('apKind','writer');
  assert.equal(nodes.apOne.value,'');
  assert.equal(nodes.apTwo.value,'');
  set('apOne','../file.txt');
  await click('save');
  set('apKind','invented');
  await click('save');
  assert.equal(calls.length,2);
});

test('A stale link must be replaced or unlinked and clear has a fresh revision',async()=>{
  const {mount,nodes,click,replies,calls,env}=fixture();
  await mount({...active,choices:[],references:[{...first,current:false}]});
  assert.equal(nodes.apSave.disabled,true);
  assert.match(nodes.apEditor.innerHTML,/Changed or missing/);
  await click('unlink',second.id);
  assert.equal(calls.length,1);
  replies.push({...active,revision:2,references:[]});
  await click('unlink',first.id);
  assert.deepEqual(calls.at(-1),{op:'unlink',id:first.id,revision:1,memoryRevision:0});
  assert.equal(env.data.assistantProfile.count,0);
  replies.push({...empty,revision:3});
  await click('clear');
  assert.deepEqual(calls.at(-1),{op:'clear',revision:2,memoryRevision:0});
  assert.equal(env.data.assistantProfile,null);
});

test('Memory off hides references, forbids activation and lets a saved profile be revoked',async()=>{
  const {env,nodes,mount,click,replies,calls}=fixture();
  Object.assign(env.data.workspace,{memory:false,memoryRevision:1});
  const off={...empty,memory:false,memoryRevision:1,choices:[],revision:2,saved:true};
  await mount(off);
  assert.doesNotMatch(nodes.apEditor.innerHTML,/notes\.md|apSave|apKind/);
  await click('save');
  replies.push({...off,revision:3,saved:false});
  await click('clear');
  assert.deepEqual(calls,[{op:'get'},{op:'clear',revision:2,memoryRevision:1}]);
});

test('Only a displayed revision accompanies Chat, independently of reply style',async()=>{
  const {mount,env,ui,send}=fixture();
  await mount(active);
  ui.cleanup();env.view='new';
  assert.deepEqual(send(),{});
  assert.match(ui.badge(),/Tutor · 1 reference/);
  assert.deepEqual(send({ignoreStyle:true}),{assistantProfile:{kind:'tutor',revision:1,memoryRevision:0}});
  for(const fields of [{mode:'agent'},{due:2},{draft:'temporary'},{branch:{}},{option:'x'},
    {files:['data.txt']},{targets:[{}]},{links:['other']}])assert.deepEqual(send(fields),{});
  env.data.assistantProfile.revision=2;
  assert.throws(()=>send(),/changed/);
  ui.badge();
  env.data.workspace.project='space-'+'a'.repeat(24);
  assert.throws(()=>send(),/changed/);
  env.data.workspace.memory=false;
  assert.equal(ui.badge(),'');
  assert.deepEqual(send(),{});
});

test('Other modes, grants, future jobs, files and branch history hide the profile badge',async()=>{
  const {mount,env,ui,send}=fixture();
  await mount(active);
  ui.cleanup();env.view='chat';
  for(const fields of [{view:'memory'},{mode:'agent'},{mode:'desktop'},{mode:'xlsx'},{due:20},{branchDraft:{}},
    {option:'work'},{files:['image.png']},{chatLinks:{ids:()=>['abc']}},{pcFiles:{hasGrant:true}},
    {pcFiles:{request:()=>({targets:[{path:'file'}]})}}]){
    const before={...env};
    Object.assign(env,fields);
    assert.equal(ui.badge(),'');
    assert.deepEqual(send(),{});
    Object.assign(env,before);
  }
});

test('Navigation and project changes abort pending work and prevent late writes to the current view',async()=>{
  for(const change of [e=>e.view='new',e=>e.ticket='',e=>e.data.workspace.version++,e=>e.data.workspace.memory=false]){
    const {mount,env,ui,signals,root}=fixture();
    let resolve;
    const pending=mount(new Promise(done=>{resolve=done}));
    change(env);
    if(env.view==='new')ui.cleanup();
    resolve(active);
    await pending;
    assert.equal(signals[0].aborted,true);
    assert.equal(root.cleared,true);
    assert.equal(env.data.assistantProfile,undefined);
  }
});

test('Untrusted names are text, failed writes can refresh and other project responses are rejected',async()=>{
  const {env,nodes,mount,click,replies}=fixture();
  const name='<img src=x onerror=evil>';
  await mount({...active,references:[{...first,name,current:true}],choices:[{...first,name}]});
  assert.match(nodes.apEditor.innerHTML,/&lt;img/);
  assert.doesNotMatch(nodes.apEditor.innerHTML,/<img/);
  replies.push(new Error('The source changed.'));
  await click('clear');
  assert.match(nodes.apError.textContent,/source changed/);
  assert.equal(nodes.apEditor.disabled,false);
  replies.push({...empty,project:'space-'+'c'.repeat(24)});
  await click('get');
  assert.match(nodes.apError.textContent,/confirm/);
  assert.equal(env.data.assistantProfile.kind,'tutor');
  replies.push(empty);
  await click('get');
  assert.equal(nodes.apError.textContent,'');
  assert.equal(env.data.assistantProfile,null);
});
