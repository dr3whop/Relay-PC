// Node's simulated DOM exercises the actual mode picker, request and stop handlers.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const app=readFileSync(__dirname + '/../web/app.js','utf8');

function browser(overrides={}){
  const nodes={},events={},calls=[],saved={},mic=[];
  const server={liveEntire:'all-token',home:{liveDesktop:true,desktopEpoch:'boot',pc:true,items:[],topics:[],
    files:[],workflows:[],model:'local',...overrides},
    job:{id:'job',topic:'one',mode:'desktop',desktopLive:true,desktopGuide:true,liveWindow:'Editor <1>',
      state:'running',events:[],prompt:'Sample',files:[],created:1}};
  const el=id=>nodes[id]??={id,value:'',innerHTML:'',textContent:'',dataset:{},classList:{toggle(){},remove(){}},
    closest(selector){return selector==='.voice-picker'?el('voicePicker'):null},
    setAttribute(k,v){this[k]=v},insertAdjacentHTML(_,v){this.innerHTML+=v},
    addEventListener(k,v){this['on'+k]=v},showModal(){this.open=true},close(){this.open=false},
    focus(){this.focused=true},replaceChildren(){},appendChild(){},replaceWith(){}};
  const context=vm.createContext({
    document:{getElementById:el,addEventListener(k,v){events[k]=v},querySelectorAll:()=>[],
      createElement:()=>({remove(){}})},
    addEventListener(k,v){events['window'+k]=v},navigator:{},
    location:{hostname:'127.0.0.1',hash:''},matchMedia:()=>({matches:true}),
    localStorage:{getItem:k=>saved[k],setItem(k,v){saved[k]=v}},
    setTimeout(){},clearTimeout(){},URLSearchParams,AbortController,glyphs:{},
    setupDictation:()=>({cancel(){},start(field){mic.push(field.id)}}),
    setupLinks:()=>({reset(){},restore(){},ids:()=>[],chips:()=>'',badges:()=>''}),
    setupAccess:()=>({reset(){},restore(){},request:()=>({targets:[]}),chips:()=>''}),
    async fetch(path,options){
      const body=JSON.parse(options.body);
      calls.push({path,body});
      let result;
      if(path==='/api/desktop_windows')result={windows:server.windows??[{name:'Editor <1>',id:'token'}],liveEntire:server.liveEntire};
      else if(path==='/api/submit'){
        if(server.reject)return {ok:false,json:async()=>({error:'Expired'})};
        result={topic:'one'};
      }else if(path==='/api/thread')result={messages:[server.job],desktopAccess:server.grant};
      else if(path==='/api/home')result=server.home;
      else if(path==='/api/action'){
        if(!server.ignoreStop)server.job.state='cancelled';
        if(server.beforeStop)await server.beforeStop();
        if(server.stopError)throw Error('Already stopped');
        result={};
      }else throw Error(path);
      return {ok:true,json:async()=>structuredClone(result)};
    },home:server.home
  });
  vm.runInContext(app+"\nticket='local';data=home;",context);
  const click=(action,id='')=>events.click({target:{closest:()=>({dataset:{do:action,id}})}});
  async function pick(){
    await click('choose','live');
    await el('desktopWindows').onclick({target:{closest:()=>({dataset:{window:'0'}})}});
  }
  const sent=()=>calls.filter(c=>c.path==='/api/submit').map(c=>c.body);
  return {server,el,mic,calls,click,pick,sent,saved,context};
}

test('Live Desktop needs a capable local Personal session and never restores a grant',async()=>{
  for(const settings of [{pc:false},{offline:true},{desktopEpoch:''},{liveDesktop:false},{workspace:{project:'other'}}]){
    const {el,click,calls}=browser(settings);
    await click('modes');
    assert.doesNotMatch(el('dialogbody').innerHTML,/data-id="live"/);
    await click('choose','live');
    assert.equal(calls.length,0);
  }
});

test('Guide is the default, Enter only focuses Start and live flags are ephemeral',async()=>{
  const {el,click,pick,sent,saved}=browser();
  await click('modes');
  assert.match(el('dialogbody').innerHTML,/Live Desktop/);
  await pick();
  assert.doesNotMatch(el('dialogbody').innerHTML,/desktopEntire|desktopRemember/);
  assert.match(el('chips').innerHTML,/Editor &lt;1&gt;/);
  assert.match(el('startLive').textContent,/Start guide/);
  el('prompt').value='Find the field';
  el('prompt').onkeydown({key:'Enter',preventDefault(){}});
  assert.equal(el('startLive').focused,true);
  await click('send');
  assert.equal(sent().length,0);
  await click('startLive');
  assert.deepEqual(sent(),[{mode:'desktop',window:'token',topic:'',prompt:'Find the field',
    desktopAuto:'live',desktopEpoch:'boot',desktopLive:true,desktopGuide:true}]);
  assert.doesNotMatch(JSON.stringify(saved),/token|live|boot/);
  assert.match(el('page').innerHTML,/Guide me/);
  assert.match(el('page').innerHTML,/Editor &lt;1&gt;/);
  assert.match(el('page').innerHTML,/Ctrl\+Shift\+F8/);
});

test('Act starts explicitly, stays single-window and loses authority after a failed send',async()=>{
  const {el,pick,server,click,sent}=browser();
  await pick();
  await click('liveKind','act');
  assert.match(el('startLive').textContent,/Start control/);
  el('prompt').value='Type sample';
  server.reject=true;
  await click('startLive');
  assert.deepEqual(sent(),[{mode:'desktop',window:'token',topic:'',prompt:'Type sample',
    desktopAuto:'live',desktopEpoch:'boot',desktopLive:true,desktopGuide:false}]);
  assert.equal(el('prompt').value,'Type sample');
  await click('startLive');
  assert.equal(sent().length,1);
  assert.doesNotMatch(el('chips').innerHTML,/Editor|Start control/);
});

test('Restart and window reselection reset the selected action',async()=>{
  const {el,server,pick,click,sent}=browser();
  await pick();
  await click('liveKind','act');
  server.home.desktopEpoch='new-boot';
  el('prompt').value='Type a sample';
  await click('startLive');
  assert.equal(sent().length,0);
  await pick();
  assert.match(el('startLive').textContent,/Start guide/);
});

test('Stop and dictate waits for the current job to end and never sends a transcript',async()=>{
  const {el,server,pick,click,calls,mic,sent}=browser();
  await pick();
  el('prompt').value='Point here';
  await click('startLive');
  await click('liveDictate','different-job');
  assert.equal(mic.length,0);
  server.ignoreStop=true;
  await click('liveDictate','job');
  assert.deepEqual(mic,[]);
  server.ignoreStop=false;
  await click('liveDictate','job');
  assert.deepEqual(calls.filter(c=>c.path==='/api/action').at(-1).body,{action:'cancel',id:'job'});
  assert.deepEqual(mic,['prompt']);
  assert.equal(sent().length,1);
  assert.match(el('page').innerHTML,/Dictate next/);
  assert.doesNotMatch(el('chips').innerHTML,/Editor/);
});

test('A takeover before the stop response can still start local dictation after verification',async()=>{
  const {server,click,mic,sent}=browser();
  await click('chat','one');
  server.stopError=true;
  await click('liveDictate','job');
  assert.deepEqual(mic,['prompt']);
  assert.equal(sent().length,0);
});

test('Leaving or hiding the chat during Stop prevents a late microphone start',async()=>{
  for(const leave of [true,false]){
    const {server,click,mic,context}=browser();
    await click('chat','one');
    server.beforeStop=async()=>{
      if(leave)await click('new');
      else context.document.hidden=true;
    };
    await click('liveDictate','job');
    assert.equal(mic.length,0);
  }
});

test('Stale picker callbacks and a grant from another tab cannot authorize Live input',async()=>{
  const {el,click,pick,server,sent}=browser();
  await pick();
  const stale=el('desktopWindows').onclick;
  await click('liveKind','act');
  server.grant={id:'whole',name:'Entire desktop',scope:'entire',auto:true};
  server.job.state='done';
  await click('chat','one');
  await stale({target:{closest:()=>({dataset:{window:'0'}})}});
  assert.doesNotMatch(el('chips').innerHTML,/Editor|liveKind/);
  el('prompt').value='Find the field';
  await click('startLive');
  assert.equal(sent().length,0);
  assert.doesNotMatch(el('dialogbody').innerHTML,/desktopEntire|desktopRemember/);
});

test('Act labels the active window safely, then releases the target for a fresh choice',async()=>{
  const {el,pick,server,click,sent}=browser();
  await pick();
  await click('liveKind','act');
  server.job.desktopGuide=false;
  el('prompt').value='Type sample';
  await click('startLive');
  assert.match(el('page').innerHTML,/Act for me/);
  assert.match(el('page').innerHTML,/Stop &amp; dictate/);
  assert.doesNotMatch(el('page').innerHTML,/Editor <1>/);
  await click('cancel','job');
  assert.equal(el('startLive').textContent,'Choose access');
  el('prompt').value='Point to the other field';
  await click('startLive');
  assert.equal(sent().length,1);
  await el('desktopWindows').onclick({target:{closest:()=>({dataset:{window:'0'}})}});
  assert.equal(el('startLive').textContent,'Start guide');
});

test('Entire desktop Live requires a fresh token and defaults to Guide',async()=>{
  const {el,server,click,calls,sent,saved}=browser();
  server.windows=[];
  server.job.liveWindow='Entire desktop';
  await click('choose','live');
  assert.deepEqual(calls.at(-1),{path:'/api/desktop_windows',body:{live:true}});
  assert.match(el('dialogbody').innerHTML,/Entire desktop[\s\S]*One window/);
  assert.doesNotMatch(el('dialogbody').innerHTML,/all-token|desktopRemember|desktopEntire/);
  assert.equal(el('liveEntireChoice').hidden,false);
  await el('liveEntire').onclick();
  assert.match(el('chips').innerHTML,/all visible apps/);
  assert.equal(el('startLive').textContent,'Start guide');
  el('prompt').value='Find the field';
  await click('send');
  assert.equal(sent().length,0);
  await click('startLive');
  assert.deepEqual(sent(),[{mode:'desktop',window:'all-token',topic:'',prompt:'Find the field',desktopScope:'entire',
    desktopAuto:'live',desktopEpoch:'boot',desktopLive:true,desktopGuide:true}]);
  assert.doesNotMatch(JSON.stringify(saved),/token|live|boot/);
  assert.match(el('page').innerHTML,/Entire desktop/);
  // A second local session sees the scope but receives no private window label.
  delete server.job.liveWindow;
  server.job.desktopScope='entire';
  await click('chat','one');
  assert.match(el('page').innerHTML,/Entire desktop/);
  assert.doesNotMatch(el('page').innerHTML,/Selected window/);
  await click('cancel','job');
  assert.equal(el('startLive').textContent,'Choose access');
});

test('Entire desktop Act is explicit and never restores control',async()=>{
  const {el,server,click,sent}=browser();
  await click('choose','live');
  await el('liveEntire').onclick();
  await click('liveKind','act');
  assert.match(el('chips').innerHTML,/switch apps, click and type/);
  assert.equal(el('startLive').textContent,'Start control');
  el('prompt').value='Switch to Editor';
  server.reject=true;
  await click('startLive');
  assert.deepEqual(sent(),[{mode:'desktop',window:'all-token',topic:'',prompt:'Switch to Editor',desktopScope:'entire',
    desktopAuto:'live',desktopEpoch:'boot',desktopLive:true,desktopGuide:false}]);
  await click('startLive');
  assert.equal(sent().length,1);
  await el('liveEntire').onclick();
  assert.equal(el('startLive').textContent,'Start guide');
  server.home.desktopEpoch='new-boot';
  await click('startLive');
  assert.equal(sent().length,1);
});

test('Missing Live tokens keep one-window and ordinary Desktop choices independent',async()=>{
  for(const token of [null,'','   ',true,{}]){
    const {el,server,pick,calls,click}=browser();
    server.liveEntire=token;
    await pick();
    assert.equal(el('liveEntireChoice').hidden,true);
    assert.equal(el('liveEntire').disabled,true);
    assert.equal(el('liveEntire').onclick,null);
    assert.match(el('chips').innerHTML,/Editor &lt;1&gt;/);
    server.liveEntire='all-token';
    await click('choose','desktop');
    assert.deepEqual(calls.at(-1),{path:'/api/desktop_windows',body:{}});
    assert.match(el('dialogbody').innerHTML,/desktopRemember/);
    assert.doesNotMatch(el('dialogbody').innerHTML,/liveEntire/);
  }
  // Live-only history cannot authorize an immediate remembered Desktop grant.
  const {el,server,calls,click,sent}=browser();
  server.job.state='done';
  server.job.desktopScope='entire';
  await click('chat','one');
  await click('choose','desktop');
  assert.match(el('dialogbody').innerHTML,/Save on send/);
  await el('desktopRemember').onclick();
  assert.match(el('below').textContent,/will be saved/);
  assert.equal(calls.some(c=>c.path==='/api/desktop_access'),false);
  assert.equal(sent().length,0);
  el('prompt').value='Open Calculator';
  await click('send');
  assert.deepEqual(sent(),[{mode:'desktop',topic:'one',prompt:'Open Calculator',desktopScope:'entire',
    desktopAuto:true,desktopRemember:true}]);
});
