// Isolated Settings panel and an in-memory API. No browser or user data.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','reply-style.js'),'utf8');
const base={profile:'default',length:'auto',tone:'auto',style:'auto',version:0,canRestore:false};
const maker={profile:'maker',length:'brief',tone:'friendly',style:'steps',version:1,canRestore:true};

function fixture(settings=base){
  const calls=[],changes=[],nodes={};
  nodes.replyPanel={
    set innerHTML(markup){
      this.markup=markup;
      for(const [,id,rest] of markup.matchAll(/<\w+[^>]* id="(\w+)"([^>]*)>/g)){
        if(nodes[id])nodes[id].isConnected=false;
        nodes[id]={isConnected:true,textContent:'',hidden:rest.includes('hidden'),disabled:rest.includes('disabled')};
      }
    }
  };
  const context={
    ticket:'owner-session',data:{pc:true,draftScope:'workspace',replyStyle:{...settings}},
    liveDialog:'settings',$:id=>nodes[id],
    api:(route,request)=>new Promise((resolve,reject)=>calls.push({route,request:structuredClone(request),resolve,reject})),
    onChange:values=>{changes.push(structuredClone(values));context.data.replyStyle=values}
  };
  const {mount}=vm.runInNewContext(source+'\nsetupReplyStyle({onChange})',context);
  function choose(id,value){nodes[id].value=value;nodes[id].onchange()}
  return {context,nodes,calls,changes,mount,choose};
}

test('native labelled controls and a local example preview all options without a write',()=>{
  const {nodes,mount,calls,changes,choose}=fixture();
  mount();
  assert.match(nodes.replyPanel.markup,/<summary>Reply style<\/summary>/);
  assert.equal(nodes.replyPanel.markup.match(/<label>[^<]+<select/g).length,4);
  assert.match(nodes.replyPanel.markup,/role="status"/);
  assert.equal(nodes.replySave.disabled,true);
  assert.equal(nodes.replyRestore.disabled,true);
  assert.match(nodes.replyExample.textContent,/items per box/);
  choose('replyProfile','study');choose('replyTone','formal');
  assert.match(nodes.replyExample.textContent,/Allocate 30 minutes per topic/);
  choose('replyProfile','home');choose('replyTone','direct');choose('replyLength','detailed');
  choose('replyFormat','bullets');
  assert.match(nodes.replyExample.textContent,/^• Use 30 cm per strip\.\n• /);
  assert.match(nodes.replyExample.textContent,/60 cm/);
  choose('replyFormat','paragraphs');
  assert.match(nodes.replyExample.textContent,/\n\n/);
  choose('replyFormat','steps');choose('replyLength','brief');
  assert.equal(nodes.replyExample.textContent,'1. Use 30 cm per strip.');
  assert.equal(nodes.replySave.disabled,false);
  assert.equal(calls.length+changes.length,0);
});

test('save sends only fixed choices and displayed version and rejects duplicate clicks while pending',async()=>{
  const {context,nodes,mount,calls,changes,choose}=fixture({...base,model:'secret',notes:'private'});
  mount();
  choose('replyProfile','maker');choose('replyLength','brief');
  choose('replyTone','friendly');choose('replyFormat','steps');
  const saving=nodes.replySave.onclick();
  await nodes.replySave.onclick();await nodes.replyReset.onclick();
  assert.equal(calls.length,1);
  assert.equal(calls[0].route,'reply_style');
  assert.deepEqual(calls[0].request,{op:'save',version:0,profile:'maker',length:'brief',tone:'friendly',style:'steps'});
  assert.equal(changes.length,0);
  assert.equal(nodes.replyProfile.disabled,true);
  calls[0].resolve({...maker,model:'do not use',notes:'private'});await saving;
  assert.deepEqual(changes,[maker]);
  assert.equal(context.data.replyStyle.version,1);
  assert.equal(nodes.replyProfile.disabled,false);
  assert.equal(nodes.replySave.disabled,true);
  assert.equal(nodes.replyRestore.disabled,false);
  assert.match(nodes.replyStatus.textContent,/saved/);
});

test('reset and one-step restore submit the latest acknowledged revision',async()=>{
  const {nodes,mount,calls,changes}=fixture(maker);
  mount();
  const reset=nodes.replyReset.onclick();
  assert.deepEqual(calls[0].request,{op:'reset',version:1});
  const cleared={...base,version:2,canRestore:true};
  calls[0].resolve(cleared);await reset;
  assert.equal(nodes.replyProfile.value,'default');
  const restore=nodes.replyRestore.onclick();
  assert.deepEqual(calls[1].request,{op:'restore',version:2});
  const restored={...maker,version:3,canRestore:false};
  calls[1].resolve(restored);await restore;
  assert.equal(nodes.replyProfile.value,'maker');
  assert.equal(nodes.replyRestore.disabled,true);
  await nodes.replyRestore.onclick();
  assert.equal(calls.length,2);
  assert.deepEqual(changes,[cleared,restored]);
});

test('version errors preserve unsaved controls until the owner chooses reload',async()=>{
  const {nodes,mount,calls,changes,choose}=fixture();
  mount();choose('replyTone','formal');
  const saving=nodes.replySave.onclick();
  calls[0].reject(Error('Reply settings changed.'));await saving;
  assert.equal(nodes.replyTone.value,'formal');
  assert.equal(nodes.replyReload.hidden,false);
  assert.match(nodes.replyStatus.textContent,/changed/);
  assert.equal(calls.length,1);
  assert.equal(changes.length,0);
  const loading=nodes.replyReload.onclick();
  assert.deepEqual(calls[1].request,{op:'get'});
  calls[1].resolve(maker);await loading;
  assert.equal(nodes.replyTone.value,'friendly');
  assert.equal(nodes.replyReload.hidden,true);
  assert.deepEqual(changes,[maker]);
});

test('stale Settings or session cannot publish a response or trigger another operation',async()=>{
  for(const change of [
    f=>f.context.ticket='different',f=>f.context.data=null,f=>f.context.data.pc=false,
    f=>f.context.data.draftScope='another',f=>f.context.liveDialog='steer',f=>f.mount(),
    f=>f.nodes.replyPanel={}
  ]){
    const f=fixture();
    f.mount();
    const reset=f.nodes.replyReset,run=reset.onclick();
    change(f);
    f.calls[0].resolve(maker);await run;
    await reset.onclick();
    assert.equal(f.changes.length,0);
    assert.equal(f.calls.length,1);
  }
});

test('ineligible panels never mount and invalid choices cannot reach the API or the preview',async()=>{
  for(const patch of [{ticket:''},{data:{pc:false,replyStyle:maker}},{liveDialog:'other'}]){
    const f=fixture();
    Object.assign(f.context,patch);f.mount();
    assert.equal(f.nodes.replyPanel.markup,undefined);
    assert.equal(f.calls.length,0);
  }
  const invalid=fixture({...base,profile:'<img src="file">'});
  invalid.mount();
  assert.equal(invalid.nodes.replyPanel.markup,undefined);
  assert.doesNotMatch(invalid.nodes.replyPanel.textContent,/img/);
  const {nodes,mount,calls,choose}=fixture();
  mount();choose('replyTone','grant access');await nodes.replySave.onclick();
  assert.equal(calls.length,0);
  assert.doesNotMatch(nodes.replyExample.textContent,/grant/);
});

test('obsolete or malformed responses cannot replace the last valid owner settings',async()=>{
  for(const bad of [{...maker,version:0},{...maker,style:'injected'},null]){
    const {context,nodes,mount,calls,changes}=fixture(maker);
    mount();
    const reset=nodes.replyReset.onclick();
    calls[0].resolve(bad);await reset;
    assert.equal(changes.length,0);
    assert.deepEqual(context.data.replyStyle,maker);
    assert.equal(nodes.replyReload.hidden,false);
  }
  const {context,nodes,mount,calls,changes}=fixture();
  mount();
  const reset=nodes.replyReset.onclick();
  context.data.replyStyle={...maker,version:4};
  calls[0].resolve(maker);await reset;
  assert.equal(changes.length,0);
  assert.equal(context.data.replyStyle.version,4);
});
