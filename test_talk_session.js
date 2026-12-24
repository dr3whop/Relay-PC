// Standalone Talk. Exercise the real audio processor in a VM with fake devices
// and a scripted loopback service. No microphone, speaker or browser access.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const src=readFileSync(join(__dirname,'web','dictation.js'),'utf8');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function pending(){
  let resolve;
  const promise=new Promise(done=>{resolve=done});
  return {promise,resolve};
}

function fixture(){
  const server={talk_start:{id:'session'},talk_status:{active:true,state:'listening',job:''},
    transcribe:{text:'What is a bookmark?'},talk_turn:{message:'A saved link.'},
    talk_access:({desktop})=>({desktop}),talk_result:{message:'Done.'},talk_end:{}};
  const c={calls:[],events:[],ends:[],timers:new Map(),server,players:[],track:{
    stop(){this.stopped=true},addEventListener(name,fn){this[name]=fn}
  }};
  c.sent=name=>c.calls.filter(x=>x.name===name);
  c.fire=async ms=>{
    const [fn]=[...c.timers].find(([,delay])=>delay===ms);
    c.timers.delete(fn);
    fn();
    await settle();
  };
  c.poll=()=>c.fire(600);
  const api=async(name,body,file,signal)=>{
    c.calls.push({name,body:{...body},signal});
    assert.ok(Object.hasOwn(server,name),'Unexpected request '+name);
    return typeof server[name]==='function'?server[name](body):server[name];
  };
  class AudioContext{
    sampleRate=16000;
    destination={};
    async resume(){}
    async close(){c.closed=true}
    audioWorklet={addModule:async()=>vm.runInNewContext(src,{sampleRate:16000,currentTime:0,
      AudioWorkletProcessor:class{port={}},registerProcessor:(_,P)=>{c.Processor=P}})};
    createMediaStreamSource(){return {connect(){c.connected=true},disconnect(){c.connected=false}}}
    async decodeAudioData(){return c.decode??{duration:1}}
    createBufferSource(){
      const player={connect(){},disconnect(){},start(){this.playing=true},stop(){this.playing=false}};
      c.players.push(player);
      return player;
    }
  }
  class AudioWorkletNode{
    constructor(context,name,options){
      const worklet=new c.Processor(options);
      this.port={postMessage:data=>worklet.port.onmessage({data}),close(){c.portClosed=true}};
      worklet.port.postMessage=data=>this.port.onmessage({data});
      c.sample=(level,time)=>{
        const frame=new Float32Array(128).fill(level);
        for(let i=0;c.connected&&i<time*16000;i+=frame.length)worklet.process([[frame]]);
      };
      c.speak=async text=>{
        server.transcribe={text};
        c.sample(.2,.25);
        c.sample(0,.5);
        await settle();
      };
    }
  }
  const context=vm.createContext({
    api,atob,AbortController,$:()=>null,window:{AudioContext,AudioWorkletNode,addEventListener(n,f){c[n]=f}},
    document:{hidden:true,addEventListener(n,f){c[n]=f}},
    navigator:{mediaDevices:{async getUserMedia(){
      c.requested=true;
      if(c.permission)await c.permission;
      return {getTracks:()=>[c.track]};
    }}},
    setTimeout(fn,ms){c.timers.set(fn,ms);return fn},clearTimeout(fn){c.timers.delete(fn)}
  });
  c.talk=vm.runInContext(src+'\nsetupGameTalk()',context);
  c.start=()=>c.talk.startSession({desktop:true,onUpdate:e=>c.events.push({...e}),onEnd:r=>c.ends.push(r)});
  return c;
}

test('standalone Talk requests the microphone in the click and stays open for follow-ups without a job',async()=>{
  const c=fixture();
  const start=c.start();
  assert.ok(c.requested);
  assert.ok(c.talk.standalone);
  await start;
  assert.deepEqual(c.sent('talk_start')[0].body,{desktop:false});
  assert.equal(c.talk.id,undefined);
  c.talk.sync({mode:'desktop',id:'unrelated',state:'done'});
  await c.speak('What is a bookmark?');
  await c.speak('How do I make one?');
  await c.poll();
  assert.deepEqual(c.sent('talk_turn').map(x=>x.body),[
    {id:'session',text:'What is a bookmark?',desktop:false},{id:'session',text:'How do I make one?',desktop:false}
  ]);
  assert.equal(c.events.filter(x=>x.reply).length,2);
  assert.ok(c.connected);
  c.server.talk_turn={stopped:true};
  await c.speak('Stop.');
  assert.equal(c.talk.active,false);
  assert.ok(c.closed&&c.track.stopped&&c.portClosed);
  assert.equal(c.ends.length,1);
  assert.deepEqual(c.sent('talk_end')[0].body,{id:'session'});
  assert.equal(c.timers.size,0);
});

test('speaker toggle stops current audio without ending the conversation and text survives silent turns',async()=>{
  const c=fixture();
  await c.start();
  c.server.talk_turn={message:'Here is the update.',audio:'UklGRg=='};
  await c.speak('What is happening?');
  await settle();
  assert.equal(c.players[0].playing,true);
  c.talk.setSpoken(false);
  await settle();
  assert.equal(c.players[0].playing,false);
  assert.equal(c.talk.active,true);
  assert.ok(c.connected&&!c.track.stopped);
  c.sample(0,.4);
  await c.speak('Another update please');
  assert.equal(c.events.filter(e=>e.reply).length,2);
  assert.equal(c.players.length,1);
  c.server.talk_turn={message:'Voice back on.',voiceSettings:{voice:'heart',spoken:true},audio:'UklGRg=='};
  await c.speak('Turn your voice back on');
  assert.ok(c.events.some(e=>e.voiceSettings?.spoken));
  assert.equal(c.players.length,2);
  c.talk.stop();
});

test('standalone Talk never promotes an utterance that began before the desktop grant',async()=>{
  const c=fixture();
  await c.start();
  c.sample(.25,.3);
  await assert.rejects(c.talk.setDesktop(true),/quiet/);
  c.sample(0,.5);
  await settle();
  assert.equal(c.sent('talk_turn')[0].body.desktop,false);
  const transcription=pending();
  c.server.transcribe=transcription.promise;
  c.sample(.3,.25);
  c.sample(0,.5);
  await assert.rejects(c.talk.setDesktop(true),/quiet/);
  transcription.resolve({text:'Open Firefox'});
  await settle();
  assert.equal(c.sent('talk_turn')[1].body.desktop,false);
  const access=pending();
  c.server.talk_access=access.promise;
  const granted=c.talk.setDesktop(true);
  await settle();
  c.sample(.3,.2);
  access.resolve({desktop:true});
  await granted;
  await c.speak('Open a tab');
  assert.equal(c.sent('talk_turn').length,2);
  await c.speak('Open Firefox');
  assert.equal(c.sent('talk_turn')[2].body.desktop,true);
  c.talk.stop();
});

test('standalone Talk immediately revokes access and discards stale transcription plus queued speech',async()=>{
  const c=fixture();
  await c.start();
  await c.talk.setDesktop(true);
  const pendingClip=pending();
  c.server.transcribe=pendingClip.promise;
  c.sample(.3,.2);
  c.sample(0,.5);
  await c.speak('Open another tab');
  await c.talk.setDesktop(false);
  assert.deepEqual(c.sent('talk_access').map(x=>x.body.desktop),[true,false]);
  pendingClip.resolve({text:'Open an app'});
  await settle();
  assert.equal(c.sent('talk_turn').length,0);
  await c.speak('Are you there?');
  assert.equal(c.sent('talk_turn')[0].body.desktop,false);
  c.talk.stop();
});

test('standalone Talk fetches completion once, prioritizes a follow-up and keeps listening',async()=>{
  const c=fixture();
  await c.start();
  await c.talk.setDesktop(true);
  await c.speak('Open Firefox');
  c.server.talk_status={active:true,state:'running',job:'job',stage:'Opening Firefox'};
  await c.poll();
  assert.ok(c.events.some(x=>x.stage==='Opening Firefox'));
  const completion=pending();
  c.server.talk_result=completion.promise;
  c.server.talk_status.state='result';
  await c.poll();
  await c.speak('How do I bookmark this?');
  await c.poll();
  assert.equal(c.sent('talk_result').length,1);
  assert.equal(c.sent('transcribe').length,1);
  completion.resolve({message:'Firefox opened.',audio:'UklGRg=='});
  await settle();
  assert.equal(c.players.length,0);
  assert.ok(c.events.some(x=>x.reply==='Firefox opened.'));
  assert.equal(c.sent('talk_turn')[1].body.text,'How do I bookmark this?');
  await c.poll();
  assert.equal(c.sent('talk_result').length,1);
  assert.ok(c.talk.active);
  c.talk.stop();
});

test('Talk displays a previous result once and keeps a newer completion when the stale poll returns empty',async()=>{
  const c=fixture();
  await c.start();
  const sources=[{url:'https://en.wikipedia.org/wiki/Hubble_Space_Telescope',title:'Hubble Space Telescope'}];
  c.server.talk_turn={message:'Drafting the paper.',previous:{message:'Found the article.',topic:'one',
    sources,audio:'UklGRg=='},topic:'ignore',sources};
  await c.speak('Make me a paper about it.');
  const late=pending();
  c.server.talk_result=late.promise;
  c.server.talk_status={active:true,state:'result',job:'previous'};
  await c.poll();
  c.server.talk_status.job='new';
  await c.poll();
  c.server.talk_result={message:'Draft ready.',topic:'two',output:'Hubble.docx',sources};
  late.resolve({message:''});
  await settle();
  assert.deepEqual(c.sent('talk_result').map(x=>x.body.job),['previous','new']);
  assert.deepEqual(c.events.filter(x=>x.reply),[
    {reply:'Found the article.',topic:'one',sources,output:undefined},
    {reply:'Drafting the paper.'},
    {reply:'Draft ready.',topic:'two',output:'Hubble.docx',sources}
  ]);
  assert.equal(c.players.length,0);
  assert.ok(c.talk.active);
  c.talk.stop();
});

test('native Escape ends standalone Talk in a hidden tab even while playing a reply',async()=>{
  const c=fixture();
  await c.start();
  c.server.talk_turn={message:'An answer.',audio:'UklGRg=='};
  await c.speak('What time is it?');
  assert.ok(c.players[0].playing);
  await c.speak('Echo');
  assert.equal(c.sent('transcribe').length,1);
  c.server.talk_status={active:false};
  await c.poll();
  assert.equal(c.players[0].playing,false);
  assert.ok(c.closed&&c.track.stopped);
  assert.equal(c.timers.size,0);
  assert.equal(c.ends.length,1);
});

test('standalone Talk disconnect and heartbeat expiry cancel in-flight turns and release the device',async()=>{
  for(const event of ['pagehide','freeze','ended','watchdog','lost']){
    const c=fixture(),turn=pending();
    c.server.talk_turn=turn.promise;
    await c.start();
    await c.speak('Please explain');
    if(event==='ended')c.track.ended();
    else if(event==='watchdog')await c.fire(15000);
    else if(event==='lost'){c.server.talk_status=async()=>{throw Error('Offline')};await c.poll()}
    else c[event]();
    turn.resolve({message:'Late answer.',audio:'UklGRg=='});
    await settle();
    assert.ok(c.sent('talk_turn')[0].signal.aborted);
    assert.equal(c.sent('talk_end').length,1);
    assert.ok(c.track.stopped&&c.closed);
    assert.equal(c.events.filter(x=>x.reply).length,0);
    assert.equal(c.players.length,0);
  }
});

test('standalone Talk cleans up late permission and server replies without binding a new session',async()=>{
  const a=fixture(),permission=pending();
  a.permission=permission.promise;
  const first=a.start();
  a.talk.stop();
  permission.resolve();
  await assert.rejects(first);
  assert.ok(a.track.stopped);
  assert.equal(a.calls.length,0);
  const b=fixture(),start=pending();
  b.server.talk_start=start.promise;
  const second=b.start();
  await settle();
  b.talk.stop();
  start.resolve({id:'late'});
  await second;
  assert.deepEqual(b.sent('talk_end')[0].body,{id:'late'});
  assert.equal(b.sent('talk_status').length,0);
  assert.equal(b.ends.length,1);
});
