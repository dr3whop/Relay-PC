// Browser doubles only. No device, microphone, network or speech engine.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const vm=require('node:vm');
const src=readFileSync('web/voice-preview.js','utf8')+'\nsetupVoicePreview()';
const tick=()=>new Promise(resolve=>setImmediate(resolve));

// Header with one placeholder word, used solely by the mock media element.
function response(rate=16000){
  const stub=Buffer.alloc(46);
  stub.write('RIFF');stub.writeUInt32LE(38,4);stub.write('WAVEfmt ',8);
  stub.writeUInt32LE(16,16);stub.writeUInt16LE(1,20);stub.writeUInt16LE(1,22);
  stub.writeUInt32LE(rate,24);stub.writeUInt32LE(rate*2,28);
  stub.writeUInt16LE(2,32);stub.writeUInt16LE(16,34);
  stub.write('data',36);stub.writeUInt32LE(2,40);
  return {audio:stub.toString('base64')};
}
function fixture(){
  const button={textContent:'Preview voice',isConnected:true,disabled:false,
    setAttribute(name,value){this[name]=value}};
  const calls=[],played=[],revoked=[],notices=[],blobs=[],events={},timers=new Set();
  const dialog={open:true};
  const ctx={ticket:'session',changingProject:false,personalPC:()=>true,
    data:{voiceSettings:{voice:'heart',speed:1,spoken:false}},liveDialog:'settings',
    voice:{active:false},gameTalk:{active:false},readAloud:{active:false},
    $:id=>{assert.equal(id,'dialog');return dialog},
    document:{hidden:false,addEventListener(n,fn){events[n]=fn}},
    window:{addEventListener(n,fn){events[n]=fn}},
    setTimeout(fn){timers.add(fn);return fn},clearTimeout(fn){timers.delete(fn)},
    notify:text=>notices.push(text),AbortController,Blob,atob,
    URL:{createObjectURL(blob){blobs.push(blob);return 'blob:sample-'+blobs.length},
         revokeObjectURL:url=>revoked.push(url)},
    Audio:class{
      play(){played.push(this);return Promise.resolve()}
      pause(){this.paused=true}
      removeAttribute(n){delete this[n]}
      load(){this.loaded=true}
    },
    api:(name,body,file,signal)=>new Promise((resolve,reject)=>calls.push({name,body,file,signal,resolve,reject}))};
  const preview=vm.runInNewContext(src,ctx);
  return {ctx,button,calls,dialog,events,played,revoked,notices,blobs,timers,preview};
}

test('settings preview needs a click, sends no text, and releases its local audio after completion',async()=>{
  const x=fixture();
  assert.equal(x.calls.length,0);
  x.preview.toggle(x.button);
  assert.equal(x.button.textContent,'Stop preview');
  assert.equal(x.button['aria-pressed'],'true');
  assert.equal(x.calls[0].name,'voice_preview');
  assert.equal(JSON.stringify(x.calls[0].body),'{}');
  assert.equal(x.calls[0].file,null);
  x.calls[0].resolve(response());
  await tick();
  assert.equal(x.played[0].src,'blob:sample-1');
  assert.equal(x.blobs[0].type,'audio/wav');
  x.played[0].onended();
  assert.equal(x.button.textContent,'Preview voice');
  assert.equal(x.button['aria-pressed'],'false');
  assert.ok(x.played[0].paused&&x.played[0].loaded);
  assert.equal(x.played[0].src,undefined);
  assert.deepEqual(x.revoked,['blob:sample-1']);
  assert.equal(x.timers.size,0);
  assert.equal(x.ctx.data.voiceSettings.spoken,false);
});
test('preview uses the latest reply volume while loading and playing',async()=>{
  const x=fixture();
  x.preview.toggle(x.button);
  x.preview.setVolume(35);
  x.calls[0].resolve(response());
  await tick();
  assert.equal(x.played[0].volume,.35);
  x.preview.setVolume(0);
  assert.equal(x.played[0].volume,0);
  for(const level of [-5,101,NaN,null,'50'])x.preview.setVolume(level);
  assert.equal(x.played[0].volume,0);
  x.preview.setVolume(100);
  assert.equal(x.played[0].volume,1);
  assert.equal(x.played.length,1);
  assert.equal(x.calls.length,1);
  assert.equal(x.calls[0].signal.aborted,false);
  x.preview.stop();
});
test('preview stays silent on hidden, stale, disconnected, recording or non-personal settings',async()=>{
  for(const change of [
    x=>x.ctx.ticket='',x=>x.ctx.personalPC=()=>false,x=>x.ctx.changingProject=true,
    x=>x.button.isConnected=false,x=>x.button.disabled=true,x=>x.dialog.open=false,
    x=>x.ctx.liveDialog='other',x=>x.ctx.document.hidden=true,
    x=>x.ctx.voice.active=true,x=>x.ctx.gameTalk.active=true,x=>x.ctx.readAloud.active=true
  ]){
    const first=fixture();
    change(first);first.preview.toggle(first.button);
    assert.equal(first.calls.length,0);
    const late=fixture();
    late.preview.toggle(late.button);change(late);
    late.calls[0].resolve(response());
    await tick();
    assert.ok(late.calls[0].signal.aborted);
    assert.equal(late.played.length,0);
    assert.equal(late.notices.length,0);
  }
});
test('Stop works while loading and an outdated reply cannot end newer playback',async()=>{
  const x=fixture();
  x.preview.toggle(x.button);
  x.preview.toggle(x.button);
  assert.ok(x.calls[0].signal.aborted);
  assert.equal(x.button.textContent,'Preview voice');
  x.preview.toggle(x.button);
  x.calls[1].resolve(response());
  await tick();
  x.calls[0].resolve(response());
  await tick();
  assert.equal(x.played.length,1);
  assert.equal(x.revoked.length,0);
  assert.equal(x.notices.length,0);
  x.events.pagehide();
  assert.deepEqual(x.revoked,['blob:sample-1']);
  assert.equal(x.timers.size,0);
});
test('page hide, tab visibility, speed and voice changes cannot leave stale audio',async()=>{
  for(const change of [x=>x.ctx.data.voiceSettings.voice='bella',x=>x.ctx.data.voiceSettings.speed=.85,
      x=>x.events.pagehide(),x=>x.preview.stop(),x=>x.ctx.ticket='another']){
    const x=fixture();
    x.preview.toggle(x.button);change(x);
    x.calls[0].resolve(response());
    await tick();
    assert.equal(x.played.length,0);
  }
  const x=fixture();
  x.preview.toggle(x.button);
  x.calls[0].resolve(response());
  await tick();
  x.ctx.document.hidden=true;
  x.events.visibilitychange();
  x.events.pagehide();
  assert.deepEqual(x.revoked,['blob:sample-1']);
  assert.ok(x.played[0].paused);
});
test('preview rejects unusable data, times out cleanly and does not expose diagnostics',async()=>{
  for(const bad of [null,{},{audio:'https://not-a-preview.invalid/'},{audio:'A'.repeat(3840061)},
        {audio:btoa('not a waveform')},response(8000)]){
    const x=fixture();
    x.preview.toggle(x.button);
    x.calls[0].resolve(bad);
    await tick();
    assert.equal(x.played.length,0);
    assert.equal(x.notices.length,1);
    assert.equal(x.timers.size,0);
  }
  const x=fixture();
  x.preview.toggle(x.button);
  [...x.timers][0]();
  assert.ok(x.calls[0].signal.aborted);
  x.calls[0].reject(Error('Private diagnostic'));
  await tick();
  assert.equal(x.notices.length,1);
  assert.doesNotMatch(x.notices[0],/Private/);
});
test('browser playback failure frees the sample and suppresses late errors after Stop',async()=>{
  for(const cancelled of [true,false]){
    const x=fixture();
    let rejectPlay;
    x.ctx.Audio.prototype.play=function(){
      x.played.push(this);
      return new Promise((_,reject)=>{rejectPlay=reject});
    };
    x.preview.toggle(x.button);
    x.calls[0].resolve(response());
    await tick();
    if(cancelled)x.preview.toggle(x.button);
    rejectPlay(Error('Blocked playback'));
    await tick();
    assert.equal(x.notices.length,cancelled?0:1);
    assert.deepEqual(x.revoked,['blob:sample-1']);
    assert.ok(x.played[0].paused);
    assert.equal(x.timers.size,0);
  }
});
