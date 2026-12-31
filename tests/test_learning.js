// Synthetic DOM and controlled request completion. No server or private data.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','learning.js'),'utf8');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const status=(extra={})=>({memory:true,paused:false,blocked:false,profile:'online',config:4,method:1,
  rule:null,...extra});
const rule=(state='tested',extra={})=>({state,id:'a'.repeat(24),reason:'Release checks pending',
  previous:'direct',passed:state==='pending'?0:11,total:state==='pending'?0:11,elapsed:7,...extra});
const progress=(extra={})=>({kind:'expression',mode:'chat',firstPass:2,corrected:1,unresolved:1,unknown:1,
  reminded:2,passedWithReminder:1,recentMisses:2,recentChecked:4,
  suggestion:{change:'Check parentheses first.',example:'Calculate (8 + 4) * 3.',expected:'36'},...extra});
const codeChange=(extra={})=>({kind:'expression',mode:'chat',state:'proposed',id:'a'.repeat(64),
  source:'def improve(plan, draft):\n    return plan.arithmetic\n',reason:'',passed:0,...extra});
const proposal=(extra={})=>status({reviewProgress:[progress()],codeChanges:[codeChange()],...extra});

function fixture(watchCount){
  const calls=[];
  const panel={attrs:{},html:'',buttons:new Map(),
    setAttribute(k,v){this.attrs[k]=v},
    set innerHTML(html){
      this.html=html;
      this.buttons.clear();
      for(const [,op] of html.matchAll(/data-learning="([a-z0-9_:]+)"/g)){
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
  const env={AbortController,view:'memory',ticket:'one',root:panel,watchCount,
    data:{pc:true,model:'local',offline:false,draftScope:'local-scope',
      workspace:{project:'owner',version:0,memory:true,memoryRevision:2}},
    esc:v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
    $:id=>id==='learningPanel'?env.root:null,
    api:(route,body,file,signal)=>new Promise((resolve,reject)=>{
      calls.push({route,body:structuredClone(body),file,signal,finish:v=>resolve(structuredClone(v)),reject});
    })};
  const ui=vm.runInNewContext(source+'\nsetupLearning(watchCount)',env);
  async function show(v){
    const request=ui.mount();
    calls.at(-1).finish(v);
    await request;
  }
  return {ui,env,panel,calls,show};
}

test('verified evidence separates baseline and guided results and undo rechecks scope',async()=>{
  const {calls,panel,show}=fixture();
  const evidence={kind:'citations',before:1,beforeTotal:3,after:1,afterTotal:1,verified:2,corrected:0,
    unknown:1,unresolved:2,regressed:0,guidance:{state:'active',checked:7,total:7,since:100}};
  const active=status({evidenceCards:[evidence]});
  await show(active);
  assert.match(panel.html,/Before guidance · 1 of 3 · With guidance · 1 of 1/);
  assert.match(panel.html,/7 of 7 changed-input checks passed/);
  panel.click('undo_evidence');
  const pending=panel.click('confirm');
  assert.deepEqual(calls.at(-1).body,{op:'status'});
  calls.at(-1).finish(active);
  await tick();
  assert.deepEqual(calls.at(-1).body,{op:'undo_evidence'});
  calls.at(-1).finish(status({evidenceCards:[{...evidence,guidance:{...evidence.guidance,state:'undone'}}]}));
  await pending;
  assert.match(panel.html,/Citation guidance · Undone/);
  assert.equal(panel.buttons.has('undo_evidence'),false);
});

const explanation=(extra={})=>({action:'Use <b>local</b> results.',change:'Read the previous answer before requesting another.',
  purpose:'Avoid a second wait.',files:[{path:'web/app.js',added:1,removed:1}],...extra});
const update=(extra={})=>({state:'idle',id:'',message:'',summary:'',diff:'',explanation:null,automatic:false,canRollback:false,...extra});
const review=(extra={})=>update({state:'proposed',id:'a'.repeat(64),summary:'Use <b>local</b> results.',explanation:explanation(),
  diff:'--- a/web/app.js\n+++ b/web/app.js\n-previous\n+</code><img src=x>',...extra});
function sourceFixture(watchCount){
  const f=fixture(watchCount),{panel,env,calls}=f;
  const root={attrs:{},buttons:new Map(),setAttribute:panel.setAttribute,
    set innerHTML(html){
      this.html=html;
      this.buttons.clear();
      this.input=html.includes('<textarea')?{value:''}:null;
      for(const [,op] of html.matchAll(/data-improve="([a-z]+)"/g)){
        const b={dataset:{improve:op},closest:()=>b,focus:()=>this.focused=op};
        this.buttons.set(op,b);
      }
    },
    contains:panel.contains,click:panel.click,querySelectorAll:panel.querySelectorAll,
    querySelector(selector){
      if(selector==='textarea')return this.input;
      if(selector==='pre')return {focus:()=>this.focused='preview'};
      return this.buttons.get(selector.split('"')[1]);
    },
    remove(){this.attached=false}
  };
  panel.before=node=>node.attached=true;
  env.data.sourceImprovements=true;
  env.document={createElement:()=>root};
  const timers=new Set();
  env.setTimeout=fn=>{timers.add(fn);return fn};
  env.clearTimeout=fn=>timers.delete(fn);
  const posts=()=>calls.filter(c=>c.route==='improvements');
  async function showSource(v){
    const pending=f.ui.mount();
    calls.findLast(c=>c.route==='learning').finish(status());
    posts().at(-1).finish(v);
    await pending;
    await tick();
  }
  return {...f,root,posts,showSource,timers};
}

test('learning updates publish only current review counts and protect open confirmations and drafts',async()=>{
  const counts=[],watch=()=>n=>{if(n!==undefined)counts.push(n)};
  const {root,ui,panel,env,calls,posts,showSource}=sourceFixture(watch);
  await showSource(update({improvementCount:0}));
  root.input.value='Unsaved focus';
  ui.sync();
  assert.equal(posts().length,1);
  calls.at(-1).finish(status({improvementCount:1}));
  await tick();
  assert.equal(root.input.value,'Unsaved focus');
  assert.equal(panel.focused,undefined);
  root.input.value='';
  ui.sync();
  posts().at(-1).finish(review({improvementCount:2}));
  calls.at(-1).finish(status({improvementCount:2}));
  await tick();
  assert.ok(root.buttons.has('review'));
  root.click('review');
  panel.click('reset');
  const before=calls.length;
  ui.sync();
  assert.equal(calls.length,before);
  root.click('back');
  const dismiss=root.click('dismiss');
  posts().at(-1).finish(update({improvementCount:1}));
  await dismiss;
  panel.click('cancel');
  const pause=panel.click('pause');
  calls.at(-1).finish(status({paused:true,improvementCount:0}));
  await pause;
  assert.deepEqual(counts,[0,1,2,2,1,0]);
  const pending=root.click('status');
  env.ticket='other';
  posts().at(-1).finish(review({improvementCount:3}));
  await pending;
  assert.equal(counts.at(-1),0);
});

test('passive source review refresh preserves a focused control, including a late response',async()=>{
  const {root,env,ui,calls,posts,showSource}=sourceFixture();
  await showSource(review());
  const focused=root.buttons.get('review');
  env.document.activeElement=focused;
  ui.sync();
  assert.equal(posts().length,1);
  assert.equal(root.buttons.get('review'),focused);
  calls.findLast(c=>c.route==='learning').finish(status());
  await tick();

  env.document.activeElement=null;
  ui.sync();
  assert.equal(posts().length,2);
  env.document.activeElement=focused;
  posts().at(-1).finish(review());
  calls.findLast(c=>c.route==='learning').finish(status());
  await tick();
  assert.equal(root.buttons.get('review'),focused);
  assert.ok(!focused.disabled);
});

test('general improvements use only Personal on the PC and send an optional focus or automatic preference',async()=>{
  for(const change of [d=>d.sourceImprovements=false,d=>d.pc=false,d=>d.offline=true,
    d=>d.workspace.project='space-'+'a'.repeat(24)]){
    const {env,ui,calls,root,posts}=sourceFixture();
    change(env.data);
    const pending=ui.mount();
    calls.at(-1)?.finish(status({profile:env.data.offline?'offline':'online'}));
    await pending;
    assert.equal(posts().length,0);
    assert.ok(!root.attached);
  }
  const {root,showSource,posts,panel}=sourceFixture();
  await showSource(update());
  assert.ok(root.attached);
  assert.match(root.html,/Improve Relay/);
  assert.match(root.html,/aria-pressed="true">Review &amp; Approve/);
  assert.match(root.html,/aria-pressed="false">Auto-Apply Verified Patches/);
  assert.match(panel.html,/What improved/);
  assert.equal(posts().length,1);
  const toggle=root.click('automatic');
  assert.deepEqual(posts().at(-1).body,{op:'automatic',enabled:true});
  posts().at(-1).finish(update({automatic:true}));
  await toggle;
  assert.match(root.html,/aria-checked="true"/);
  for(const goal of ['','  Fix text wrapping  ']){
    root.input.value=goal;
    const propose=root.click('propose');
    root.click('propose');
    assert.deepEqual(posts().at(-1).body,{op:'propose',goal:goal.trim()});
    posts().at(-1).finish(review());
    await propose;
    const dismiss=root.click('dismiss');
    assert.deepEqual(posts().at(-1).body,{op:'dismiss',id:review().id});
    posts().at(-1).finish(update());
    await dismiss;
  }
  assert.equal(posts().length,6);
  root.input.value='Make history faster';
  const busy=root.click('propose');
  posts().at(-1).reject(Error('Finish current jobs, pending reviews and Talk before updating Relay.'));
  await busy;
  assert.match(root.html,/Finish current jobs/);
  const refresh=root.click('status');
  posts().at(-1).finish(update());
  await refresh;
  assert.equal(root.input.value,'Make history faster');
});

test('general source approval shows the full escaped diff, rechecks the review and posts its ID once',async()=>{
  const {root,posts,showSource,timers}=sourceFixture();
  const proposal=review({diff:review().diff+'\n'+'x'.repeat(32000)+'\n+last line'});
  await showSource(proposal);
  assert.match(root.html,/Use &lt;b&gt;local/);
  assert.ok(!root.buttons.has('approve'));
  root.click('review');
  assert.equal(root.focused,'preview');
  assert.match(root.html,/&lt;\/code&gt;&lt;img src=x&gt;/);
  assert.match(root.html,/\+last line/);
  assert.doesNotMatch(root.html,/<img/);
  assert.match(root.html,/Windows account privileges/);
  assert.match(root.html,/Windows sandbox/);
  assert.match(root.html,/local Git checkpoint/);
  root.click('back');
  assert.equal(root.focused,'review');
  assert.equal(posts().length,1);
  root.click('review');
  const confirm=root.click('approve');
  root.click('approve');
  assert.deepEqual(posts().at(-1).body,{op:'status'});
  posts().at(-1).finish(proposal);
  await tick();
  assert.deepEqual(posts().at(-1).body,{op:'approve',id:proposal.id});
  assert.equal(posts().length,3);
  posts().at(-1).finish(update({state:'testing',id:proposal.id}));
  await confirm;
  assert.match(root.html,/Running tests/);
  assert.equal(timers.size,1);
  const poll=[...timers][0]();
  assert.deepEqual(posts().at(-1).body,{op:'status'});
  posts().at(-1).finish(update({state:'restarting'}));
  await poll;
  assert.ok(!root.buttons.has('cancel'));
  assert.match(root.html,/Reload this page/);
  const restart=[...timers][0]();
  posts().at(-1).reject(Error('PRIVATE'));
  await restart;
  assert.equal(timers.size,0);
  assert.match(root.html,/may be restarting/);
  assert.doesNotMatch(root.html,/PRIVATE/);
  assert.equal(posts().filter(p=>p.body.op==='approve').length,1);
});

test('source explanations show the action, change, purpose and affected lines before approval and after install',async()=>{
  const {root,showSource}=sourceFixture();
  const record=review({summary:'Do not repeat this summary.',explanation:explanation({
    purpose:'Avoid a second wait. <img>',files:[{path:'web/app.js',added:4,removed:2},{path:'web/<b>.css',added:3,removed:0}]})});
  const check=(installed=false)=>{
    assert.match(root.html,installed?/What Relay did.*What changed/:/What Relay will do.*What will change/);
    assert.match(root.html,/Use &lt;b&gt;local.*Read the previous answer.*Why it matters.*Avoid a second wait. &lt;img&gt;/);
    assert.match(root.html,/Files affected.*web\/app.js.*\+4 added.*−2 removed.*web\/&lt;b&gt;.css.*\+3 added.*−0 removed/);
    assert.doesNotMatch(root.html,/Do not repeat this summary|<img>|<b>/);
  };
  await showSource(record);
  check();
  root.click('review');
  check();
  assert.ok(root.html.indexOf('Why it matters')<root.html.indexOf('Approve &amp; install'));
  await showSource({...record,state:'active',canRollback:true});
  check(true);
});

test('source approval rejects missing, malformed or changed explanations',async()=>{
  const {root,showSource,posts}=sourceFixture();
  const file=explanation().files[0];
  for(const invalid of [null,undefined,explanation({purpose:''}),explanation({action:0}),explanation({change:' '}),
      explanation({change:'x'.repeat(401)}),explanation({purpose:explanation().action}),
      ...[[],[null],[file,file],[{...file,removed:-1}],[{...file,added:1.5}],[{...file,path:''}]].map(files=>explanation({files}))]){
    await showSource(review({explanation:invalid}));
    assert.deepEqual([...root.buttons.keys()],['status']);
  }
  for(const change of [{purpose:'Changed reason'},{action:'Other action'},{change:'Different code'},
      {files:[{...file,added:2}]}]){
    await showSource(review());
    root.click('review');
    const pending=root.click('approve');
    posts().at(-1).finish(review({explanation:explanation(change)}));
    await pending;
    assert.match(root.html,/Review it again/);
    assert.ok(posts().every(c=>c.body.op==='status'));
  }
});

test('general source controls reject stale reviews and malformed records, and confirm profile rollback',async()=>{
  const {showSource,root,posts}=sourceFixture();
  for(const extra of [{id:''},{summary:''},{diff:''},{diff:null},{state:'constructor'},
    {diff:'x'.repeat(65537)},{canRollback:'true'},{automatic:null}]){
    await showSource(review(extra));
    assert.deepEqual([...root.buttons.keys()],['status']);
    assert.match(root.html,/role="alert"/);
  }
  for(const extra of [{summary:'Another change'},{id:'b'.repeat(64)},{diff:'+different'}]){
    await showSource(review());
    root.click('review');
    const confirm=root.click('approve');
    posts().at(-1).finish(review(extra));
    await confirm;
    assert.match(root.html,/Review it again/);
    assert.ok(posts().every(c=>c.body.op==='status'));
  }
  const active=update({state:'active',canRollback:true,id:'c'.repeat(64),diff:review().diff});
  await showSource(active);
  assert.match(root.html,/View installed changes/);
  assert.match(root.html,/&lt;img src=x&gt;/);
  root.click('undo');
  assert.match(root.html,/previous code and its profile backup/);
  assert.match(root.html,/separate backup/);
  assert.equal(root.focused,'back');
  const rollback=root.click('rollback');
  posts().at(-1).finish(active);
  await tick();
  assert.deepEqual(posts().at(-1).body,{op:'rollback',id:active.id});
  posts().at(-1).finish(update({state:'reverted',message:'Restored <p>previous</p>'}));
  await rollback;
  assert.match(root.html,/Rolled back.*Restored &lt;p&gt;/);
  assert.ok(!root.buttons.has('undo'));
});

test('general improvement cancellation, navigation and session changes drop pending work without replay',async()=>{
  for(const state of ['generating','testing']){
    const {showSource,root,posts,timers,ui}=sourceFixture();
    const value=update({state,id:'d'.repeat(64)});
    await showSource(value);
    assert.equal(timers.size,1);
    const cancel=root.click('cancel');
    assert.deepEqual(posts().at(-1).body,{op:'cancel',id:value.id});
    assert.equal(timers.size,0);
    ui.cleanup();
    assert.ok(posts().at(-1).signal.aborted);
    posts().at(-1).finish(review());
    await cancel;
    assert.ok(!root.attached);
    assert.equal(root.onclick,null);
    assert.equal(timers.size,0);
  }
  for(const change of [e=>e.ticket='',e=>e.data.sourceImprovements=false,e=>e.data.workspace.version++]){
    const {env,root,posts,showSource}=sourceFixture();
    await showSource(review());
    root.click('review');
    const approve=root.click('approve');
    change(env);
    posts().at(-1).finish(review());
    await approve;
    assert.ok(!root.attached);
    assert.equal(posts().length,2);
  }
});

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

test('review progress puts private suggestions first and separates unknowns and reminder results',async()=>{
  const {show,panel,calls}=fixture();
  await show(status({reviewProgress:[]}));
  assert.match(panel.html,/Relay checks arithmetic.*suggests a program change/);
  assert.match(panel.html,/How can you improve yourself/);
  assert.doesNotMatch(panel.html,/Practice only/);
  const unknown=progress({mode:'agent',firstPass:0,corrected:0,unresolved:0,reminded:0,
    passedWithReminder:0,recentMisses:0,recentChecked:0,suggestion:null});
  await show(status({reviewSkills:['expression'],reviewProgress:[unknown,progress()]}));
  assert.match(panel.html,/Review reminders/);
  assert.match(panel.html,/Chat · multi-step arithmetic.*Agent · multi-step arithmetic/);
  assert.match(panel.html,/2 of 4 passed on the first try/);
  assert.match(panel.html,/1 corrected · 1 unresolved · 1 unknown/);
  assert.match(panel.html,/With a reminder, 1 of 2 passed on the first try/);
  assert.match(panel.html,/2 of the last 4/);
  assert.match(panel.html,/Check parentheses first\..*<summary>.*Calculate \(8 \+ 4\) \* 3\..*36/);
  assert.match(panel.html,/private.*approval/);
  assert.match(panel.html,/No graded attempts yet/);
  assert.doesNotMatch(panel.html,/No practice case|0 of 0|data-learning="apply"/);
  assert.deepEqual(calls.map(c=>c.body.op),['status','status']);
  await show(status({reviewProgress:[progress({suggestion:null,firstPass:3,recentChecked:5})]}));
  assert.doesNotMatch(panel.html,/suggested change|No practice case|Check parentheses/i);
});

test('project suggestions explain the action and purpose before and during approval',async()=>{
  const {show,panel,calls}=fixture();
  const suggestion={...progress().suggestion,action:'Use the <calculator>.',purpose:'Avoid a wrong answer & save time.'};
  const state=idea=>proposal({reviewProgress:[progress({suggestion:idea})]});
  await show(state(suggestion));
  const check=()=>assert.match(panel.html,
    /What Relay will do.*Use the &lt;calculator&gt;.*What will change.*Check parentheses.*Why it matters.*Avoid a wrong answer &amp; save time/);
  check();
  panel.click('approve_code:'+codeChange().id);
  check();
  const pending=panel.click('confirm');
  calls.at(-1).finish(state({...suggestion,purpose:'New reason.'}));
  await pending;
  assert.match(panel.html,/Learning status changed/);
  assert.ok(calls.every(c=>c.body.op==='status'));
  await show(state({...suggestion,action:null}));
  assert.ok(!panel.buttons.has('approve_code:'+codeChange().id));
  await show(state(progress().suggestion));
  assert.match(panel.html,/Check parentheses/);
  assert.doesNotMatch(panel.html,/undefined|Why it matters/);
});

test('code approval previews the exact function, tests and scope and sends only the reviewed ID once',async()=>{
  const {show,panel,calls}=fixture();
  const change=codeChange({source:'def improve(plan, draft):\n    return "</code><img>"'});
  const other=codeChange({mode:'agent',id:'b'.repeat(64)});
  const v=proposal({reviewProgress:[progress({mode:'agent'}),progress()],codeChanges:[other,change]});
  const op='approve_code:'+change.id;
  await show(v);
  assert.match(panel.html,/Review code/);
  assert.doesNotMatch(panel.html,/Approve &amp; test|def improve/);
  panel.click(op);
  assert.equal(calls.length,1);
  assert.match(panel.html,/Chat · multi-step arithmetic/);
  assert.match(panel.html,/this project.*model settings/);
  assert.match(panel.html,/def improve\(plan, draft\):\n    return "&lt;\/code&gt;&lt;img&gt;"/);
  assert.doesNotMatch(panel.html,/<img>|return plan\.arithmetic/);
  assert.match(panel.html,/Calculate \(8 \+ 4\) \* 3\..*36/);
  assert.match(panel.html,/rolls back automatically/i);
  assert.match(panel.html,/Approve &amp; test/);
  panel.click('cancel');
  assert.equal(panel.focused,op);
  assert.equal(calls.length,1);
  panel.click(op);
  const pending=panel.click('confirm');
  panel.click('confirm');
  assert.deepEqual(calls[1].body,{op:'status'});
  calls[1].finish(v);
  await tick();
  assert.deepEqual(calls[2].body,{op:'approve_code',id:change.id});
  const active=codeChange({...change,state:'active',id:'c'.repeat(64),passed:9});
  calls[2].finish(proposal({codeChanges:[active]}));
  await pending;
  assert.equal(calls.length,3);
  assert.match(panel.html,/9 checks passed/);
  assert.match(panel.html,/Code tested and activated/);
  assert.ok(panel.buttons.has('rollback_code:'+active.id));
  assert.doesNotMatch(panel.html,/Check parentheses first|Review code|Approve &amp; test/);
});

test('active code can roll back after pausing and losing the supporting suggestion',async()=>{
  const {show,panel,calls}=fixture();
  const active=codeChange({state:'active',passed:8});
  const v=proposal({reviewProgress:[],paused:true,codeChanges:[active]});
  await show(v);
  panel.click('rollback_code:'+active.id);
  assert.equal(calls.length,1);
  assert.match(panel.html,/built-in/);
  const pending=panel.click('confirm');
  calls[1].finish(v);
  await tick();
  assert.deepEqual(calls[2].body,{op:'rollback_code',id:active.id});
  calls[2].finish({...v,codeChanges:[codeChange({state:'reverted',reason:'Restored <b>original</b>',source:''})]});
  await pending;
  assert.match(panel.html,/Rolled back.*Restored &lt;b&gt;original/);
  assert.doesNotMatch(panel.html,/Review code|<b>original|rollback_code/);
});

test('approval needs current evidence and a matching review even when retrying a failed change',async()=>{
  const {show,panel,calls}=fixture();
  for(const patch of [{paused:true},{enabled:false},{unavailable:true},{reviewProgress:[]},
    {reviewProgress:[progress({mode:'agent'})]},{reviewProgress:[progress({suggestion:null})]}]){
    await show(proposal(patch));
    assert.doesNotMatch(panel.html,/Review code|approve_code/);
  }
  const failed=codeChange({state:'failed',reason:'Could not verify <img>'});
  await show(proposal({codeChanges:[failed]}));
  assert.match(panel.html,/Could not verify &lt;img&gt;/);
  assert.doesNotMatch(panel.html,/<img>/);
  assert.ok(panel.buttons.has('approve_code:'+failed.id));
  panel.click('approve_code:'+failed.id);
  const checking=panel.click('confirm');
  calls.at(-1).finish(proposal({codeChanges:[{...failed,source:failed.source+'# new'}]}));
  await checking;
  assert.match(panel.html,/Learning status changed/);
  assert.ok(calls.every(c=>c.body.op==='status'));
  await show(proposal({codeChanges:[failed]}));
  panel.click('approve_code:'+failed.id);
  const retry=panel.click('confirm');
  calls.at(-1).finish(proposal({codeChanges:[failed]}));
  await tick();
  const rejected={...failed,id:'d'.repeat(64),reason:'Tests did not pass.'};
  calls.at(-1).finish(proposal({codeChanges:[rejected]}));
  await retry;
  assert.match(panel.html,/Tests did not pass/);
  assert.match(panel.html,/role="alert"/);
  assert.ok(panel.buttons.has('approve_code:'+rejected.id));
  assert.doesNotMatch(panel.html,/Code tested and activated|rollback_code/);
});

test('invalid code change records cannot create controls or insert HTML',async()=>{
  const {show,panel}=fixture();
  for(const codeChanges of [null,{},[null],[codeChange(),codeChange()],...[
      {id:'<img>'},{state:'activate'},{kind:'constructor'},{mode:'all'},{passed:101},
      {source:''},{source:null},{source:'x'.repeat(4097)},{reason:'X'.repeat(301)}
    ].map(p=>[codeChange(p)])]){
    await show(proposal({codeChanges}));
    assert.match(panel.html,/role="alert"/);
    assert.doesNotMatch(panel.html,/<img>/);
    assert.deepEqual([...panel.buttons.keys()],['status']);
  }
});

test('invalid review totals and hidden project results fail closed while suggestion text stays inert',async()=>{
  const {show,panel,env}=fixture();
  const suggestion={change:'<img onerror=run()>',example:'</summary><button>Test</button>',expected:'A & B'};
  await show(status({reviewProgress:[progress({suggestion})]}));
  assert.match(panel.html,/&lt;img.*&lt;button&gt;.*A &amp; B/);
  assert.doesNotMatch(panel.html,/<img|<button>Test/);
  for(const reviewProgress of [null,{},[null],[progress(),progress()],...[
      {kind:'constructor'},{mode:'other'},{unknown:62},{corrected:-1},{unresolved:false},
      {reminded:5},{passedWithReminder:3},{recentChecked:5},{recentMisses:1},{recentMisses:3},
      {suggestion:{}},{suggestion:{...suggestion,expected:'X'.repeat(301)}}].map(p=>[progress(p)])]){
    await show(status({reviewProgress}));
    assert.match(panel.html,/role="alert"/);
    assert.deepEqual([...panel.buttons.keys()],['status']);
  }
  env.data.workspace.memory=false;
  await show(status({memory:false,reviewProgress:[progress()]}));
  assert.match(panel.html,/role="alert"/);
  assert.doesNotMatch(panel.html,/Check parentheses/);
});

test('a new review result during reset cancels the change and refreshes the evidence',async()=>{
  const {show,panel,calls}=fixture();
  await show(status({reviewProgress:[progress()]}));
  panel.click('reset');
  assert.match(panel.html,/review results and suggestions/);
  const checking=panel.click('confirm');
  calls.at(-1).finish(status({reviewProgress:[progress({unknown:2})]}));
  await checking;
  assert.match(panel.html,/2 unknown.*Learning status changed/);
  assert.deepEqual(calls.map(c=>c.body.op),['status','status']);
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
