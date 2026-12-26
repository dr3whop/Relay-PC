// Local fake API, clock and DOM only. No real provider or browser.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const code=readFileSync(join(__dirname, '..', 'web','github-issues.js'),'utf8');
const id='1'.repeat(24),repository='example/reader',repositoryId=789,appId=456,epoch=1830000000;
const disconnected={state:'disconnected',appId};
const pending={state:'pending',appId,id,repository,repositoryId,readOnly:true,account:null,expires:epoch+300,
  lastRead:null,retryAfter:5};
const signIn={...pending,userCode:'TEST-1234',verificationUri:'https://github.com/login/device'};
const connected={...pending,state:'connected',account:'example-user',retryAfter:0,expires:epoch+3600};
const item={number:14,state:'open',title:'Read a summary',updated:'2026-05-04T12:13:14Z'};
const list={...connected,lastRead:epoch,issues:[item],truncated:false};

function fixture(initial=disconnected){
  const state={calls:[],elements:[],timers:new Map(),now:epoch*1000,nodes:{},replies:{
    status:initial,begin:signIn,poll:connected,issues:list,clear:connected,disconnect:disconnected,cancel:disconnected
  }};
  const dialog={open:false};
  const $=id=>state.nodes[id];
  class Clock extends Date {static now(){return state.now}}
  const window={
    addEventListener(name,fn){this[name]=fn},
    removeEventListener(name,fn){if(this[name]===fn)delete this[name]}
  };
  function control(tag){
    return {tag,value:'',hidden:false,disabled:false,textContent:'',children:[],
      set innerHTML(_){assert.fail('HTML injection')},
      replaceChildren(...children){this.children=children},appendChild(node){this.children.push(node)},
      setAttribute(key,value){this[key]=value}};
  }
  function popup(title,html,tag){
    assert.equal(title,'GitHub issues');assert.equal(tag,'github');
    state.markup=html;
    env.liveDialog=tag;dialog.open=true;state.nodes={dialog};
    for(const [,tag,key,attrs] of html.matchAll(/<(\w+) [^>]*?id="(\w+)"([^>]*)>/g)){
      state.nodes[key]=control(tag);
      $(key).hidden=attrs.includes('hidden');
    }
  }
  let random=0;
  const env=state.env={$,popup,window,AbortController,Date:Clock,
    data:{pc:true,offline:false,github:true,workspace:{project:'owner',version:0},draftScope:'one'},
    ticket:'service-user',liveDialog:'',pageGeneration:3,changingProject:false,
    document:{createElement(tag){const el=control(tag);state.elements.push(el);return el}},
    closePop(){dialog.open=false;env.liveDialog='';state.ui.cleanup()},
    crypto:{getRandomValues(bytes){return bytes.fill(++random)}},
    setTimeout(fn,ms){state.timers.set(fn,state.now+ms);return fn},
    clearTimeout(fn){state.timers.delete(fn)},
    async api(route,body,blob,signal){
      assert.equal(route,'github');assert.ok(!blob);
      state.calls.push({body:JSON.parse(JSON.stringify(body)),signal});
      const reply=state.replies[body.op];
      if(reply instanceof Error)throw reply;
      return reply;
    }};
  for(const key of ['fetch','localStorage','sessionStorage','console']){
    Object.defineProperty(env,key,{get(){throw Error('Forbidden '+key)}});
  }
  state.ui=vm.runInNewContext(code+'\nsetupGitHubIssues()',env);
  function tick(seconds){
    state.now+=seconds*1000;
    for(const [fn,at] of [...state.timers])if(at<=state.now&&state.timers.delete(fn))fn();
  }
  function begin(repo=repository,num=String(repositoryId)){
    $('githubRepo').value=repo;$('githubRepoId').value=num;
    return $('githubBegin').onclick();
  }
  return Object.assign(state,{$,dialog,open:state.ui.open,tick,begin,ops:()=>state.calls.map(c=>c.body.op)});
}

test('GitHub opens only local status on an opted-in Personal online PC',async()=>{
  for(const change of [f=>{f.env.ticket=''},f=>{f.env.data.pc=false},f=>{f.env.data.github=false},
    f=>{f.env.data.github='true'},f=>{f.env.data.offline=true},f=>{f.env.changingProject=true},
    f=>{f.env.data.workspace.project='other'},f=>{f.env.data=null}]){
    const f=fixture();change(f);await f.open();
    assert.deepEqual(f.calls,[]);assert.equal(f.dialog.open,false);
  }
  const f=fixture();await f.open();
  assert.deepEqual(f.ops(),['status']);
  assert.match(f.$('githubApp').textContent,/456/);
  assert.equal(f.$('githubSetup').hidden,false);
  assert.doesNotMatch(f.markup,/href=|src=|https?:/);
  assert.equal(f.timers.size,0);
  const unconfigured=fixture(new Error('Configure the public GitHub App ID and client ID before connecting.'));
  await unconfigured.open();
  assert.match(unconfigured.$('githubError').textContent,/public GitHub App ID and client ID/);
  assert.equal(unconfigured.$('githubSetup').hidden,true);
  assert.deepEqual(unconfigured.ops(),['status']);
});

test('GitHub sign-in takes one explicit action per check and honors the new delay after slowdown',async()=>{
  const f=fixture(),{$}=f;await f.open();
  await f.begin();
  assert.deepEqual(f.calls[1].body,{op:'begin',repository,repositoryId,requestId:'01'.repeat(16)});
  assert.equal($('githubCode').textContent,signIn.userCode);
  assert.ok($('githubApp').textContent.includes(repository));
  const [anchor]=$('githubLink').children;
  assert.equal(anchor.tag,'a');assert.equal(anchor.href,'https://github.com/login/device');
  assert.equal(anchor.rel,'noopener noreferrer');assert.equal(anchor.target,'_blank');
  assert.ok($('githubPoll').disabled);
  await $('githubPoll').onclick();
  f.tick(6);
  assert.deepEqual(f.ops(),['status','begin']);
  assert.equal($('githubPoll').disabled,false);
  f.replies.poll={...pending,retryAfter:10};
  await $('githubPoll').onclick();
  assert.equal($('githubCode').textContent,signIn.userCode);
  f.tick(9);await $('githubPoll').onclick();
  assert.deepEqual(f.ops(),['status','begin','poll']);
  f.tick(2);
  f.replies.poll=connected;
  await $('githubPoll').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'poll',id});
  assert.equal($('githubCode').textContent,'');
  assert.deepEqual($('githubLink').children,[]);
  assert.ok($('githubStatus').textContent.includes(connected.account));
  assert.equal($('githubConnected').hidden,false);
  f.tick(120);
  assert.deepEqual(f.ops(),['status','begin','poll','poll']);
});

test('GitHub rejects links, paths and nonpositive or imprecise repository identifiers before begin',async()=>{
  const f=fixture();await f.open();
  for(const [repo,num] of [['https://github.com/a/b','1'],['owner/name.git','1'],['owner/..','1'],
    ['owner/a/b','3'],['owner/','8'],[repository,'1e2'],[repository,'0'],[repository,'-1'],
    [repository,'9007199254740992'],[repository,'1/2'],[repository,'']]){
    await f.begin(repo,num);
    assert.ok(f.$('githubError').textContent);
  }
  assert.deepEqual(f.ops(),['status']);
  await f.begin();await f.$('githubDisconnect').onclick();await f.begin();
  assert.notEqual(f.calls[1].body.requestId,f.calls[3].body.requestId);
});

test('GitHub issue summaries are inert text, deduplicated by validation and cleared with local activity',async()=>{
  const f=fixture(connected),{$}=f;await f.open();
  const title='<img src="https://other.invalid"> ghu_synthetic \u202e[link](javascript:0)';
  f.replies.issues={...list,issues:[{...item,title},{...item,state:'closed',number:19}],truncated:true};
  await $('githubRefresh').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'issues',id});
  assert.deepEqual(f.elements.map(n=>n.tag),['div','p','small','div','p','small']);
  const rows=$('githubResults').children;
  assert.equal(rows.length,2);
  assert.match(rows[0].children[0].textContent,/^<img src=/);
  assert.doesNotMatch(rows[0].children[0].textContent,/ghu_synthetic|\u202e/);
  assert.match(rows[1].children[0].children[0].textContent,/#19 · closed · 2026-05-04/);
  assert.match($('githubCount').textContent,/More/);
  assert.match($('githubActivity').textContent,/Last read/);
  await $('githubClear').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'clear',id});
  assert.deepEqual($('githubResults').children,[]);
  assert.equal($('githubConnected').hidden,false);
  assert.match($('githubActivity').textContent,/No recorded/);
  f.replies.issues={...list,issues:[]};
  await $('githubRefresh').onclick();
  assert.match($('githubCount').textContent,/No issues/);
  await $('githubDisconnect').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'disconnect',id});
  assert.equal($('githubSetup').hidden,false);
  assert.equal(f.timers.size,0);
});

test('GitHub refuses unexpected verification URLs, codes, repository substitutions and non-read-only states',async()=>{
  for(const bad of [{verificationUri:signIn.verificationUri+'?other'}, {userCode:'<script>'},
    {readOnly:false},{appId:455},{repository:'other/reader'},{repositoryId:2},{id:'file:///other'},
    {expires:epoch-1},{retryAfter:NaN}]){
    const f=fixture();await f.open();
    f.replies.begin={...signIn,...bad};await f.begin();
    assert.ok(f.$('githubError').textContent);
    assert.equal(f.$('githubCode').textContent,'');
    assert.deepEqual(f.elements,[]);
    assert.deepEqual(f.ops(),['status','begin','cancel']);
  }
});

test('GitHub refuses malformed or mixed-account lists and never prints provider errors',async()=>{
  for(const bad of [{...list,id:'a'.repeat(24)},{...list,account:'different'},{...list,repositoryId:3},
    {...list,issues:[item,item]},{...list,issues:[{...item,title:'x'.repeat(257)}]},
    {...list,issues:[{...item,updated:'2025-02-30T00:00:00Z'}]},{...list,issues:[{...item,state:'bad'}]},
    {...list,issues:Array(13).fill(item)},new Error('provider ghu_private content')]){
    const f=fixture(connected),{$}=f;await f.open();await $('githubRefresh').onclick();
    f.replies.issues=bad;
    await $('githubRefresh').onclick();
    assert.deepEqual($('githubResults').children,[]);
    assert.ok($('githubError').textContent);
    assert.doesNotMatch($('githubError').textContent,/private|provider/);
    assert.equal($('githubRetry').hidden,false);
    await $('githubRetry').onclick();
    assert.equal(f.ops().at(-1),'status');
  }
});

test('GitHub close during a delayed begin cancels just that request and ignores late private data',async()=>{
  const f=fixture(),{$}=f;await f.open();
  let resolve;
  f.replies.begin=new Promise(done=>{resolve=done});
  const task=f.begin();await f.begin();
  $('githubClose').onclick();
  assert.equal(f.dialog.open,false);
  assert.deepEqual(f.ops(),['status','begin','cancel']);
  assert.deepEqual(f.calls[2].body,{op:'cancel',requestId:f.calls[1].body.requestId});
  assert.equal(f.calls[1].signal.aborted,true);
  resolve(signIn);await task;
  assert.equal($('githubCode').textContent,'');
  assert.equal($('githubRepo').value,'');
  assert.equal($('githubApp').textContent,'');
  assert.deepEqual(f.elements,[]);
});

test('GitHub pending sign-in is cleared on close while a connected account needs explicit disconnect',async()=>{
  const f=fixture();await f.open();await f.begin();
  f.env.window.pagehide();
  assert.deepEqual(f.calls.at(-1).body,{op:'disconnect',id});
  assert.equal(f.timers.size,0);
  assert.equal(f.$('githubCode').textContent,'');
  assert.deepEqual(f.$('githubLink').children,[]);
  const g=fixture(connected);await g.open();await g.$('githubRefresh').onclick();
  g.ui.cleanup();g.ui.cleanup();
  assert.deepEqual(g.ops(),['status','issues']);
  assert.equal(g.$('githubStatus').textContent,'');
  assert.deepEqual(g.$('githubResults').children,[]);
  assert.equal(g.timers.size,0);
});

test('GitHub connection expiry removes private UI with no automatic requests and no code recovery',async()=>{
  const f=fixture(pending),{$}=f;await f.open();
  assert.equal($('githubCode').textContent,'');
  assert.deepEqual($('githubLink').children,[]);
  f.tick(310);
  assert.match($('githubStatus').textContent,/expired/);
  assert.equal($('githubPending').hidden,true);
  assert.deepEqual(f.ops(),['status']);
  f.replies.status=connected;
  await $('githubRetry').onclick();await $('githubRefresh').onclick();
  f.tick(3600);
  assert.deepEqual(f.ops(),['status','status','issues']);
  assert.deepEqual($('githubResults').children,[]);
  assert.equal($('githubApp').textContent,'');
});

test('GitHub disconnect wins against a pending read without double refresh or late display',async()=>{
  const f=fixture(connected),{$}=f;await f.open();
  let resolve;
  f.replies.issues=new Promise(done=>{resolve=done});
  const task=$('githubRefresh').onclick();
  await $('githubRefresh').onclick();
  await $('githubDisconnect').onclick();
  resolve(list);await task;
  assert.deepEqual(f.ops(),['status','issues','disconnect']);
  assert.equal(f.calls[1].signal.aborted,true);
  assert.deepEqual($('githubResults').children,[]);
  assert.equal($('githubSetup').hidden,false);
});

test('GitHub stale session, navigation and project changes suppress in-flight results',async()=>{
  for(const change of [f=>{f.env.ticket='other'},f=>{f.env.data.workspace.version++},
    f=>{f.env.pageGeneration++},f=>{f.env.data=null},f=>{f.env.liveDialog='settings'},
    f=>{f.env.data.github=false},f=>{f.env.data.draftScope='other'}]){
    const f=fixture(connected),{$}=f;await f.open();
    let resolve;
    f.replies.issues=new Promise(done=>{resolve=done});
    const task=$('githubRefresh').onclick();
    change(f);resolve(list);await task;
    assert.deepEqual(f.ops(),['status','issues']);
    assert.deepEqual($('githubResults').children,[]);
    assert.equal($('githubStatus').textContent,'');
    assert.equal(f.timers.size,0);
  }
});
