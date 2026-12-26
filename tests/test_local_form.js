// Simulated same-origin practice page. No network, real browser or desktop.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','local-form.js'),'utf8');
const claim='a'.repeat(32),page='b'.repeat(32),title='Relay print draft '+'c'.repeat(16);
const command={Part:'Parts tray',Planned_g:'240',Used_g:'306'};

function main(){
  const popup={opener:'parent',sessionStorage:{setItem(key,payload){popup.store=[key,JSON.parse(payload)]}},
    location:{replace(path){popup.path=path}},close(){popup.closed=true}};
  const calls=[],env={data:{pc:true,offline:false,workspace:{project:'owner',version:3}},
    location:{hostname:'127.0.0.1'},mode:'desktop',ticket:'owner-secret',window:{
      open(path){calls.push(path);return popup}
    },api:async(route,body)=>{calls.push([route,body.op]);return {claim,version:3}},
    notify:()=>assert.fail('Unexpected notice')};
  const client=vm.runInNewContext(source+'\nsetupLocalForm()',env);
  return {client,env,calls,popup};
}

test('practice launch is explicit, uses a one-time claim and no credential in URLs',async()=>{
  const {client,calls,popup}=main();
  assert.match(client.button(),/data-do="localForm"/);
  assert.deepEqual(calls,[]);
  await client.open();
  assert.deepEqual(calls,['about:blank',['local_form','open']]);
  assert.equal(popup.opener,null);
  assert.equal(popup.path,'/local-form');
  assert.deepEqual(popup.store,['relay.practice',{claim,version:3}]);
});
test('no practice launch outside Personal PC Desktop',async()=>{
  for(const reject of [e=>e.data.pc=false,e=>e.data.offline=true,e=>e.data.workspace.project='space',
    e=>e.mode='agent',e=>e.ticket='',e=>e.location.hostname='example.invalid']){
    const {client,env,calls}=main();
    reject(env);
    assert.equal(client.button(),'');await client.open();assert.deepEqual(calls,[]);
  }
});

function tab(){
  const listeners={},calls=[],paints=[],timers=new Map();
  const status={},stop={disabled:true,addEventListener:(key,fn)=>listeners[key]=fn};
  const inputs=Object.keys(command).map(id=>({id,type:'text',form:null,readOnly:false,value:'',
    isConnected:true,getClientRects:()=>[{}],closest:()=>true,matches:()=>false}));
  const listen=(key,fn)=>listeners[key]=fn;
  const doc={visibilityState:'visible',addEventListener:listen,hasFocus:()=>true,
    getElementById:key=>({practiceStatus:status,practiceStop:stop})[key],
    querySelector:()=>null,querySelectorAll:q=>q==='input'?inputs:inputs.filter(f=>q==='#'+f.id)};
  const window={addEventListener:listen};window.top=window;
  const setup={claim,version:3};
  const state={auth:'synthetic',init:JSON.stringify(setup),poll:'read',onPost(){},headers:[]};
  const env={document:doc,window,AbortController,location:{hostname:'127.0.0.1',pathname:'/local-form'},
    sessionStorage:{getItem:()=>state.init,removeItem:()=>state.init=null},
    localStorage:{getItem:()=>state.auth},getComputedStyle:()=>({visibility:'visible',opacity:'1'}),
    requestAnimationFrame:fn=>{paints.push(inputs.map(f=>f.value));fn()},
    setTimeout:(fn,ms)=>{timers.set(fn,ms);return fn},clearTimeout:fn=>timers.delete(fn),
    async fetch(path,req){
      assert.equal(path,'/api/local_form');
      assert.equal(req.headers['X-Relay-Project'],'owner');
      assert.equal(req.headers['X-Relay-Version'],'3');
      assert.equal(req.headers.Authorization,'Bearer synthetic');
      assert.equal(req.method,'POST');assert.equal(req.credentials,'omit');
      const body=JSON.parse(req.body);
      calls.push(body);await state.onPost(body);
      const response={ok:true,status:200,json:async()=>reply};
      const step=calls.filter(c=>c.op==='permit').length;
      const name=Object.keys(command)[step-1];
      const reply={
        register:{page,title},poll:{state:state.poll,token:'read-0'},
        read:step===3?{state:'verified'}:{state:'permit',token:'permit-'+step},
        permit:{state:'edit',change:{name,value:command[name]},token:'read-'+step}
      }[body.op];
      return response;
    }};
  const start=vm.runInNewContext(source+'\nstartPractice',env);
  return {doc,env,inputs,status,stop,state,start,calls,listeners,paints,timers};
}

test('real DOM values are read after each mutation with no submission call',async()=>{
  const t=tab();
  await t.start();
  assert.equal(t.state.init,null);
  assert.equal(t.doc.title,title);
  assert.equal(t.stop.disabled,false);
  assert.match(t.status.textContent,/Verified all three/);
  assert.deepEqual(t.calls.map(c=>c.op),['register','poll','read','permit','read','permit','read','permit','read']);
  assert.deepEqual(t.paints,[['','',''],['Parts tray','',''],['Parts tray','240',''],Object.values(command)]);
  assert.deepEqual(t.calls.at(-1).fields.map(f=>f.value),Object.values(command));
  t.listeners.input();
  assert.match(t.status.textContent,/Edited/);
  t.listeners.storage({key:'relay.device'});
  assert.ok(t.inputs.every(input=>!input.value));
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(t.timers.size,0);
});
test('opening the ordinary URL never registers and idle polls never transmit inputs',async()=>{
  const missing=tab();missing.state.init=null;await missing.start();assert.deepEqual(missing.calls,[]);
  const idle=tab();idle.state.poll='idle';idle.inputs[0].value='private';await idle.start();
  assert.deepEqual(idle.calls,[{op:'register',claim},{op:'poll',page}]);
  idle.listeners.blur();assert.equal(idle.calls.length,2);
  idle.listeners.pagehide();assert.equal(idle.inputs[0].value,'');
});
test('missing, disabled or password field, hidden tab or untrusted document prevents any write',async()=>{
  for(const block of [t=>t.inputs.pop(),t=>t.inputs[1].readOnly=true,t=>t.inputs[2].type='password',
    t=>t.inputs[2].getClientRects=()=>[],t=>t.doc.visibilityState='hidden',t=>t.doc.hasFocus=()=>false,
    t=>t.doc.querySelector=()=>({}),t=>t.doc.querySelectorAll=()=>[],t=>t.env.location.hash='#other']){
    const t=tab();block(t);await t.start();
    assert.ok(!t.calls.some(c=>c.op==='permit'));assert.ok(t.inputs.every(i=>!i.value));
  }
});
test('Stop, loss of focus, logout and a changed value suppress a late permit',async()=>{
  for(const action of [t=>t.listeners.click(),t=>t.listeners.blur(),t=>t.state.auth='changed',
    t=>t.inputs[1].value='50',t=>t.doc.title='Other page',t=>t.inputs[0]={...t.inputs[0]}]){
    const t=tab();
    t.state.onPost=body=>{if(body.op==='permit')action(t)};
    await t.start();
    assert.equal(t.inputs[0].value,'');assert.equal(t.stop.disabled,true);
    assert.equal(t.calls.filter(c=>c.op==='permit').length,1);
    assert.match(t.calls.at(-1).op,/^(close|stop)$/);
    assert.doesNotMatch(t.status.textContent,/Verified/);
  }
});
test('user Stop before the second field prevents later input and keeps the partial draft',async()=>{
  const t=tab();
  t.state.onPost=body=>{if(body.op==='read'&&body.token==='read-1')t.listeners.click()};
  await t.start();
  assert.deepEqual(t.inputs.map(f=>f.value),['Parts tray','','']);
  assert.equal(t.calls.at(-1).op,'stop');
  assert.match(t.status.textContent,/Stopped/);
});
