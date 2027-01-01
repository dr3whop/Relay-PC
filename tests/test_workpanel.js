// Synthetic DOM and export callback. No web server, files, clipboard or profile.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {webcrypto}=require('node:crypto');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','workpanel.js'),'utf8');

function fixture(withCanvas=false){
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
      setSelectionRange(start,end){this.selectionStart=start;this.selectionEnd=end},
      setPointerCapture(value){this.pointer=value},
      getBoundingClientRect:()=>({right:1200,width:1200})
    };
  }
  const get=id=>nodes[id];
  for(const id of ['page','shell','prompt'])nodes[id]=element(id);
  const job={id:'a123',topic:'chat-1',mode:'chat',state:'done',answer:'An answer',files:['report.txt']};
  const live={ticket:'local',current:job.topic,view:'chat',topicData:[job],voice:{active:false},
    data:{pc:true,documentCopies:true,draftScope:'profile1'},notify:msg=>alerts.push(msg),
    $:get,document:{createElement:()=>element('')},crypto:webcrypto,TextDecoder,
    navigator:{clipboard:{writeText:async text=>copies.push(text)}},
    btn:(act,title,icon,cls,id)=>'<button data-do="'+act+'" data-id="'+id+'">'+title+'</button>',
    respond:()=>({output:'verified.docx'})};
  const canvasSource=withCanvas?readFileSync(join(__dirname, '..', 'web','canvas-content.js'),'utf8')+'\n':'';
  const setup=vm.runInNewContext(canvasSource+source+'\nsetupWorkPanel',live);
  const canvasCalls=[];
  const panel=setup({exportCopy:req=>{calls.push(structuredClone(req));return live.respond(req)},canvas:withCanvas?{
    rewrite:payload=>{canvasCalls.push(structuredClone(payload));return live.rewrite(payload)},
    save:(name,value)=>{canvasCalls.push({name,value});return 'Saved '+name},
    read:()=>live.read()
  }:undefined});
  panel.mount();
  function edit(value,inputType='insertFromPaste'){
    get('workText').value=value;get('workText').oninput({inputType});
  }
  return {panel,live,job,get,edit,element,calls,canvasCalls,copies,alerts,classes,focus:()=>focus,markup:()=>markup};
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


test('Canvas sends only the selected span then saves a reusable copy',async()=>{
  const {panel,live,job,get,canvasCalls}=fixture(true);
  job.answer='\x60\x60\x60python\ncolor = "cobalt"\nprint(color)\n\x60\x60\x60';
  live.rewrite=async()=> 'azure';
  assert.match(panel.button(job),/Open in Canvas/);
  assert.ok(await panel.openCanvas(job));
  const field=get('workText'),from=field.value.indexOf('cobalt');
  field.setSelectionRange(from,from+6);get('workInstruction').value='Use azure';
  await get('workRewrite').onclick();
  assert.equal(field.value,'color = "azure"\nprint(color)\n');
  assert.deepEqual(canvasCalls[0],{source:job.id,selection:'cobalt',instruction:'Use azure',language:'python'});
  await get('workKeep').onclick();
  assert.deepEqual(canvasCalls[1],{name:'Relay Canvas.txt',value:field.value});
  get('workUndo').onclick();assert.match(field.value,/cobalt/);
  assert.match(job.answer,/cobalt/);
});

test('Canvas keeps textarea offsets aligned with a Windows diagram file',async()=>{
  const {panel,live,job,get,canvasCalls}=fixture(true);
  job.output='flowchart.html';
  live.read=async()=>'<pre><code id="source">flowchart TD\r\n  a["Draft"]\r\n  b["Review"]\r\n  a --&gt; b</code></pre>';
  live.rewrite=async()=> 'Approval';
  assert.ok(await panel.openCanvas(job,'file'));
  const field=get('workText');
  assert.equal(field.value,'flowchart TD\n  a["Draft"]\n  b["Review"]\n  a --> b');
  const start=field.value.indexOf('Review');
  field.setSelectionRange(start,start+6);
  get('workInstruction').value='Use Approval';
  await get('workRewrite').onclick();
  assert.equal(canvasCalls[0].selection,'Review');
  assert.equal(field.value,'flowchart TD\n  a["Draft"]\n  b["Approval"]\n  a --> b');
});

test('Canvas discards a replacement when the draft is edited during the request',async()=>{
  const {panel,live,job,get,edit}=fixture(true);
  let resolved;live.rewrite=()=>new Promise(yes=>{resolved=yes});
  assert.ok(await panel.openCanvas(job));
  get('workText').setSelectionRange(3,9);get('workInstruction').value='Change this';
  const pending=get('workRewrite').onclick();edit('A newer draft');
  resolved('Late answer');await pending;
  assert.equal(get('workText').value,'A newer draft');
  assert.match(get('workStatus').textContent,/draft changed/);
});

test('Canvas rejects malformed UTF-8 and NUL text instead of importing changed bytes',async()=>{
  const {panel,job,live,alerts,canvasCalls}=fixture(true);
  job.output='fixture-cli.txt';
  const malformed=new Blob([Uint8Array.of(0x65,0x63,0x68,0x6f,0xff)]);
  assert.match(await malformed.text(),/\ufffd/);
  for(const attachment of [malformed,new Blob(["echo\0fixture"])]) {
    live.read=()=>live.decodeCanvasFile(attachment);
    assert.equal(await panel.openCanvas(job,'file'),false);
    assert.match(alerts.at(-1),/valid UTF-8/);
  }
  assert.deepEqual(canvasCalls,[]);
  assert.equal(await live.decodeCanvasFile(new Blob(["echo 'café'\r\n"])),"echo 'café'\r\n");
});

test('Canvas lists only explicitly closed top-level artifacts and preserves UTF-8 BOM',async()=>{
  const {live}=fixture(true);
  const marker=String.fromCharCode(96).repeat(3);
  const answer='~~~~md\n'+marker+'html\n<main>example</main>\n'+marker+'\n';
  assert.deepEqual(Array.from(live.canvasSources({},answer),item=>item.id),['answer']);
  const fenced='~~~md\r\n# example\r\n~~~~ \r\n';
  assert.equal(live.canvasSources({},fenced)[0].text,'# example\r\n');
  const text='\uFEFFcaf\u00e9\r\n';
  assert.equal(await live.decodeCanvasFile(new Blob([text])),text);
});

test('partial Chat and Agent replies offer a manual draft copy and no export or Canvas',async()=>{
  const {panel,job,calls,canvasCalls,copies}=fixture(true);
  job.answer='~~~html\n<!doctype html>\n<script>\nconst existing = jobMap.get';
  for(const mode of ['chat','agent']){
    for(const state of ['failed','cancelled','done']){
      Object.assign(job,{mode,state});
      const action=panel.button(job);
      assert.match(action,/role="group" aria-label="Partial draft"/);
      assert.match(action,/role="status">Partial draft\. Relay does not automatically attach this draft to follow-up requests\./);
      assert.match(action,/Paste it into your next message or attach it as a plain-text file\./);
      assert.match(action,/Include the original requirements and ask Relay to continue from the last line\./);
      assert.match(action,/data-do="copy" data-id="a123">Copy draft<\/button>/);
      assert.deepEqual(Array.from(action.matchAll(/data-do="([^"]+)"/g),match=>match[1]),['copy']);
      assert.equal(panel.open(job),false);
      assert.equal(await panel.openCanvas(job),false);
    }
  }
  assert.equal(panel.button(job,{canvasAction:false}),'');
  assert.equal(calls.length,0);
  assert.equal(canvasCalls.length,0);
  assert.deepEqual(copies,[]);
  assert.ok(job.answer.endsWith('jobMap.get'));
});

test('terminal text without a draft or from a different task keeps its existing actions',()=>{
  const {panel,job}=fixture(true);
  for(const patch of [
    {state:'failed',answer:' '},
    {state:'running',answer:'~~~html\n<title>Draft'},
    {state:'review',answer:'~~~html\n<title>Draft',plan:{content:'Review content'}},
    {state:'failed',mode:'code',answer:'Incomplete review details'},
    {state:'failed',mode:'chat',answer:'Known issue',output:'saved.txt'}
  ]){
    assert.doesNotMatch(panel.button({...job,...patch}),/Partial draft|Copy draft/);
  }
  assert.match(panel.button({...job,state:'cancelled',answer:'A visible answer fragment.'}),/Copy draft/);
});

test('completed code and literal fence examples retain their existing Canvas behavior',()=>{
  const {panel,job}=fixture(true);
  for(const answer of ['~~~html\n<title>Complete</title>\n~~~',
    '~~~~text\n~~~html\n<title>Documented literal</title>\n~~~~',
    '~~~js\nconst label = "<read_file>";\n~~~~',
    '~~~text\nShow the opening fence literally: ~~~html']){
    const result=panel.button({...job,answer});
    assert.match(result,/Open in Canvas/);
    assert.doesNotMatch(result,/Partial draft|Copy draft/);
  }
});
