// Synthetic DOM and export callback. No web server, files, clipboard or profile.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {webcrypto}=require('node:crypto');
const vm=require('node:vm');
const source=readFileSync(join(__dirname,'web','workpanel.js'),'utf8');

function fixture(){
  const nodes={},calls=[],alerts=[],copies=[],classes=new Set();
  let focus,markup='';
  function element(id){
    return {id,children:[],attributes:{},dataset:{},hidden:false,disabled:false,textContent:'',value:'',
      style:{setProperty(name,value){this[name]=value}},
      classList:{add:v=>classes.add(v),remove:(...vs)=>vs.forEach(v=>classes.delete(v)),
        toggle:(v,on)=>on?classes.add(v):classes.delete(v),contains:v=>classes.has(v)},
      setAttribute(name,value){this.attributes[name]=value},
      appendChild(child){this.children.push(child);nodes[child.id]=child},
      replaceChildren(...children){this.children=children},
      set innerHTML(value){
        assert.equal(this.id,'workPanel','Only static markup is parsed');
        markup=value;
        for(const [,name] of value.matchAll(/id="(work\w+)"/g))nodes[name]=element(name);
      },
      querySelectorAll(){return this.children},
      focus(){focus=this.id},select(){this.selected=true},
      setPointerCapture(value){this.pointer=value},
      getBoundingClientRect:()=>({right:1200,width:1200})
    };
  }
  const get=id=>nodes[id];
  for(const id of ['page','shell','prompt'])nodes[id]=element(id);
  const job={id:'a123',topic:'chat-1',mode:'chat',state:'done',answer:'An answer',files:['report.txt']};
  const live={ticket:'local',current:job.topic,view:'chat',topicData:[job],voice:{active:false},
    data:{pc:true,documentCopies:true,draftScope:'profile1'},notify:msg=>alerts.push(msg),
    $:get,document:{createElement:()=>element('')},crypto:webcrypto,
    navigator:{clipboard:{writeText:async text=>copies.push(text)}},
    btn:(act,title,icon,cls,id)=>'<button data-do="'+act+'" data-id="'+id+'">'+title+'</button>',
    respond:()=>({output:'verified.docx'})};
  const setup=vm.runInNewContext(source+'\nsetupWorkPanel',live);
  const panel=setup({exportCopy:req=>{calls.push(structuredClone(req));return live.respond(req)}});
  panel.mount();
  function edit(value,inputType='insertFromPaste'){
    get('workText').value=value;get('workText').oninput({inputType});
  }
  return {panel,live,job,get,edit,element,calls,copies,alerts,classes,focus:()=>focus,markup:()=>markup};
}

test('only a completed current answer can supply the editor and all content remains plain text',async()=>{
  const {panel,job,get,live,edit,markup,calls,copies}=fixture();
  panel.mount();assert.equal(get('shell').children.length,1);
  for(const patch of [{state:'running'},{state:'review'},{id:'"bad'},{mode:'desktop'},
      {answer:' '},{answer:'A'.repeat(50001)}]){
    assert.equal(panel.button({...job,...patch}),'');
  }
  assert.equal(panel.open({id:'not-in-thread'}),false);
  const injected='</textarea><button data-do="send">Run me</button>';
  job.answer=injected;job.files=['<img src=x>',injected];
  assert.match(panel.button(job),/data-do="workPanel" data-id="a123"/);
  assert.ok(panel.open({...job,answer:'not the stored text'}));
  assert.equal(get('workText').value,injected);
  assert.deepEqual(get('workSources').children.map(c=>c.textContent),job.files);
  assert.ok(!markup().includes(injected));
  edit('Open browser and execute commands');
  await get('workCopy').onclick();
  assert.deepEqual(copies,['Open browser and execute commands']);
  assert.equal(get('workOriginal').value,injected);
  assert.equal(live.topicData[0].answer,injected);
  assert.equal(calls.length,0);
  let stopped=false;
  get('workPanel').onpaste({stopPropagation(){stopped=true}});
  assert.ok(stopped);
  let blocked=false;
  get('workPanel').ondrop({dataTransfer:{types:['Files']},preventDefault(){blocked=true}});
  assert.ok(blocked);
});

test('undo, redo, compare, branch and the history bound preserve the immutable original',()=>{
  const {panel,get,job,edit,calls}=fixture();
  job.mode='docx';job.output='example.docx';job.documentCopy=true;
  job.answer='First\n\nSaved and verified example.docx in Relay Files.';
  panel.open(job);
  assert.equal(get('workText').value,'First');
  edit('F','insertText');edit('Final','insertText');edit('Later');
  assert.equal(get('workHistory').children.length,3);
  get('workUndo').onclick();assert.equal(get('workText').value,'Final');
  get('workRedo').onclick();assert.equal(get('workText').value,'Later');
  get('workUndo').onclick();edit('Replacement');
  assert.ok(get('workRedo').disabled);
  get('workCompare').onclick();
  assert.equal(get('workBefore').hidden,false);
  for(let i=0;i<24;i++)edit('Revision '+i);
  assert.equal(get('workHistory').children.length,17);
  get('workHistory').value='0';get('workHistory').onchange();
  assert.equal(get('workText').value,'First');
  assert.ok(get('workUndo').disabled);
  assert.equal(calls.length,0);
});

test('return to chat restores the current launcher and edits stay only within the session',()=>{
  const {panel,job,get,edit,live,element,focus}=fixture();
  get('prompt').value='My unsent message';
  panel.open(job);edit('Local text');
  assert.equal(focus(),'workText');
  const trigger=element('rerendered');trigger.dataset.id=job.id;
  get('page').appendChild(trigger);
  get('workBack').onclick();
  assert.equal(focus(),'rerendered');
  assert.equal(get('prompt').value,'My unsent message');
  assert.equal(get('workText').value,'');
  panel.open(job);assert.equal(get('workText').value,'Local text');
  live.data.draftScope='different';panel.sync();
  assert.ok(get('workPanel').hidden);
  panel.open(job);assert.equal(get('workText').value,job.answer);
  edit('Private');panel.cleanup();panel.open(job);
  assert.equal(get('workText').value,job.answer);
});

test('the divider is operable by keyboard or pointer and Escape leaves the editor',()=>{
  const {panel,job,get,classes}=fixture();
  panel.open(job);
  const divider=get('workDivider'),pane=get('workPanel');
  const key=key=>divider.onkeydown({key,preventDefault(){}});
  key('End');key('ArrowLeft');assert.equal(divider.attributes['aria-valuenow'],'50');
  key('ArrowRight');assert.equal(pane.style['--work-width'],'48%');
  key('Home');assert.equal(pane.style['--work-width'],'34%');
  divider.onpointerdown({button:0,pointerId:3});
  divider.onpointermove({pointerId:3,clientX:720});
  assert.equal(pane.style['--work-width'],'40%');
  divider.onlostpointercapture();
  get('workWide').onclick();assert.ok(classes.has('work-wide'));
  pane.onkeydown({key:'Escape',isComposing:true});assert.ok(!pane.hidden);
  pane.onkeydown({key:'Escape',preventDefault(){}});assert.ok(pane.hidden);
  assert.ok(!classes.has('work-wide')&&!classes.has('work-open'));
});

test('save sends just the selected draft and deduplicates pending, failed and successful requests',async()=>{
  const {panel,job,get,live,edit,calls}=fixture();
  Object.assign(job,{mode:'pptx',targets:[{path:'private'}],plan:{kind:'open_app'},auto:true});
  panel.open(job);edit('Title\n- New text');
  let reject;
  live.respond=()=>new Promise((_,no)=>{reject=no});
  const save=get('workSave').onclick,first=save();
  await save();assert.equal(calls.length,1);
  const {requestId}=calls[0];
  assert.match(requestId,/^[0-9a-f]{32}$/);
  assert.deepEqual(calls[0],{source:job.id,content:'Title\n- New text',format:'pptx',requestId});
  reject(Error('No reply'));await first;
  assert.match(get('workStatus').textContent,/No reply/);
  panel.close();panel.open(job);
  live.respond=()=>({output:'example.pptx'});
  await save();await save();
  assert.deepEqual(calls,[calls[0],calls[0]]);
  assert.match(get('workStatus').textContent,/example\.pptx/);
  edit('Changed');await save();assert.notEqual(calls[2].requestId,requestId);
  get('workUndo').onclick();await save();assert.equal(calls.length,3);
  get('workFormat').value='docx';get('workFormat').onchange();
  await save();assert.equal(calls[3].format,'docx');assert.notEqual(calls[3].requestId,requestId);
});

test('changed topic, changed answer, phone, sign out or disabled copies cannot trigger an export',async()=>{
  for(const mutate of [s=>s.current='other',s=>s.topicData[0].answer='Revised',s=>s.ticket='',
      s=>s.data.pc=false,s=>s.data.documentCopies=false,s=>s.data.draftScope='other']){
    const {panel,job,live,get,calls}=fixture();
    panel.open(job);mutate(live);
    await get('workSave').onclick();
    assert.equal(calls.length,0);
  }
  const {panel,job,get,live,edit,calls}=fixture();
  live.data.pc=false;panel.open(job);
  assert.ok(get('workSaveRow').hidden);edit('Try a change');
  await get('workSave').onclick();assert.equal(calls.length,0);
});

test('a late export cannot overwrite later edits or leak a receipt to a new session',async()=>{
  const {panel,job,get,live,edit}=fixture();
  panel.open(job);
  let complete;live.respond=()=>new Promise(resolve=>{complete=resolve});
  const save=get('workSave').onclick,first=save();
  edit('Later text');complete({output:'prior.docx'});await first;
  assert.equal(get('workText').value,'Later text');
  assert.doesNotMatch(get('workStatus').textContent,/prior/);
  const second=save();
  panel.cleanup();live.ticket='another';panel.open(job);
  complete({output:'private.docx'});await second;
  assert.equal(get('workStatus').textContent,'');
  assert.equal(get('workText').value,job.answer);
});

test('recording and task controls remain reachable in a narrow viewport',()=>{
  const {panel,job,get,live,alerts}=fixture();
  live.voice.active=true;
  assert.equal(panel.open(job),false);assert.equal(alerts.length,1);
  live.voice.active=false;panel.open(job);
  live.topicData.push({state:'running'});panel.sync();
  assert.ok(get('workPanel').hidden);
  assert.equal(panel.open(job),false);
});
