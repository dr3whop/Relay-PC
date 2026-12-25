const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');

const web=join(__dirname,'..','web');
const app=readFileSync(join(web,'app.js'),'utf8');
const html=readFileSync(join(web,'index.html'),'utf8');
const handlers=app.slice(app.indexOf('function syncRestartButton(){'),app.indexOf('function relayConnection('));

function fixture({localRelay=true,pc=true,conflict=false,confirm=true,health=[]}={}){
  const calls=[],notices=[];
  const button={hidden:true,disabled:false,focus(){}};
  const status={hidden:true};
  const shell={inert:false};
  let time=0;
  const context={
    $:id=>({restartRelay:button,restartStatus:status,shell})[id],
    localRelay,data:{pc},AbortSignal,
    Date:{now:()=>time},
    setTimeout(resolve,delay){time+=delay;resolve()},
    notify:message=>notices.push(message),
    window:{
      confirm(message){calls.push(['confirm',message]);return confirm},
      location:{reload(){calls.push(['reload']);assert.equal(status.hidden,false);assert.equal(shell.inert,true)}}
    },
    async api(route,body){
      calls.push(['api',route,body?.force===true]);
      if(conflict&&!body?.force)throw Object.assign(Error('Busy'),{activeJobs:[{mode:'movie',state:'running'}]});
      return {instance:'old'};
    },
    async fetch(path,options){
      calls.push(['health',path,options.cache]);
      assert.equal(status.hidden,false);
      assert.equal(shell.inert,true);
      const instance=health.shift();
      if(instance instanceof Error)throw instance;
      return {ok:!!instance,json:async()=>({instance})};
    }
  };
  vm.runInNewContext(handlers+'\nsyncRestartButton();',context);
  return {button,status,shell,calls,notices};
}

test('restart control starts hidden and only appears for signed-in local PC sessions',async()=>{
  assert.match(html,/<header class="top">[\s\S]*?<button id="restartRelay"[^>]*\bhidden>/);
  for(const options of [{pc:false},{localRelay:false}]){
    const {button,calls}=fixture(options);
    assert.equal(button.hidden,true);
    await button.onclick();
    assert.deepEqual(calls,[]);
  }
  assert.equal(fixture().button.hidden,false);
});

test('confirmation forces restart and polling waits for a different instance',async()=>{
  const {button,calls,notices}=fixture({conflict:true,health:['old',new Error('Disconnected'),'new']});
  await button.onclick();
  assert.deepEqual(calls,[
    ['api','system/restart',false],
    ['confirm','Restart Relay and interrupt active work? movie (running)'],
    ['api','system/restart',true],
    ['health','/api/health','no-store'],
    ['health','/api/health','no-store'],
    ['health','/api/health','no-store'],
    ['reload']
  ]);
  assert.deepEqual(notices,[]);
});

test('declining the conflict leaves Relay running and restores the button',async()=>{
  const {button,status,calls}=fixture({conflict:true,confirm:false});
  await button.onclick();
  assert.deepEqual(calls.map(([action])=>action),['api','confirm']);
  assert.equal(status.hidden,true);
  assert.equal(button.disabled,false);
});

test('a replacement that fails to come up reports the timeout and restores the page',async()=>{
  const {button,status,shell,calls,notices}=fixture();
  await button.onclick();
  assert.equal(calls[0][0],'api');
  assert.equal(calls.some(([action])=>action==='reload'),false);
  assert.match(notices[0],/did not reconnect/);
  assert.equal(status.hidden,true);
  assert.equal(shell.inert,false);
  assert.equal(button.disabled,false);
});
