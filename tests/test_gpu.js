// Settings only, with a synthetic queue, device snapshots and clock.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','gpu.js'),'utf8');
const header='Name, free VRAM, total VRAM, GPU load\n';
const status={busy:false,kind:null,waiting:0,elapsed:0,idle:false,yielding:false,closed:false,paused:false};
const running={...status,busy:true,kind:'chat',waiting:2,elapsed:125};

function fixture(pc=true){
  const nodes={},calls=[],timers=new Set();
  function node(id){
    return nodes[id]={dataset:{},hidden:false,textContent:'',addEventListener(name,cb){this[name]=cb}};
  }
  function panel(){
    for(const name of ['Panel','State','Hint','Counts','Metrics','Toggle'])node('gpu'+name);
  }
  node('dialog').open=true;panel();
  const live={ticket:'owner',liveDialog:'settings',data:{pc,draftScope:'scope'},
    document:{hidden:false},$:id=>nodes[id],reply:()=>status,
    api(route,body){
      assert.equal(route,'gpu');assert.deepEqual(Object.keys(body),['op']);
      calls.push(body.op);
      return live.reply(body.op);
    },
    setTimeout(fn,ms){assert.equal(ms,5000);timers.add(fn);return fn},
    clearTimeout(fn){timers.delete(fn)}
  };
  const ui=vm.runInNewContext(source+'\nsetupGPU()',live);
  const poll=()=>{
    assert.equal(timers.size,1);
    const fn=timers.values().next().value;
    timers.delete(fn);return fn();
  };
  const text=()=>Object.values(nodes).map(n=>n.textContent).join('\n');
  return {live,ui,poll,timers,nodes,calls,panel,text};
}

test('PC Settings distinguishes Relay queue progress from device-wide memory and load',async()=>{
  const {ui,live,calls,nodes,poll,text}=fixture();
  assert.match(ui.placeholder(),/aria-labelledby="gpuTitle"/);
  live.reply=()=>({...running,metrics:{'NVIDIA graphics':header+'Card name, 7823 MiB, 24576 MiB, 38 %'}});
  await ui.mount();
  assert.equal(nodes.gpuState.textContent,'Chat running');
  assert.equal(nodes.gpuCounts.textContent,'2 waiting · 2m 5s elapsed');
  assert.match(text(),/Device load 38% · 7823 of 24576 MiB VRAM free/);
  assert.match(text(),/Models loaded by other apps stay loaded/);
  assert.equal(nodes.gpuToggle.textContent,'Pause queue');
  live.reply=()=>status;await poll();
  assert.equal(nodes.gpuState.textContent,'Idle');
  assert.equal(nodes.gpuCounts.textContent,'0 waiting');
  assert.ok(nodes.gpuMetrics.hidden);
  assert.deepEqual(calls,['status','status']);
});

test('pause and resume are explicit, single-flight changes that leave foreground progress visible',async()=>{
  const {ui,live,nodes,calls}=fixture();
  live.reply=()=>running;await ui.mount();
  let complete;
  live.reply=()=>new Promise(resolve=>{complete=resolve});
  const pause=nodes.gpuToggle.onclick();
  assert.ok(nodes.gpuToggle.disabled);
  await nodes.gpuToggle.onclick();
  complete({...running,paused:true});await pause;
  assert.match(nodes.gpuState.textContent,/New work paused · Chat running/);
  assert.ok(!nodes.gpuToggle.disabled);
  assert.equal(nodes.gpuToggle.textContent,'Resume queue');
  live.reply=()=>running;await nodes.gpuToggle.onclick();
  assert.deepEqual(calls,['status','pause','resume']);
  assert.equal(nodes.gpuState.textContent,'Chat running');
});

test('background activity, yielding, read-only support and queue shutdown have distinct states',async()=>{
  const {ui,live,nodes,calls,poll,timers}=fixture();
  const background={...running,kind:'evaluation',idle:true};
  live.reply=()=>background;await ui.mount();
  assert.match(nodes.gpuState.textContent,/Background · Evaluation running/);
  live.reply=()=>({...background,yielding:true});await poll();
  assert.match(nodes.gpuState.textContent,/Background work stopping/);
  live.reply=()=>({...status,paused:undefined});await poll();
  assert.ok(nodes.gpuToggle.hidden);await nodes.gpuToggle.onclick();
  live.reply=()=>({...status,closed:true});await poll();
  assert.equal(nodes.gpuState.textContent,'Closed');
  assert.equal(timers.size,0);assert.ok(nodes.gpuToggle.hidden);
  assert.deepEqual(calls,['status','status','status','status']);
});

test('a late status read cannot undo a newer pause or start another refresh loop',async()=>{
  const {ui,live,nodes,poll,calls,timers}=fixture();
  await ui.mount();
  let finish;
  live.reply=()=>new Promise(resolve=>{finish=resolve});
  const pending=poll();
  live.reply=()=>({...status,paused:true});
  await nodes.gpuToggle.onclick();
  finish(running);await pending;
  assert.deepEqual(calls,['status','status','pause']);
  assert.equal(nodes.gpuState.textContent,'Paused');
  assert.equal(nodes.gpuToggle.textContent,'Resume queue');assert.equal(timers.size,1);
});

test('failed changes retry only a status read and never display raw server errors',async()=>{
  const {ui,live,nodes,poll,calls,text}=fixture();
  await ui.mount();
  live.reply=()=>{throw Error('C:\\private\\file.txt')};
  await nodes.gpuToggle.onclick();
  assert.match(text(),/Change unconfirmed/);assert.doesNotMatch(text(),/private/);
  assert.ok(nodes.gpuToggle.hidden);await nodes.gpuToggle.onclick();
  live.reply=()=>({...status,paused:true});await poll();
  assert.equal(nodes.gpuToggle.textContent,'Resume queue');
  live.reply=()=>({...status,paused:'true',waiting:-1});await poll();
  assert.ok(nodes.gpuToggle.hidden);assert.match(text(),/Queue unavailable/);
  assert.deepEqual(calls,['status','pause','status','status']);
});

test('unknown kinds, private fields and invalid device measurements stay out of the panel',async()=>{
  const {ui,live,nodes,poll,text}=fixture();
  const secret='private user prompt <img src=anything>';
  live.reply=()=>({...running,kind:secret,prompt:secret,owner:secret,metrics:{
    RAM:secret,'NVIDIA graphics':header+secret+', 0 MiB, 1000 MiB, 100 %\nHidden, 500 MiB, 800 MiB, 0 %'}});
  await ui.mount();
  assert.doesNotMatch(text(),/private|Hidden|<img/);
  assert.match(text(),/GPU 1 load 100% · 0 of 1000 MiB VRAM free/);
  assert.match(text(),/GPU 2 load 0% · 500 of 800 MiB VRAM free/);
  for(const raw of [header+'X, 100 MiB, 50 MiB, 80 %',header+'X, 10 MiB, 20 MiB, 105 %',
    'No NVIDIA status utility detected.',secret]){
    live.reply=()=>({...status,metrics:{'NVIDIA graphics':raw}});await poll();
    assert.ok(nodes.gpuMetrics.hidden);
  }
});

test('paired, signed-out and stale Settings panels cannot show results or issue controls',async()=>{
  const phone=fixture(false);
  assert.equal(phone.ui.placeholder(),'');await phone.ui.mount();assert.equal(phone.calls.length,0);
  for(const change of [f=>f.live.ticket='',f=>f.live.data.pc=false,f=>f.live.data.draftScope='other',
      f=>f.live.liveDialog='connections',f=>f.panel(),f=>f.ui.dispose()]){
    const f=fixture();let complete;
    f.live.reply=()=>new Promise(resolve=>{complete=resolve});
    const pending=f.ui.mount(),click=f.nodes.gpuToggle.onclick;
    change(f);complete(running);await pending;await click();
    assert.deepEqual(f.calls,['status']);assert.equal(f.timers.size,0);
    assert.doesNotMatch(f.text(),/Chat running/);
  }
});

test('hidden windows skip polling and closing the dialog stops refreshes',async()=>{
  const {live,ui,nodes,calls,poll,timers}=fixture();
  await ui.mount();live.document.hidden=true;await poll();assert.deepEqual(calls,['status']);
  live.document.hidden=false;await poll();assert.equal(calls.length,2);
  nodes.dialog.open=false;nodes.dialog.close();assert.equal(timers.size,0);
  await nodes.gpuToggle.onclick();assert.equal(calls.length,2);
});
