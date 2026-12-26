// Only synthetic messages and manually settled promises. No live model or DOM.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','second-opinion.js'),'utf8');
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
  .replaceAll('"','&quot;').replaceAll("'",'&#39;');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(){
  const job={topic:'topic',id:'f'.repeat(24),reviewDigest:'1'.repeat(64),state:'done',mode:'chat',
    canReview:true,prompt:'Question',answer:'Answer',model:'everyday',reasoningModel:'other',
    files:[],targets:[],links:[]};
  const slots=new Map(),calls=[],document={activeElement:null};
  let dispatch;
  const page={
    addEventListener(name,fn){assert.equal(name,'click');dispatch=fn},
    contains(root){return slots.get('opinion-'+root.dataset.job)===root}
  };
  const env={ticket:'pc',data:{pc:true,offline:true,draftScope:'owner'},view:'chat',current:job.topic,
    topicData:[job],AbortController,esc,document,$:id=>id==='page'?page:slots.get(id),
    api:(route,body,file,signal)=>new Promise((resolve,reject)=>{
      const payload=structuredClone(body);
      calls.push({route,body:payload,file,signal,reject,finish:(extra={})=>resolve({
        ...payload,model:'instance',verified:false,text:'Review',elapsedMs:1620,...extra})});
    })};
  const ui=vm.runInNewContext(source+'\nsetupSecondOpinion()',env);
  function mount(j=job){
    const html=ui.slot(j);
    const controls={hidden:false},panel={innerHTML:'',hidden:true,replaceChildren(){this.innerHTML=''}};
    const status={textContent:''};
    const nodes={'.opinion-controls':controls,'.opinion-status':status,'.opinion-panel':panel};
    const root={dataset:{job:j.id,source:j.reviewDigest},controls,panel,status,html,
      querySelector:q=>nodes[q],click:role=>dispatch({target:root.button(role)}),
      button:role=>nodes['button[data-opinion="'+role+'"]']};
    for(const role of ['chat','reasoning','stop','dismiss']){
      const button={dataset:{opinion:role},focus(){document.activeElement=button},
        closest:q=>q==='.second-opinion'?root:button};
      nodes['button[data-opinion="'+role+'"]']=button;
    }
    slots.set('opinion-'+j.id,root);
    return root;
  }
  return {job,env,ui,calls,mount,root:mount(),document};
}

test('eligibility depends on server permission, PC, current chat and plain finished exchange',()=>{
  const {job,env,ui,root,calls}=fixture();
  assert.match(root.html,/role="status"/);
  assert.match(root.html,/data-opinion="chat"/);
  assert.match(root.html,/data-opinion="reasoning"/);
  assert.doesNotMatch(root.html,/data-do|Question|Answer/);
  for(const patch of [{canReview:1},{canReview:false},{mode:'agent'},{state:'running'},{topic:'other'},
      {id:'bad'},{reviewDigest:'Z'.repeat(64)},{files:['x']},{links:['x']},{targets:['x']},
      {output:'x'},{plan:{}},{answer:''},{evidence:{}},{branched:true}])
    assert.equal(ui.slot({...job,...patch}),'',JSON.stringify(patch));
  env.data.pc=false;
  assert.equal(ui.slot(job),'');
  root.click('chat');
  assert.equal(calls.length,0);
});

test('Reasoning is offered only for a separate explicitly selected model',()=>{
  const {job,root,ui,calls}=fixture();
  for(const value of [undefined,'',job.model,'\n']){
    job.reasoningModel=value;
    assert.doesNotMatch(ui.slot(job),/data-opinion="reasoning"/);
    root.click('reasoning');
  }
  assert.equal(calls.length,0);
  assert.match(ui.slot({...job,reasoningModel:'"><svg>'}),/&quot;&gt;&lt;svg&gt;/);
});

test('a handoff keeps the answering instance separate from the available review roles',()=>{
  const {job,ui,mount,calls}=fixture();
  job.model='reasoner-instance';
  job.reviewChatModel='original-chat';
  delete job.reasoningModel;
  const root=mount();
  assert.match(root.html,/Review this exchange with original-chat/);
  assert.doesNotMatch(root.html,/reasoner-instance|data-opinion="reasoning"/);
  root.click('chat');
  assert.equal(calls[0].body.role,'chat');
  job.reviewChatModel='';
  ui.sync();
  assert.equal(calls[0].signal.aborted,true);
  assert.equal(ui.slot(job),'');
  job.reasoningModel='second';
  const alternate=mount();
  assert.doesNotMatch(alternate.html,/data-opinion="chat"/);
  alternate.click('chat');
  assert.equal(calls.length,1);
  alternate.click('reasoning');
  assert.equal(calls[1].body.role,'reasoning');
  ui.cleanup();
});

test('one explicit request, escaped result and model, no writes, no automatic repeat',async()=>{
  const {job,root,ui,calls,env,document}=fixture();
  const original=structuredClone(job);
  ui.sync();
  assert.equal(calls.length,0);
  root.click('reasoning');
  const request=calls[0];
  assert.equal(request.route,'second_opinion');
  assert.equal(request.file,null);
  assert.deepEqual(request.body,{id:job.id,role:'reasoning',digest:job.reviewDigest});
  assert.equal(document.activeElement,root.button('stop'));
  env.topicData=[structuredClone(job)];
  ui.sync();
  root.click('chat');
  assert.equal(calls.length,1);
  request.finish({model:'<model>',text:'It says\n<button data-do="send">unsafe</button>'});
  await tick();
  assert.match(root.status.textContent,/Unverified/);
  assert.match(root.panel.innerHTML,/&lt;model&gt; · 1.6 s/);
  assert.match(root.panel.innerHTML,/It says\n&lt;button data-do=&quot;send&quot;&gt;/);
  assert.doesNotMatch(root.panel.innerHTML,/<button data-do|<model>/);
  assert.equal(document.activeElement,root.button('dismiss'));
  ui.sync();
  assert.equal(ui.slot(job),root.html);
  assert.deepEqual(job,original);
  assert.equal(calls.length,1);
  root.click('dismiss');
  assert.equal(document.activeElement,root.button('reasoning'));
  assert.equal(root.panel.innerHTML,'');
  assert.equal(root.controls.hidden,false);
});

test('pending review follows the same remounted message, Stop aborts even if a late response arrives',async()=>{
  const {root,mount,ui,calls}=fixture();
  root.click('chat');
  const replacement=mount();
  ui.sync();
  assert.match(replacement.panel.innerHTML,/data-opinion="stop"/);
  assert.equal(calls.length,1);
  replacement.click('stop');
  assert.equal(calls[0].signal.aborted,true);
  assert.equal(replacement.panel.hidden,true);
  replacement.click('chat');
  calls[0].finish({text:'stale'});
  await tick();
  assert.doesNotMatch(replacement.panel.innerHTML,/stale/);
  calls[1].finish({text:'fresh'});
  await tick();
  assert.match(replacement.panel.innerHTML,/fresh/);
  ui.cleanup();
  assert.equal(replacement.panel.innerHTML,'');
});

test('navigation, changed source, permissions and session expire a pending request',async()=>{
  for(const change of [f=>f.ui.cleanup(),f=>f.env.current='other',f=>f.env.ticket='new',
    f=>f.env.data.draftScope='new',f=>f.env.data.offline=false,f=>f.job.answer='edit',
    f=>f.job.reviewDigest='0'.repeat(64),f=>f.job.canReview=false,f=>f.env.topicData=[]]){
    const f=fixture();
    f.root.click('chat');
    change(f);
    f.ui.sync();
    assert.equal(f.calls[0].signal.aborted,true);
    f.calls[0].finish({text:'private'});
    await tick();
    assert.equal(f.root.panel.innerHTML,'');
    assert.equal(f.calls.length,1);
  }
});

test('late errors and reviews cannot appear in a different session without a render',async()=>{
  const {root,calls,env}=fixture();
  root.click('chat');
  env.ticket='';
  calls[0].reject(Error('old session'));
  await tick();
  assert.equal(root.status.textContent,'');
  assert.equal(root.panel.innerHTML,'');
});

test('malformed, oversized or mismatched responses fail closed and API errors stay plain text',async()=>{
  for(const invalid of [{digest:'x'},{id:'f'},{role:'reasoning'},{model:''},{verified:true},
    {elapsedMs:-1},{text:'🟢'.repeat(3001)},{text:''}]){
    const {root,calls}=fixture();
    root.click('chat');
    calls[0].finish(invalid);
    await tick();
    assert.match(root.status.textContent,/unavailable/);
    assert.match(root.panel.innerHTML,/original answer is unchanged/);
    assert.equal(calls.length,1);
  }
  const {root,calls}=fixture();
  root.click('chat');
  calls[0].reject(Error('Load <model> first.'));
  await tick();
  assert.match(root.panel.innerHTML,/Load &lt;model&gt; first/);
  assert.equal(calls.length,1);
});
