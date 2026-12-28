const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function fixture(){
  const jobs=[{id:'id-a',canSpeak:true},{id:'id-b',canSpeak:true}];
  let elapsed=0;
  const timers=new Map();
  const el={dataset:{id:'id-a'},classList:{toggle(name,on){el.preparing=on}}}, events={}, played=[], revoked=[], calls=[], notices=[];
  const ctx={ticket:'session',data:{pc:true},topicData:jobs,current:'topic',view:'chat',voice:{active:false},liveDialog:'',
    document:{hidden:false,querySelectorAll(){return [el]},addEventListener(n,f){events[n]=f}},
    performance:{now:()=>elapsed},setInterval:callback=>{const id=Symbol();timers.set(id,callback);return id},
    clearInterval:id=>timers.delete(id),
    window:{addEventListener(n,f){events[n]=f}},AbortController,btn:(a,t)=>t,notify:s=>notices.push(s),
    URL:{createObjectURL:()=> 'blob:transient',revokeObjectURL:s=>revoked.push(s)},
    Audio:class{
      play(){played.push(this);return Promise.resolve()}
      pause(){this.stopped=true}
      removeAttribute(){}
      load(){}
    },
    api:(name,body,file,signal)=>new Promise(resolve=>calls.push({name,body,resolve,signal}))};
  const panel=vm.runInNewContext(fs.readFileSync('web/read-aloud.js','utf8')+'\nsetupReadAloud()',ctx);
  return {ctx,jobs,el,events,played,revoked,calls,notices,panel,timers,tick(ms){
    elapsed=ms;
    for(const callback of timers.values())callback();
  }};
}
const wav={type:'audio/wav',size:1024};

test('read aloud sends one stored ID only and frees the WAV on completion',async()=>{
  const {panel,jobs,el,calls,played,revoked,tick,timers}=fixture();
  assert.equal(panel.button({id:'id-a'}),'');
  assert.equal(panel.button(jobs[0]),'Read aloud');
  const pending=panel.toggle('id-a');
  assert.equal(calls[0].name,'speak');
  assert.equal(JSON.stringify(calls[0].body),'{"id":"id-a"}');
  assert.equal(el.textContent,'Preparing audio\u2026 0.0s');
  assert.equal(el.preparing,true);
  tick(2400);
  assert.equal(el.textContent,'Preparing audio\u2026 2.4s');
  assert.equal(panel.button(jobs[0]),'Preparing audio\u2026 2.4s');
  calls[0].resolve(wav);
  await pending;
  assert.equal(el.textContent,'Tap to play audio');
  assert.equal(played.length,0);
  await panel.toggle('id-a');
  assert.equal(calls.length,1);
  assert.equal(el.textContent,'Stop reading');
  assert.equal(el.preparing,false);
  assert.equal(timers.size,0);
  played[0].onended();
  assert.deepEqual(revoked,['blob:transient']);
  assert.equal(el.textContent,'Read aloud');
});
test('late audio is discarded on Stop, lock, project switch, lost source, hidden tab or recording',async()=>{
  for(const change of [x=>x.panel.toggle('id-a'),x=>x.ctx.ticket='',x=>x.ctx.current='elsewhere',
    x=>x.jobs.pop()&&x.jobs.pop(),x=>x.ctx.document.hidden=true,x=>x.ctx.voice.active=true]){
    const x=fixture(), pending=x.panel.toggle('id-a');
    change(x);x.panel.sync();
    x.calls[0].resolve(wav);
    await pending;
    assert.equal(x.calls[0].signal.aborted,true);
    assert.equal(x.played.length,0);
    assert.equal(x.timers.size,0);
  }
});
test('new playback interrupts the old answer, and page hide releases the second one',async()=>{
  const x=fixture();
  for(const [i,j] of x.jobs.entries()){
    const pending=x.panel.toggle(j.id);
    x.calls[i].resolve(wav);
    await pending;
    await x.panel.toggle(j.id);
  }
  assert.ok(x.played[0].stopped);
  x.events.pagehide();
  assert.ok(x.played[1].stopped);
  assert.equal(x.revoked.length,2);
});
test('an ineligible reply, dialog and malformed response cannot play an answer',async()=>{
  const x=fixture();
  x.ctx.data.pc=false;
  x.jobs[0].canSpeak=false;
  assert.equal(x.panel.button(x.jobs[0]),'');
  await x.panel.toggle('id-a');
  x.jobs[0].canSpeak=true;
  x.ctx.liveDialog='settings';
  await x.panel.toggle('id-a');
  assert.equal(x.calls.length,0);
  x.ctx.liveDialog='';
  const task=x.panel.toggle('id-a');
  x.calls[0].resolve({...wav,type:'text/html'});
  await task;
  assert.equal(x.played.length,0);
  assert.equal(x.notices.length,1);
});
