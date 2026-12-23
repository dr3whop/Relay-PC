// Synthetic DOM and controlled request completion. No server or private data.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname,'web','learning.js'),'utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const status=(extra={})=>({memory:true,paused:false,blocked:false,profile:'online',config:4,method:1,
  rule:null,...extra});
const rule=(state='tested',extra={})=>({state,id:'a'.repeat(24),reason:'Release checks pending',
  previous:'direct',passed:state==='pending'?0:11,total:state==='pending'?0:11,elapsed:7,...extra});

function fixture(){
  const calls=[];
  const panel={attrs:{},html:'',buttons:new Map(),
    setAttribute(k,v){this.attrs[k]=v},
    set innerHTML(html){
      this.html=html;
      this.buttons.clear();
      for(const [,op] of html.matchAll(/data-learning="([a-z]+)"/g)){
        const b={dataset:{learning:op},closest:()=>b,focus:()=>this.focused=op};
        this.buttons.set(op,b);
      }
    },
    get innerHTML(){return this.html},
    replaceChildren(){this.innerHTML=''},
    contains(b){return [...this.buttons.values()].includes(b)},
    querySelectorAll(){return [...this.buttons.values()]},
    querySelector(selector){return this.buttons.get(selector.split('"')[1])},
    click(op){
      const target=this.buttons.get(op);
      assert.ok(target,'No button for '+op);
      return this.onclick({target});
    }
  };
  const env={AbortController,view:'memory',ticket:'one',root:panel,
    data:{pc:true,model:'local',offline:false,draftScope:'local-scope',
      workspace:{project:'owner',version:0,memory:true,memoryRevision:2}},
    esc:v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
    $:id=>id==='learningPanel'?env.root:null,
    api:(route,body,file,signal)=>new Promise((resolve,reject)=>{
      calls.push({route,body:structuredClone(body),file,signal,finish:v=>resolve(structuredClone(v)),reject});
    })};
  const ui=vm.runInNewContext(source+'\nsetupLearning()',env);
  async function show(v){
    const request=ui.mount();
    calls.at(-1).finish(v);
    await request;
  }
  return {ui,env,panel,calls,show};
}

test('only a live PC Memory view with a valid workspace can request learning details',async()=>{
  for(const change of [env=>env.ticket='',env=>env.view='new',env=>env.data=null,
    env=>env.data.pc=false,env=>env.data.workspace.project='paired-other',
    env=>env.data.workspace.version=false,env=>delete env.data.workspace.memoryRevision,env=>env.root=null]){
    const {env,ui,calls}=fixture();
    change(env);
    await ui.mount();
    assert.deepEqual(calls,[]);
  }
  const {env,panel,calls,show}=fixture();
  env.data.workspace.project='space-'+'a'.repeat(24);
  await show(status({config:null}));
  assert.equal(calls[0].route,'learning');
  assert.deepEqual(calls[0].body,{op:'status'});
  assert.equal(calls[0].file,null);
  assert.match(panel.html,/What improved/);
  assert.match(panel.html,/No practice case/);
  assert.match(panel.html,/Temporary chats are excluded/);
  assert.doesNotMatch(panel.html,/data-learning="(undo|forget|promote|evaluate)"/);
});

test('format reminders describe fixed checks, stay separate from the calculator and follow learning controls',async()=>{
  const {show,panel,calls}=fixture();
  const reviewSkills=['bullets','json','words'];
  await show(status({reviewSkills}));
  assert.match(panel.html,/Format reminders/);
  assert.match(panel.html,/bullet count.*JSON.*word count/);
  assert.doesNotMatch(panel.html,/Practice only|No practice case/);
  await show(status({reviewSkills,rule:rule('reverted'),blocked:true}));
  assert.match(panel.html,/Format reminders/);
  assert.match(panel.html,/Blocked/);
  await show(status({reviewSkills,paused:true}));
  assert.match(panel.html,/Format reminders/);
  assert.match(panel.html,/reminders are paused/);
  panel.click('reset');
  assert.match(panel.html,/format reminders/);
  const confirmation=panel.click('confirm');
  calls.at(-1).finish(status({reviewSkills:['json'],paused:true}));
  await confirmation;
  assert.match(panel.html,/Learning status changed/);
  assert.equal(calls.filter(c=>c.body.op==='reset').length,0);
  await show(status({reviewSkills:[]}));
  assert.doesNotMatch(panel.html,/Format reminders/);
  await show(status({reviewSkills:['arithmetic']}));
  assert.match(panel.html,/local arithmetic/);
});

test('unsupported format summaries never display arbitrary text or enable controls',async()=>{
  const {show,panel,env}=fixture();
  for(const reviewSkills of ['json',null,['json','json'],['constructor'],['<img>PRIVATE'],[['words']]]){
    await show(status({reviewSkills}));
    assert.match(panel.html,/role="alert"/);
    assert.doesNotMatch(panel.html,/PRIVATE|Format reminders/);
    assert.deepEqual([...panel.buttons.keys()],['status']);
  }
  env.data.workspace.memory=false;
  await show(status({memory:false,reviewSkills:['json']}));
  assert.doesNotMatch(panel.html,/Format reminders/);
});

test('practice, release checks and enabled rules never imply a later verified win',async()=>{
  const {show,panel,calls}=fixture();
  await show(status({rule:rule('pending')}));
  assert.match(panel.html,/Awaiting practice/);
  assert.match(panel.html,/original answer was not graded/);
  assert.doesNotMatch(panel.html,/checks passed/);
  await show(status({rule:rule()}));
  assert.match(panel.html,/11 of 11 checks passed/);
  assert.match(panel.html,/7 ms on sample print logs/);
  assert.match(panel.html,/Release checks are still pending/);
  assert.match(panel.html,/revision 4/);
  assert.ok(!panel.buttons.has('undo'));
  await show(status({rule:rule('active')}));
  assert.match(panel.html,/No improvement on later questions has been measured/);
  assert.ok(panel.buttons.has('undo'));
  await show(status({rule:rule('reverted',{passed:10}),blocked:true}));
  assert.match(panel.html,/Blocked/);
  assert.match(panel.html,/10 of 11/);
  assert.ok(!panel.buttons.has('undo'));
  assert.deepEqual(calls.map(c=>c.body.op),['status','status','status','status']);
});

test('memory off prevents collection controls and inactive rules cannot be undone',async()=>{
  const {show,env,panel}=fixture();
  env.data.workspace.memory=false;
  await show(status({memory:false}));
  assert.match(panel.html,/Project memory is off/);
  assert.deepEqual([...panel.buttons.keys()],['status','reset']);
  env.data.workspace.memory=true;
  for(const patch of [{enabled:false},{paused:true},{blocked:true}]){
    await show(status({rule:rule('active'),...patch}));
    assert.ok(!panel.buttons.has('undo'));
    if(patch.enabled===false)assert.ok(!panel.buttons.has('pause'));
    assert.doesNotMatch(panel.html,/Rule enabled/);
  }
});

test('pause and resume are explicit one-shot controls, even under repeated clicks',async()=>{
  const {show,panel,calls}=fixture();
  await show(status());
  const write=panel.click('pause');
  panel.click('pause');
  panel.click('status');
  assert.equal(calls.length,2);
  assert.deepEqual(calls[1].body,{op:'pause'});
  assert.equal(panel.attrs['aria-busy'],'true');
  calls[1].finish(status({paused:true}));
  await write;
  assert.match(panel.html,/Collection and practice are paused/);
  assert.equal(panel.focused,'resume');
  const resume=panel.click('resume');
  assert.deepEqual(calls[2].body,{op:'resume'});
  calls[2].finish(status());
  await resume;
  assert.equal(panel.attrs['aria-busy'],'false');
  assert.equal(panel.focused,'pause');
});

test('undo, forget and reset require confirmation and recheck the displayed case',async()=>{
  for(const op of ['undo','forget','reset']){
    const {panel,calls,show}=fixture();
    const v=status({rule:rule('active')});
    await show(v);
    panel.click(op);
    assert.equal(panel.focused,'cancel');
    assert.equal(calls.length,1);
    panel.click('cancel');
    assert.equal(panel.focused,op);
    panel.click(op);
    const applying=panel.click('confirm');
    assert.deepEqual(calls[1].body,{op:'status'});
    panel.click('confirm');
    calls[1].finish(v);
    await tick();
    assert.equal(calls.length,3);
    assert.deepEqual(calls[2].body,op==='reset'?{op}:{op,id:v.rule.id});
    calls[2].finish(op==='undo'?status({rule:rule('reverted',{reason:'Undone by owner'}),blocked:true}):status());
    await applying;
    assert.match(panel.html,op==='undo'?/You undid this rule/:/No practice case/);
  }
});

test('case replacement, rollback or model configuration change during confirmation cannot mutate stale data',async()=>{
  for(const patch of [{rule:null},{rule:rule('active',{id:'b'.repeat(24)})},
    {config:5},{paused:true},{revision:3},{epoch:2},{rule:rule('active',{revision:5})},
    {rule:rule('reverted'),blocked:true}]){
    const {show,calls,panel}=fixture();
    const before=status({rule:rule('active')});
    await show(before);
    panel.click('undo');
    const checking=panel.click('confirm');
    calls[1].finish({...before,...patch});
    await checking;
    assert.equal(calls.length,2);
    assert.match(panel.html,/Learning status changed/);
  }
});

test('navigation, project changes, sign-out, newer mounts and late writes cannot show old state',async()=>{
  for(const change of [e=>e.ticket='other',e=>e.data.workspace.version++,e=>e.data.workspace.memoryRevision++,
    e=>e.data.workspace.project='space-'+'b'.repeat(24),e=>e.data.model='other',
    e=>e.data.offline=true,e=>e.view='new',e=>e.root=null,e=>e.data=null]){
    const {env,ui,panel,calls}=fixture();
    const read=ui.mount();
    change(env);
    calls[0].finish(status({rule:rule('active')}));
    await read;
    assert.equal(panel.html,'');
    assert.equal(panel.onclick,null);
  }
  const {ui,calls,panel,show}=fixture();
  await show(status());
  const old=panel.click('pause');
  await show(status({rule:rule('pending')}));
  assert.ok(calls[1].signal.aborted);
  calls[1].finish(status({paused:true}));
  await old;
  assert.match(panel.html,/Awaiting practice/);
  const pending=panel.click('status');
  ui.cleanup();
  assert.ok(calls.at(-1).signal.aborted);
  calls.at(-1).finish(status());
  await pending;
  assert.equal(panel.html,'');
});

test('bad summaries and provider errors never create controls or silently resend a change',async()=>{
  const {show,calls,panel}=fixture();
  for(const bad of [null,status({profile:'offline'}),status({paused:'no'}),status({memory:false}),
      status({rule:rule('forged')}),status({rule:rule('tested',{id:'<script>'})}),
      status({rule:rule('tested',{passed:12})}),status({rule:rule('active',{previous:'<img>'})})]){
    await show(bad);
    assert.match(panel.html,/role="alert"/);
    assert.deepEqual([...panel.buttons.keys()],['status']);
  }
  await show(status({rule:rule('reverted',{reason:'<script data-do="send">PRIVATE</script>'})}));
  assert.doesNotMatch(panel.html,/script|data-do|PRIVATE/);
  const pending=panel.click('pause');
  calls.at(-1).reject(Error('PRIVATE'));
  await pending;
  assert.match(panel.html,/Change unconfirmed/);
  assert.doesNotMatch(panel.html,/PRIVATE/);
  const retry=panel.click('status');
  calls.at(-1).finish(status({paused:true}));
  await retry;
  assert.equal(calls.filter(c=>c.body.op==='pause').length,1);
  assert.match(panel.html,/Resume learning/);
});
