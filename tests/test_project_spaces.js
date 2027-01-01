// Synthetic owner and phone states. No real notes, storage, API or browser.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(join(__dirname, '..', 'web','project-spaces.js'),'utf8');
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
  .replaceAll('"','&quot;').replaceAll("'",'&#39;');
const named='space-'+'a'.repeat(24);
function fixture(){
  const workspace={project:'owner',version:0,memory:true,memoryRevision:3,
    spaces:[{id:'owner',name:'Personal'},{id:named,name:'Workshop'}]};
  const note={id:'c'.repeat(24),revision:5,value:'Use metric.'};
  const calls=[],nodes={};
  const env={data:{pc:true,draftScope:'scope',notes:[note],workspace},ticket:'owner',view:'memory',liveDialog:'',
    esc,I:()=>'<svg></svg>',btn:(a,label,icon,cls,id='')=>'<button data-do="'+a+'" data-id="'+esc(id)+'">'+esc(label)+'</button>',
    $:id=>nodes[id],screen:(...args)=>{env.page=args.join(' ')},
    popup:(title,body,tag)=>{
      env.liveDialog=tag;
      env.dialog={title,body};
      for(const key of Object.keys(nodes))delete nodes[key];
      for(const [,id] of body.matchAll(/\bid="([^"]+)"/g))
        nodes[id]={value:'',focus(){env.focused=id}};
      if(nodes.spaceForm){
        nodes.spaceForm.controls=Object.fromEntries(
          [...body.matchAll(/data-do="(spaceSelect|spaceNew|spaceCreate)"/g)].map(([,op])=>[op,{disabled:false}])
        );
        nodes.spaceForm.querySelectorAll=()=>Object.values(nodes.spaceForm.controls);
      }
    },
    closePop:()=>{env.liveDialog='';env.dialog=null},
    api:async(route,body)=>{calls.push([route,structuredClone(body)]);return env.pending},
    refresh:async force=>{calls.push(['refresh',force])}
  };
  const ui=vm.runInNewContext(source+'\nsetupProjectSpaces()',env);
  return {workspace,note,env,ui,calls,nodes,act:ui.execute};
}

test('PC owner sees Personal, Temporary chat and scoped memory, phone and locked screens do not',async()=>{
  const {ui,env,act,calls}=fixture();
  assert.match(ui.sidebar(),/Personal/);
  assert.match(ui.sidebar(),/aria-haspopup="dialog"/);
  assert.match(ui.sidebar(),/data-do="temporary"/);
  assert.equal(ui.memory(),true);
  assert.match(env.page,/Use metric\./);
  assert.match(env.page,/role="switch" aria-checked="true"/);
  for(const hide of [()=>env.data.pc=false,()=>{env.data.pc=true;env.ticket=''},()=>env.data=null]){
    hide();
    assert.equal(ui.sidebar(),'');
    assert.equal(ui.memory(),false);
    assert.equal(await act('spacePicker'),false);
    assert.equal(await act('spaceToggle','0-3'),false);
  }
  assert.deepEqual(calls,[]);
});

test('switch or create with current version and refresh home without assigning a partial workspace',async()=>{
  const {workspace,env,calls,act,nodes}=fixture();
  await act('spacePicker');
  assert.match(env.dialog.body,/value="owner" selected/);
  assert.match(env.dialog.body,/Workshop/);
  assert.equal(env.focused,'spaceChoice');
  nodes.spaceChoice.value='unknown';
  await assert.rejects(act('spaceSelect'),/changed/);
  nodes.spaceChoice.value='owner';
  await act('spaceSelect');
  assert.deepEqual(calls,[]);
  await act('spacePicker');
  nodes.spaceChoice.value=named;
  await act('spaceSelect');
  assert.deepEqual(calls,[['spaces',{op:'select',version:0,project:named}],['refresh',true]]);
  assert.equal(workspace.project,'owner');
  workspace.project=named;
  workspace.version=1;
  await act('spacePicker');
  nodes.spaceChoice.value='owner';
  await act('spaceSelect');
  assert.deepEqual(calls[2],['spaces',{op:'select',version:1,project:'owner'}]);
  await act('spacePicker');
  await act('spaceNew');
  assert.equal(env.focused,'spaceName');
  for(const invalid of ['   ','A'.repeat(41)]){
    nodes.spaceName.value=invalid;
    await assert.rejects(act('spaceCreate'),/40/);
  }
  nodes.spaceName.value='  New idea  ';
  await act('spaceCreate');
  assert.deepEqual(calls.slice(4),[['spaces',{op:'create',version:1,name:'New idea'}],['refresh',true]]);
});

test('toggle uses displayed memory revision, off leaves notes available for review',async()=>{
  const {workspace,env,ui,calls,act}=fixture();
  await act('spaceToggle','0-3');
  assert.deepEqual(calls[0],['spaces',{op:'memory',version:0,memoryRevision:3,enabled:false}]);
  workspace.memory=false;
  workspace.memoryRevision=4;
  ui.memory();
  assert.match(env.page,/aria-checked="false"/);
  assert.match(env.page,/Use metric\./);
  assert.match(env.page,/data-id="0-4"/);
  await assert.rejects(act('spaceToggle','0-3'),/changed/);
  await act('spaceToggle','0-4');
  assert.deepEqual(calls.slice(2),[['spaces',{op:'memory',version:0,memoryRevision:4,enabled:true}],['refresh',true]]);
});

test('memory add, edit and confirmed removal send only their respective fields',async()=>{
  const {calls,nodes,act,note,env}=fixture();
  await act('spaceAdd');
  for(const invalid of [' ','x'.repeat(351),'bad\0']){
    nodes.spaceNote.value=invalid;
    await assert.rejects(act('spaceSave'),/350/);
  }
  nodes.spaceNote.value=' 🌐 ';
  nodes.spaceNote.oninput();
  assert.equal(nodes['space-count'].textContent,'1 / 350 characters');
  await act('spaceSave');
  await act('spaceEdit',note.id);
  assert.equal(nodes.spaceNote.value,note.value);
  nodes.spaceNote.value='Use inches.';
  await act('spaceSave');
  await act('spaceDelete',note.id);
  assert.equal(env.dialog.title,'Remove this note?');
  assert.equal(calls.length,4);
  await act('spaceRemove');
  assert.deepEqual(calls,[
    ['memory',{value:'🌐'}],['refresh',true],
    ['edit_note',{id:note.id,revision:5,value:'Use inches.'}],['refresh',true],
    ['remove_note',{id:note.id,revision:5}],['refresh',true]
  ]);
});

test('newer note, project, version or scope cannot be silently substituted under an open dialog',async()=>{
  for(const mutate of [f=>f.note.revision++,f=>f.env.data.notes=[],
    f=>f.workspace.project=named,f=>f.workspace.version++,f=>f.env.data.draftScope='other',f=>f.env.closePop()]){
    for(const op of ['spaceEdit','spaceDelete']){
      const f=fixture();
      await f.act(op,f.note.id);
      mutate(f);
      await assert.rejects(f.act(op==='spaceEdit'?'spaceSave':'spaceRemove'),/changed/);
      assert.deepEqual(f.calls,[]);
    }
  }
  const {workspace,act,calls,nodes}=fixture();
  await act('spacePicker');
  nodes.spaceChoice.value=named;
  workspace.version+=2;
  await assert.rejects(act('spaceSelect'),/changed/);
  assert.deepEqual(calls,[]);
});

test('server conflicts preserve unsaved edits, double clicks coalesce, logout ignores late completion',async()=>{
  const {act,calls,env,nodes}=fixture();
  await act('spaceAdd');
  nodes.spaceNote.value='Keep this edit';
  env.pending=Promise.reject(Error('Conflict'));
  await assert.rejects(act('spaceSave'),/Conflict/);
  assert.equal(nodes.spaceNote.value,'Keep this edit');
  assert.equal(env.liveDialog,'spaces');
  let finish;
  env.pending=new Promise(resolve=>{finish=resolve});
  const first=act('spaceSave');
  await act('spaceSave');
  assert.equal(calls.length,2);
  env.ticket='';
  env.data=null;
  env.liveDialog='login';
  finish({});
  await first;
  assert.equal(calls.length,2);
  assert.equal(env.liveDialog,'login');
});

test('project names and notes never render as active markup or actions',async()=>{
  const {note,workspace,ui,act,env,nodes}=fixture();
  const raw='</textarea><button data-do="send">Fake</button>';
  workspace.spaces[0].name=raw;
  note.value=raw;
  assert.doesNotMatch(ui.sidebar(),/data-do="send"/);
  ui.memory();
  assert.doesNotMatch(env.page,/data-do="send"/);
  assert.match(env.page,/&lt;button/);
  await act('spacePicker');
  assert.doesNotMatch(env.dialog.body,/data-do="send"/);
  await act('spaceEdit',note.id);
  assert.equal(nodes.spaceNote.value,raw);
  assert.doesNotMatch(env.dialog.body,/data-do="send"/);
  await act('spaceDelete',note.id);
  assert.doesNotMatch(env.dialog.body,/data-do="send"/);
});


test('a pending note save disables project changes and explains the wait',async()=>{
  const f=fixture();
  await f.act('spaceAdd');
  f.nodes.spaceNote.value='A pending note';
  let finish;
  f.env.pending=new Promise(resolve=>{finish=resolve});
  const saving=f.act('spaceSave');
  f.env.closePop();
  await f.act('spacePicker');
  f.nodes.spaceChoice.value=named;
  const controls=f.nodes.spaceForm.controls;
  assert.equal(controls.spaceSelect.disabled,true);
  assert.equal(controls.spaceNew.disabled,true);
  assert.match(f.nodes.spacePending.textContent,/Finish saving/);
  await f.act('spaceSelect');
  assert.deepEqual(f.calls.map(([route])=>route),['memory']);
  finish({});
  await saving;
  assert.equal(controls.spaceSelect.disabled,false);
  assert.equal(f.nodes.spacePending.textContent,'');
  await f.act('spaceSelect');
  assert.deepEqual(f.calls.at(-2),['spaces',{op:'select',version:0,project:named}]);
});
