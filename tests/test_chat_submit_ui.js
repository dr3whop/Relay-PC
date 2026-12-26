"use strict";

const assert = require('node:assert/strict');
const {test} = require('node:test');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {webcrypto} = require('node:crypto');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '..', 'web', 'app.js'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));
const prompt = 'make me a song about country living';
const ticket = {id:'song', topic:'country'};
const aceError = 'ACE Music needs more free GPU memory.';
const now = Date.now() / 1000;
const musicJob = {
  ...ticket, mode:'music', created:now, modified:now, due:now,
  files:[], events:[], prompt
};

async function browser() {
  const ids = new Map(), listeners = new Map(), timers = new Map();
  const requests = [];
  const storage = new Map([['relay.device','test-session']]);
  let focus;
  function element(id='') {
    let html = '', parent;
    const children = new Set();
    return {
      value:'', textContent:'', dataset:{}, classList:{toggle(){}, add(){}, remove(){}},
      get innerHTML(){return html},
      set innerHTML(value){this.replaceChildren();html=value},
      get isConnected(){return !!parent},
      setParent(node){parent=node},
      insertAdjacentHTML(where, markup){html=where==='afterbegin'?markup+html:html+markup},
      appendChild(node){node.remove();children.add(node);node.setParent(this)},
      remove(){parent?.forget(this);parent=null},
      forget(node){children.delete(node)},
      replaceChildren(){for(const node of children)node.remove();html=''},
      contents(){return html+[...children].map(node=>node.contents()).join('')},
      closest(){return this}, replaceWith(){}, setAttribute(){},
      focus(){focus=id}, addEventListener(name, handler){this[name]=handler}
    };
  }
  function byId(id) {
    if(!ids.has(id))ids.set(id,element(id));
    return ids.get(id);
  }
  const server = {
    home:{pc:true, autoRoute:true, autoComfy:true, aceMusic:true, model:'Ora',
      items:[], topics:[], files:[], notes:[], workflows:[], desktopEpoch:'current'},
    thread:[],
    submit:() => ({ok:true, json:async()=>ticket}),
    progress:{...musicJob, state:'running', stage:'Checking ACE Music on this PC'}
  };
  vm.runInNewContext(source,{
    document:{
      getElementById:byId, createElement:()=>element(),
      querySelectorAll:()=>[], querySelector:()=>null,
      addEventListener:(name, handler)=>listeners.set(name,handler)
    },
    localStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value),
      removeItem:key=>storage.delete(key)},
    location:{hostname:'127.0.0.1',hash:''}, navigator:{},
    addEventListener(){}, matchMedia:()=>({matches:true}), glyphs:{}, URLSearchParams, AbortController,
    crypto:webcrypto, requestAnimationFrame(){}, cancelAnimationFrame(){},
    setTimeout(fn, delay){timers.set(fn,delay);return fn},
    clearTimeout(fn){timers.delete(fn)},
    setupDictation:()=>({cancel(){}}),
    setupConnections:()=>({coding:()=>true,open:async codeOnly=>{server.codeOnly=codeOnly}}),
    setupLinks:()=>({ids:()=>[], chips:()=>'', badges:()=>'', reset(){}, restore(){}}),
    setupAccess:()=>({request:()=>({draft:'unused',targets:[]}), chips:()=>'', reset(){}, restore(){}}),
    async fetch(path, {body}){
      const route=path.split('/').at(-1);
      requests.push({route,body:JSON.parse(body)});
      if(route==='submit')return server.submit();
      const response={home:server.home, models:{models:['Ora']},
        thread:{messages:server.thread}, progress:server.progress}[route];
      assert.ok(response, path);
      return {ok:true,json:async()=>structuredClone(response)};
    }
  });
  await settle();
  return {
    byId, server, requests,
    page:()=>byId('page').contents(),
    focused:()=>focus,
    click(action,id){
      return listeners.get('click')({target:{closest:()=>({dataset:{do:action,id}})}});
    },
    poll(){
      const callback=[...timers.keys()].find(fn=>fn.name==='pulse');
      assert.ok(callback);
      timers.delete(callback);
      return callback();
    },
    enter(){
      let prevented=false;
      byId('prompt').keydown({key:'Enter',preventDefault(){prevented=true}});
      assert.equal(prevented,true);
    }
  };
}

test('Enter clears the welcome composer and keeps the chat through empty reads and a terminal ACE Music failure',async()=>{
  const ui=await browser();
  let acknowledge;
  ui.server.submit=()=>new Promise(resolve=>{acknowledge=resolve});
  assert.match(ui.page(),/id="greeting"/);
  ui.byId('prompt').value=prompt;
  ui.enter();
  assert.equal(ui.byId('prompt').value,'');
  assert.doesNotMatch(ui.page(),/id="greeting"/);
  assert.match(ui.page(),/make me a song about country living[\s\S]*Thinking/);
  const request=ui.requests.find(({route})=>route==='submit').body;
  assert.deepEqual(Object.keys(request).sort(),['autoRoute','mode','prompt','requestId','topic']);
  assert.equal(request.autoRoute,true);

  acknowledge({ok:true,json:async()=>ticket});
  await settle();
  assert.match(ui.page(),/make me a song about country living/);
  assert.equal(ui.byId('send').disabled,true);
  await ui.poll();
  assert.doesNotMatch(ui.page(),/id="greeting"/);

  ui.server.thread=[{...musicJob,state:'running'}];
  await ui.poll();
  assert.equal((ui.page().match(/make me a song about country living/g)||[]).length,1);
  await ui.poll();
  assert.match(ui.byId('runStage').textContent,/Checking ACE Music/);
  ui.server.progress={...musicJob,state:'failed'};
  ui.server.thread=[{...musicJob,state:'failed',error:aceError}];
  await ui.poll();
  assert.match(ui.page(),/make me a song about country living[\s\S]*ACE Music needs more free GPU memory/);
  assert.doesNotMatch(ui.page(),/id="greeting"/);
  assert.equal(ui.byId('prompt').value,'');
  assert.equal(ui.byId('send').disabled,false);
});

test('A rejected submit keeps the user message and an inline error visible across polling',async()=>{
  const ui=await browser();
  ui.server.submit=()=>({ok:false,json:async()=>({error:aceError})});
  ui.byId('prompt').value=prompt;
  ui.enter();
  await settle();
  await ui.poll();
  assert.match(ui.page(),/make me a song about country living[\s\S]*role="alert">ACE Music needs more free GPU memory/);
  assert.doesNotMatch(ui.page(),/id="greeting"/);
  assert.equal(ui.byId('prompt').value,prompt);
});

test('Capability pills toggle a focused composer selection and send explicitly to the selected tool',async()=>{
  const choices=[
    ['create','docx','Create a document'],
    ['analyze','chat','Analyze a file'],
    ['pc','agent','Run a PC task'],
    ['comfy','comfy','Create an image or video'],
    ['music','music','Create music']
  ];
  for(const [id,mode,label] of choices){
    const ui=await browser();
    ui.server.thread=[{...musicJob,mode,state:'done',answer:'Ready.'}];
    ui.byId('prompt').value=prompt;
    await ui.click('capability',id);
    assert.match(ui.byId('chips').innerHTML,new RegExp('capability-chip[^>]+>.*'+label));
    assert.match(ui.byId('below').innerHTML,new RegExp('data-id="'+id+'"\\s+aria-pressed="true"'));
    assert.equal(ui.focused(),'prompt');
    assert.equal(ui.byId('prompt').value,prompt);
    await ui.click('capability',id);
    assert.doesNotMatch(ui.byId('chips').innerHTML,/capability-chip/);
    await ui.click('capability',id);
    await ui.click('send');
    const {body}=ui.requests.find(({route})=>route==='submit');
    assert.equal(body.mode,mode);
    assert.equal(body.autoRoute,undefined);
    if(id==='music')assert.equal(body.musicSeconds,30);
    if(id==='comfy')assert.equal(body.option,'auto-image');
    assert.match(ui.page(),/Ready\./);
  }
});

test('Code capability sends the draft to the dedicated repository workflow',async()=>{
  const ui=await browser();
  ui.byId('prompt').value='Make invoice rounding easier to read.';
  await ui.click('capability','code');
  assert.match(ui.byId('chips').innerHTML,/Code &amp; self-improve/);
  assert.match(ui.byId('below').textContent,/choose a repository and Python file/);
  await ui.click('send');
  assert.equal(ui.server.codeOnly,true);
  assert.equal(ui.byId('prompt').value,'Make invoice rounding easier to read.');
  assert.ok(ui.requests.every(({route})=>route!=='submit'));
});

test('Plain Chat stays scoped to its conversation and sends without automatic routing',async()=>{
  const ui=await browser();
  ui.server.thread=[{...musicJob,mode:'chat',state:'done',answer:'Ready.'}];
  assert.match(ui.byId('mode').innerHTML,/Auto/);

  await ui.click('choose','plain-chat');
  assert.match(ui.byId('mode').innerHTML,/Chat/);
  ui.byId('prompt').value='Explain how a paper boat floats.';
  await ui.click('send');
  const {body}=ui.requests.find(({route})=>route==='submit');
  assert.equal(body.mode,'chat');
  assert.equal(body.autoRoute,undefined);

  await ui.click('new');
  assert.match(ui.byId('mode').innerHTML,/Auto/);
  await ui.click('chat',ticket.topic);
  assert.match(ui.byId('mode').innerHTML,/Chat/);
  await ui.click('choose','chat');
  assert.match(ui.byId('mode').innerHTML,/Auto/);
});
