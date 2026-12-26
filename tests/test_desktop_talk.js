// Real worklet and conversation manager with fake sampling, transport and playback.
// No microphone, audio device, local speech engine or network connection.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const source = readFileSync(join(__dirname, '..', 'web','dictation.js'),'utf8');
const settle = ()=>new Promise(resolve=>setImmediate(resolve));
const job = {id:'desk',state:'running',mode:'desktop',desktopTalk:true};
const reply = {message:'Looking for the window.',paused:false,audio:'UklGRg=='};

function deferred(){
  let resolve;
  const promise=new Promise(done=>{resolve=done});
  return {promise,resolve};
}

async function client(){
  const c={calls:[],players:[],timers:new Map(),track:{stop(){this.stopped=true},addEventListener(){}},
    transcript:'Where are you in the task?',result:reply,decoded:{duration:1},clock:0};
  class AudioContext{
    sampleRate=16000;
    get currentTime(){return c.clock}
    destination={};
    async resume(){c.resumed=true}
    async close(){c.closed=true}
    audioWorklet={addModule:async()=>{
      vm.runInNewContext(source,{sampleRate:this.sampleRate,get currentTime(){return c.clock},
        AudioWorkletProcessor:class{port={}},
        registerProcessor:(name,Processor)=>this.Processor=Processor});
    }};
    createMediaStreamSource(){
      return {connect:()=>{c.connected=true},disconnect:()=>{c.connected=false}};
    }
    createGain(){
      return c.output={gain:{value:1,cancelScheduledValues(){},setValueAtTime(){},
        linearRampToValueAtTime(value){this.value=value}},
        connect(target){this.connectedTo=target},disconnect(){this.disconnected=true}};
    }
    async decodeAudioData(bytes){
      c.input=Buffer.from(bytes).toString();
      if(c.rejectDecode)throw Error('Unsupported');
      return c.decoded;
    }
    createBufferSource(){
      const player={
        connect:target=>{player.connectedTo=target},
        disconnect(){this.disconnected=true},
        start(){this.started=true;if(c.rejectStart)throw Error('Playback blocked')},
        stop(){this.stopped=true}
      };
      c.players.push(player);
      return player;
    }
  }
  class AudioWorkletNode{
    constructor(context,name,options){
      c.context=context;
      const processor=c.processor=new context.Processor(options);
      this.port={postMessage:data=>processor.port.onmessage({data}),close(){c.portClosed=true}};
      processor.port.postMessage=data=>{
        const send=()=>this.port.onmessage({data});
        if(c.holdGate&&data==='quiet'){c.ack=send;return}
        send();
      };
      c.sample=(value,seconds)=>{
        const frame=new Float32Array(128).fill(value);
        for(let i=0;c.connected&&i<seconds*context.sampleRate;i+=frame.length){
          processor.process([[frame]]);
          c.clock+=frame.length/context.sampleRate;
        }
      };
      c.phrase=async(seconds=.25)=>{
        c.sample(.25,seconds);
        c.sample(0,.5);
        await settle();
      };
    }
  }
  const api=async(route,data,file,signal)=>{
    c.calls.push({route,data:{...data},file,signal});
    if(route==='transcribe')return {text:await c.transcript};
    if(route==='desktop_talk')return c.result;
    throw Error('Unexpected route');
  };
  const context=vm.createContext({
    api,atob,AbortController,$:()=>null,
    window:{AudioContext,AudioWorkletNode,addEventListener(){}},
    document:{hidden:true,addEventListener(){}},
    navigator:{mediaDevices:{async getUserMedia(config){
      c.config=config;
      return {getTracks:()=>[c.track]};
    }}},
    setTimeout(fn,ms){c.timers.set(fn,ms);return fn},clearTimeout(fn){c.timers.delete(fn)}
  });
  c.timeout=ms=>[...c.timers].find(([,delay])=>delay===ms)[0]();
  c.talk=vm.runInContext(source+'\nsetupGameTalk()',context);
  await c.talk.prepare({desktop:true});
  c.talk.bind(job.id);
  return c;
}

test('desktop talk waits for the authorized worker and submits complete ordinary questions',async()=>{
  const c=await client();
  assert.equal(c.config.audio.echoCancellation,true);
  c.talk.sync({...job,state:'queued'});
  c.talk.sync({...job,desktopTalk:false});
  await c.phrase();
  assert.equal(c.calls.length,0);
  c.talk.sync(job);
  await c.phrase(6);
  assert.deepEqual(c.calls.map(call=>call.route),['transcribe','desktop_talk']);
  assert.ok(c.calls[0].file.byteLength>6*16000*2);
  assert.deepEqual(c.calls[1].data,{id:'desk',text:'Where are you in the task?'});
  assert.equal(c.calls[1].file,null);
  assert.equal(c.input,'RIFF');
  assert.equal(c.resumed,true);
  assert.equal(c.players[0].connectedTo,c.output);
  assert.equal(c.output.connectedTo,c.context.destination);
  assert.equal(c.output.gain.value,1);
  assert.equal(c.players[0].started,true);
  assert.match(c.talk.message,/Speaking.*Looking for the window/);
  c.talk.stop();
});

test('desktop Talk cancels playback at zero volume and releases the output gain',async()=>{
  const c=await client();
  c.talk.sync(job);
  c.talk.setVolume(0);
  await c.phrase();
  assert.equal(c.players[0].connectedTo,c.output);
  assert.equal(c.output.gain.value,0);
  assert.ok(c.players[0].started&&c.processor.muted);
  await c.phrase();
  assert.equal(c.calls.length,2);
  c.talk.stop();
  assert.ok(c.players[0].stopped&&c.players[0].disconnected);
  assert.ok(c.output.disconnected&&c.closed&&c.track.stopped);
  assert.equal(c.timers.size,0);
});

test('desktop replies wait for the audio gate and reject microphone echoes and partial speech',async()=>{
  const c=await client();
  c.talk.sync({...job,desktopLive:true,desktopGuide:true});
  c.holdGate=true;
  await c.phrase();
  assert.equal(c.players.length,0);
  assert.equal(c.processor.muted,true);
  c.ack();
  await c.phrase();
  assert.equal(c.calls.length,2);
  c.players[0].onended();
  await settle();
  assert.ok(c.players[0].disconnected);
  // An utterance overlapping the tail must not be heard as a direction.
  c.sample(0,.15);
  c.sample(-.5,.3);
  c.sample(0,.5);
  assert.equal(c.calls.length,2);
  c.holdGate=false;
  c.result={message:'Paused.',paused:true};
  await c.phrase();
  assert.equal(c.calls.length,4);
  assert.equal(Math.min(...new Int16Array(c.calls[2].file)),0);
  assert.match(c.talk.message,/Paused.*Listening.*Text only/);
  c.talk.stop();
});

test('desktop talk skips speaking over a queued Stop and cancels the microphone on stop',async()=>{
  const c=await client(),first=deferred();
  c.talk.sync({...job,desktopLive:true,desktopGuide:false,liveGame:true});
  c.result=first.promise;
  await c.phrase();
  c.transcript='Stop.';
  c.result={message:'Stopped.',stopped:true};
  await c.phrase();
  c.sample(0,9);
  assert.equal(c.calls.length,2);
  first.resolve(reply);
  await settle();
  assert.deepEqual(c.calls.filter(call=>call.route==='desktop_talk').map(call=>call.data.text),
    ['Where are you in the task?','Stop.']);
  assert.equal(c.players.length,0);
  assert.equal(c.track.stopped,true);
  assert.equal(c.closed,true);
});

test('desktop talk forgets a follow-up older than ten seconds while answering',async()=>{
  const c=await client(),first=deferred();
  c.talk.sync(job);
  c.result=first.promise;
  await c.phrase();
  c.transcript='Resume.';
  await c.phrase();
  c.sample(0,10.1);
  first.resolve(reply);
  await settle();
  assert.equal(c.players.length,1);
  c.players[0].onended();
  await settle();
  assert.equal(c.calls.length,2);
  c.talk.stop();
});

test('desktop talk uses on-screen replies when local speech is missing, blocked or malformed',async()=>{
  for(const mode of ['missing','malformed','unreadable','blocked','too long','gate timeout']){
    const c=await client();
    c.talk.sync(job);
    if(mode==='missing')c.result={...reply,audio:null};
    if(mode==='malformed')c.result={...reply,audio:'https://example.invalid/not-a-clip'};
    if(mode==='unreadable')c.rejectDecode=true;
    if(mode==='blocked')c.rejectStart=true;
    if(mode==='too long')c.decoded={duration:91};
    if(mode==='gate timeout')c.holdGate=true;
    await c.phrase();
    if(c.holdGate){c.timeout(1500);await settle();c.ack()}
    assert.match(c.talk.message,/Listening.*Looking for the window.*Text only/,mode);
    assert.equal(c.talk.active,true,mode);
    assert.ok(!c.processor.muted,mode);
    assert.equal(c.players.length,c.rejectStart?1:0,mode);
    c.talk.stop();
  }
});

test('desktop talk rejects extended speech and never submits a truncated command',async()=>{
  const c=await client();
  c.talk.sync(job);
  await c.phrase(12);
  assert.equal(c.calls.length,0);
  assert.match(c.talk.message,/12 seconds/);
  c.transcript='Stop. '.repeat(90);
  await c.phrase();
  assert.deepEqual(c.calls.map(call=>call.route),['transcribe']);
  assert.match(c.talk.message,/shorter phrase/);
  c.talk.stop();
});

test('desktop talk cancels stale replies during transcription, request, decoding and playback',async()=>{
  for(const phase of ['transcribe','answer','decode','gate','playing','watchdog','timeout']){
    const c=await client(),pending=deferred();
    c.talk.sync(job);
    if(phase==='transcribe')c.transcript=pending.promise;
    if(phase==='answer'||phase==='timeout')c.result=pending.promise;
    if(phase==='decode')c.decoded=pending.promise;
    if(phase==='gate')c.holdGate=true;
    await c.phrase();
    if(phase==='watchdog')c.timeout(12000);
    else if(phase==='timeout')c.timeout(25000);
    else if(phase==='gate')c.talk.sync({...job,desktopTalk:false});
    else if(phase==='decode')c.talk.sync({...job,id:'changed'});
    else c.talk.sync({...job,state:'review'});
    pending.resolve(phase==='transcribe'?'Stop':phase==='decode'?{duration:1}:reply);
    c.ack?.();
    await settle();
    assert.equal(c.talk.active,false,phase);
    assert.equal(c.track.stopped,true,phase);
    assert.equal(c.portClosed,true,phase);
    assert.equal(c.connected,false,phase);
    assert.equal(c.closed,true,phase);
    assert.ok(c.calls.every(call=>call.signal.aborted),phase);
    assert.equal(c.calls.length,phase==='transcribe'?1:2,phase);
    assert.equal(c.timers.size,0,phase);
    if(phase==='playing'||phase==='watchdog'){
      assert.equal(c.players[0].stopped,true,phase);
      assert.equal(c.players[0].disconnected,true,phase);
    }else assert.equal(c.players.length,0,phase);
  }
});
