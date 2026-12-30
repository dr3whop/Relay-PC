// Standalone Talk. Exercise the real audio processor in a VM with fake devices
// and a scripted loopback service. No microphone, speaker or browser access.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const src=readFileSync(join(__dirname, '..', 'web','dictation.js'),'utf8');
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
  const c={calls:[],events:[],ends:[],timers:new Map(),server,players:[],gains:[],track:{
    stop(){this.stopped=true},addEventListener(name,fn){this[name]=fn},
    getSettings(){return {echoCancellation:true}}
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
    c.calls.push({name,body:{...body},signal,file});
    assert.ok(Object.hasOwn(server,name),'Unexpected request '+name);
    return typeof server[name]==='function'?server[name](body):server[name];
  };
  class AudioContext{
    sampleRate=16000;
    currentTime=7;
    destination={};
    async resume(){}
    async close(){c.closed=true}
    audioWorklet={addModule:async()=>vm.runInNewContext(src,{sampleRate:16000,currentTime:0,
      AudioWorkletProcessor:class{port={}},registerProcessor:(_,P)=>{c.Processor=P}})};
    createMediaStreamSource(){return {connect(target){c.capture=target;c.connected=true},disconnect(){c.connected=false}}}
    createGain(){
      const output={gain:{
        value:1,
        cancelScheduledValues(time){this.cancelled=time},
        setValueAtTime(value,time){this.start=[value,time]},
        linearRampToValueAtTime(value,time){this.value=value;this.until=time}
      },connect(target){this.target=target},disconnect(){this.disconnected=true}};
      c.gains.push(output);
      return output;
    }
    async decodeAudioData(){return c.decode??{duration:1}}
    createBufferSource(){
      const player={connect(target){this.target=target},disconnect(){},start(){this.playing=true},stop(){this.playing=false}};
      c.players.push(player);
      return player;
    }
  }
  class AudioWorkletNode{
    constructor(context,name,options){
      c.worklet=this;
      c.context=context;
      const worklet=new c.Processor(options);
      this.port={postMessage:data=>worklet.port.onmessage({data}),close(){c.portClosed=true}};
      worklet.port.postMessage=data=>{
        if(c.holdClip&&data?.clip){c.deliver=()=>this.port.onmessage({data});return}
        return this.port.onmessage({data});
      };
      c.sample=(level,time)=>{
        const frame=new Float32Array(128).fill(level);
        for(let i=0;c.connected&&i<time*16000;i+=frame.length)worklet.process([[frame]]);
      };
      c.speak=async text=>{
        server.transcribe={text};
        c.sample(.2,.25);
        c.sample(0,2.1);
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
      return {getTracks:()=>[c.track],getAudioTracks:()=>[c.track]};
    }}},
    setTimeout(fn,ms){c.timers.set(fn,ms);return fn},clearTimeout(fn){c.timers.delete(fn)}
  });
  c.talk=vm.runInContext(src+'\nsetupGameTalk()',context);
  c.startPaired=()=>{
    context.document.hidden=false;
    return c.talk.startSession({paired:true,onUpdate:e=>c.events.push({...e}),onEnd:r=>c.ends.push(r)});
  };
  c.hide=()=>{context.document.hidden=true;c.visibilitychange()};
  c.start=pauseSeconds=>c.talk.startSession({desktop:true,pauseSeconds,onUpdate:e=>c.events.push({...e}),onEnd:r=>c.ends.push(r)});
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

test('paired Talk binds final recordings, ignores echo and closes the microphone when hidden',async()=>{
  const c=fixture();
  c.server['transcribe?talk=session']={text:'What is a bookmark?',turn:'final-turn'};
  c.server.talk_turn={message:'A saved link.',audio:'UklGRg=='};
  c.server.talk_interrupt={active:true};
  await c.startPaired();
  c.sample(.2,.25);
  c.sample(0,2.1);
  await settle();
  assert.deepEqual(c.sent('talk_turn')[0].body,
                   {id:'session',text:'What is a bookmark?',desktop:false,turn:'final-turn'});
  assert.equal(c.players[0].playing,true);
  c.sample(.033,.35);
  assert.equal(c.sent('talk_interrupt').length,0);
  c.sample(.13,.17);
  await settle();
  assert.equal(c.players[0].playing,false);
  assert.equal(c.sent('talk_interrupt').length,1);
  assert.equal(c.sent('talk_turn').length,1);
  c.hide();
  assert.equal(c.talk.active,false);
  assert.equal(c.sent('talk_end').length,1);
  assert.ok(c.track.stopped);
});

test('Talk volume adjusts replies and announcements without changing capture',async()=>{
  const c=fixture();
  assert.equal(c.talk.setVolume(37.5),true);
  for(const bad of [true,null,undefined,NaN,Infinity,-Infinity,-1,101,'50'])
    assert.equal(c.talk.setVolume(bad),false);
  await c.start();
  assert.equal(c.gains.length,0);
  assert.equal(c.capture,c.worklet);
  c.server.talk_turn={message:'Looking it up.',audio:'UklGRg==',job:'one'};
  await c.speak('Research Hubble.');
  const [output]=c.gains;
  assert.equal(c.players[0].target,output);
  assert.equal(output.target,c.context.destination);
  assert.equal(output.gain.value,.375);
  assert.equal(c.talk.setVolume(0),true);
  assert.equal(output.gain.cancelled,c.context.currentTime);
  assert.deepEqual(output.gain.start,[.375,c.context.currentTime]);
  assert.ok(output.gain.until>c.context.currentTime&&output.gain.until<c.context.currentTime+.1);
  assert.equal(output.gain.value,0);
  assert.equal(c.talk.setVolume('100'),false);
  assert.equal(c.players[0].playing,true);
  assert.equal(c.players.length,1);
  assert.equal(c.capture,c.worklet);
  assert.equal(c.connected,true);
  c.players[0].onended();
  c.sample(0,.4);
  await settle();
  c.server.talk_status={active:true,state:'result',job:'one'};
  c.server.talk_result={message:'Hubble orbits Earth.',audio:'UklGRg=='};
  await c.poll();
  assert.equal(c.gains.length,1);
  assert.equal(c.players[1].target,output);
  assert.equal(output.gain.value,0);
  assert.equal(c.talk.setVolume(100),true);
  assert.equal(output.gain.value,1);
  assert.equal(c.players[1].playing,true);
  c.talk.setSpoken(false);
  assert.equal(c.players[1].playing,false);
  c.talk.setVolume(45);
  c.sample(0,.4);
  await settle();
  await c.speak('What did it find?');
  assert.equal(c.players.length,2);
  assert.equal(c.sent('talk_turn').length,2);
  assert.ok(new Int16Array(c.sent('transcribe')[1].file).includes(Math.round(.2*32767)));
  c.talk.stop();
  assert.ok(output.disconnected);
  c.server.talk_status={active:true,state:'listening',job:''};
  await c.start();
  await c.speak('Another question.');
  assert.equal(c.gains.length,2);
  assert.equal(c.gains[1].gain.value,.45);
  c.talk.stop();
});

test('standalone Talk keeps both parts of a request across a 1.6 second thinking pause by default',async()=>{
  const c=fixture();
  await c.start();
  const text='Write a paper on Hubble. Do some research and then pull up an application to write the paper for me.';
  c.server.transcribe={text};
  c.sample(.2,5);
  c.sample(0,1.6);
  assert.equal(c.sent('transcribe').length,0);
  c.sample(-.2,8);
  c.sample(0,2.1);
  await settle();
  assert.deepEqual(c.sent('talk_turn').map(x=>x.body.text),[text]);
  const samples=new Int16Array(c.sent('transcribe')[0].file);
  assert.ok(samples[16000]>0&&samples[10*16000]<0);
  assert.ok(samples.length<16*16000);
  c.talk.stop();
});

test('standalone Talk changes pause length mid-sentence without losing words or splitting at a three second gap',async()=>{
  const c=fixture();
  assert.equal(c.talk.setPauseSeconds(5),false);
  await c.start(1);
  c.sample(.2,.5);
  c.sample(0,.6);
  assert.equal(c.talk.setPauseSeconds(5),true);
  c.sample(0,2.4);
  assert.equal(c.sent('transcribe').length,0);
  c.sample(-.2,.6);
  c.sample(0,4.9);
  assert.equal(c.sent('transcribe').length,0);
  c.sample(0,.2);
  await settle();
  const samples=new Int16Array(c.sent('transcribe')[0].file);
  assert.ok(samples[4000]>0&&samples[4*16000]<0);
  assert.ok(samples.length<5*16000);
  assert.equal(c.talk.setPauseSeconds(1),true);
  c.sample(.2,.3);
  c.sample(0,1.1);
  await settle();
  assert.equal(c.sent('talk_turn').length,2);
  assert.equal(c.sent('talk_start').length,1);
  c.talk.stop();
  assert.equal(c.talk.setPauseSeconds(2),false);
});

test('standalone Talk defaults invalid starting pauses to two and ignores invalid changes',async()=>{
  const c=fixture();
  await c.start(4);
  c.sample(.2,.25);
  c.sample(0,1.8);
  assert.equal(c.sent('transcribe').length,0);
  c.sample(0,.3);
  await settle();
  assert.equal(c.sent('talk_turn').length,1);
  assert.equal(c.talk.setPauseSeconds(3),true);
  for(const value of [true,null,0,-1,4,2.5,'1',Infinity])assert.equal(c.talk.setPauseSeconds(value),false);
  c.sample(.2,.3);
  c.sample(0,2.8);
  assert.equal(c.sent('transcribe').length,1);
  c.sample(0,.3);
  await settle();
  assert.equal(c.sent('talk_turn').length,2);
  c.talk.stop();
});

test('standalone Talk sizes and times out a minute-long turn independently of its ending pause and rejects overlong speech intact',async()=>{
  const c=fixture(),recognition=pending();
  await c.start(5);
  c.server.transcribe=recognition.promise;
  // The first and final syllables straddle the circular buffer boundary.
  c.sample(0,8);
  c.sample(.2,29);
  c.sample(0,3);
  c.sample(-.2,27.95);
  c.sample(0,5.1);
  await settle();
  assert.equal(c.sent('transcribe').length,1);
  const samples=new Int16Array(c.sent('transcribe')[0].file);
  assert.ok(samples[16000]>0&&samples[60*16000]<0);
  assert.ok(samples.byteLength>60*32000&&samples.byteLength<61*32000);
  assert.ok([...c.timers.values()].some(ms=>ms>60000&&ms<72000));
  const text='Please use all those details to write the paper. '.repeat(20).trim();
  recognition.resolve({text});
  await settle();
  assert.equal(c.sent('talk_turn')[0].body.text,text);
  c.sample(.2,60.2);
  c.sample(0,5.1);
  await settle();
  assert.equal(c.sent('transcribe').length,1);
  assert.match(c.events.at(-1).message,/60 seconds/);
  c.server.transcribe={text:'x'.repeat(2001)};
  c.sample(.2,.3);
  c.sample(0,5.1);
  await settle();
  assert.equal(c.sent('talk_turn').length,1);
  assert.match(c.events.at(-1).message,/shorter/);
  c.talk.stop();
});

test('Pause drops partial speech, queued words and a clip already in transit, then resumes the same session',async()=>{
  const c=fixture();
  assert.equal(c.talk.setPaused(true),false);
  await c.start();
  assert.equal(c.talk.setPaused('yes'),false);
  c.holdClip=true;
  await c.speak('A clip in transit.');
  await c.speak('A queued clip.');
  c.sample(-.3,.4);
  assert.equal(c.talk.setPaused(true),true);
  assert.equal(c.talk.setPaused(true),true);
  assert.equal(c.track.enabled,false);
  assert.equal(c.connected,false);
  assert.equal(c.events.at(-1).status,'paused');
  await c.speak('Open Firefox.');
  await c.poll();
  assert.equal(c.sent('talk_status').length,2);
  await assert.rejects(c.talk.setDesktop(true),/quiet/);
  assert.equal(c.talk.setPaused(false),true);
  assert.equal(c.track.enabled,true);
  assert.equal(c.connected,true);
  c.holdClip=false;
  c.deliver();
  c.sample(0,2.1);
  await settle();
  assert.equal(c.sent('transcribe').length,0);
  await c.speak('A new question.');
  assert.deepEqual(c.sent('talk_turn').map(x=>x.body.text),['A new question.']);
  assert.equal(c.sent('talk_start').length,1);
  assert.equal(c.sent('talk_end').length,0);
  c.talk.stop();
  assert.equal(c.talk.setPaused(false),false);
});

test('Pause aborts recognition independently and discards a late transcript across a rapid resume',async()=>{
  const c=fixture(),late=pending();
  await c.start();
  c.server.transcribe=late.promise;
  c.sample(.3,.25);
  c.sample(0,2.1);
  await settle();
  assert.equal(c.talk.setPaused(true),true);
  assert.equal(c.sent('transcribe')[0].signal.aborted,true);
  assert.equal(c.sent('talk_status')[0].signal.aborted,false);
  assert.equal(c.talk.setPaused(false),true);
  await c.speak('Only this request.');
  late.resolve({text:'Stale request.'});
  await settle();
  assert.deepEqual(c.sent('talk_turn').map(x=>x.body.text),['Only this request.']);
  assert.deepEqual(c.events.filter(x=>x.user).map(x=>x.user),['Only this request.']);
  c.talk.stop();
});

test('Pause silences current speech and keeps task updates and results visible without changing voice preferences',async()=>{
  for(const spoken of [true,false]){
    const c=fixture();
    await c.start();
    c.talk.setSpoken(spoken);
    c.server.talk_turn={message:'Writing.',audio:'UklGRg=='};
    await c.speak('Write a Hubble report.');
    if(spoken)assert.equal(c.players[0].playing,true);
    c.talk.setPaused(true);
    await settle();
    if(spoken)assert.equal(c.players[0].playing,false);
    c.server.talk_status={active:true,state:'running',job:'one',stage:'Creating the document'};
    await c.poll();
    assert.equal(c.events.at(-1).stage,'Creating the document');
    c.server.talk_status.state='result';
    c.server.talk_result={message:'Finished.',topic:'one',output:'Hubble.docx',audio:'UklGRg=='};
    await c.poll();
    assert.equal(c.events.find(e=>e.reply==='Finished.').output,'Hubble.docx');
    assert.equal(c.events.filter(e=>e.status).at(-1).status,'paused');
    assert.equal(c.players.length,spoken?1:0);
    assert.equal(c.sent('talk_end').length,0);
    c.talk.setPaused(false);
    c.sample(0,.4);
    await c.speak('What is next?');
    assert.equal(c.players.length,spoken?2:0);
    c.talk.stop();
  }
});

test('Pause keeps an already submitted request and never plays its delayed reply after Resume',async()=>{
  const c=fixture(),response=pending();
  await c.start();
  c.server.talk_turn=response.promise;
  await c.speak('Explain the telescope.');
  c.talk.setPaused(true);
  c.talk.setPaused(false);
  response.resolve({message:'A telescope in orbit.',audio:'UklGRg=='});
  await settle();
  assert.equal(c.sent('talk_turn')[0].signal.aborted,false);
  assert.equal(c.events.filter(e=>e.reply).at(-1).reply,'A telescope in orbit.');
  assert.equal(c.players.length,0);
  c.talk.stop();
});

test('standalone Talk accepts a quick Yes, please after a quiet playback end and never transcribes playback samples',async()=>{
  const c=fixture();
  await c.start();
  c.server.talk_turn={message:'Should I write the paper?',audio:'UklGRg=='};
  await c.speak('Research the Hubble Space Telescope.');
  c.sample(-.4,.6);
  c.sample(0,.4);
  c.players[0].onended();
  await settle();
  c.sample(0,.08);
  assert.equal(c.events.at(-1).status,'rearming');
  c.sample(0,.04);
  assert.equal(c.events.at(-1).status,'listening');
  c.server.talk_turn={message:'Writing the draft.'};
  await c.speak('Yes, please.');
  assert.equal(c.sent('talk_turn')[1].body.text,'Yes, please.');
  assert.equal(c.sent('transcribe').length,2);
  assert.ok(new Int16Array(c.sent('transcribe')[1].file).every(v=>v>=0));
  c.talk.stop();
});

test('standalone Talk asks for a repeat instead of submitting overlapping speech or delayed echo as commands',async()=>{
  for(const quietEnd of [false,true]){
    const c=fixture();
    await c.start();
    await c.talk.setDesktop(true);
    c.server.talk_turn={message:'Should I proceed?',audio:'UklGRg=='};
    await c.speak('What is next?');
    c.sample(quietEnd?0:-.5,.4);
    c.players[0].onended();
    await settle();
    c.sample(0,quietEnd ? .04 : .2);
    c.sample(-.4,.3);
    c.sample(0,.2);
    c.sample(.3,.2);
    assert.equal(c.events.at(-1).status,'rearming');
    c.sample(0,1);
    await settle();
    assert.equal(c.sent('transcribe').length,1);
    assert.equal(c.sent('talk_turn').length,1);
    assert.equal(c.events.at(-1).status,'listening');
    assert.match(c.events.at(-1).message,/please repeat/);
    await c.speak('Yes, please.');
    assert.equal(c.sent('talk_turn').length,2);
    c.talk.stop();
  }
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
  c.sample(0,2.1);
  await settle();
  assert.equal(c.sent('talk_turn')[0].body.desktop,false);
  const transcription=pending();
  c.server.transcribe=transcription.promise;
  c.sample(.3,.25);
  c.sample(0,2.1);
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
  c.sample(0,2.1);
  await c.speak('Open another tab');
  await c.talk.setDesktop(false);
  assert.deepEqual(c.sent('talk_access').map(x=>x.body.desktop),[true,false]);
  assert.equal(c.sent('transcribe')[0].signal.aborted,true);
  assert.equal(c.sent('talk_status')[0].signal.aborted,false);
  // Only the heartbeat watchdog remains, not the old recognition timeout.
  assert.equal([...c.timers.values()].filter(ms=>ms===15000).length,1);
  pendingClip.resolve({text:'Open an app'});
  await settle();
  assert.equal(c.sent('talk_turn').length,0);
  await c.speak('Are you there?');
  assert.equal(c.sent('talk_turn')[0].body.desktop,false);
  c.talk.stop();
});

test('revoking desktop drops a clip still crossing the audio port, even after a new grant',async()=>{
  for(const regrant of [false,true]){
    const c=fixture();
    await c.start();
    await c.talk.setDesktop(true);
    c.holdClip=true;
    await c.speak('Write a report.');
    await c.talk.setDesktop(false);
    if(regrant)await c.talk.setDesktop(true);
    c.holdClip=false;
    c.deliver();
    await settle();
    assert.equal(c.sent('transcribe').length,0);
    await c.speak('How is the research going?');
    assert.deepEqual(c.sent('talk_turn').map(x=>x.body),[
      {id:'session',text:'How is the research going?',desktop:regrant}
    ]);
    c.talk.stop();
  }
});

async function finishDuringAcknowledgement(){
  const c=fixture();
  await c.start();
  await c.talk.setDesktop(true);
  c.server.talk_turn={message:'Looking it up.',job:'one',audio:'UklGRg=='};
  await c.speak('Research Hubble.');
  c.server.talk_status={active:true,state:'result',job:'one'};
  c.server.talk_result={message:'Hubble orbits Earth.',topic:'one',audio:'UklGRg==',desktopTask:false};
  await c.poll();
  c.sample(-.4,.3);
  c.players[0].onended();
  await settle();
  assert.deepEqual(c.events.filter(e=>e.reply).map(e=>e.reply),['Looking it up.','Hubble orbits Earth.']);
  assert.equal(c.players.length,1);
  return c;
}

test('a fast task result speaks once after the acknowledgement and its echo have finished',async()=>{
  const c=await finishDuringAcknowledgement();
  c.sample(0,.2);
  assert.equal(c.players.length,1);
  c.sample(0,.15);
  await settle();
  assert.equal(c.players.length,2);
  assert.ok(c.players[1].playing);
  await c.poll();
  c.sample(-.4,.4);
  c.players[1].onended();
  c.sample(0,.4);
  await settle();
  assert.equal(c.sent('talk_result').length,1);
  assert.equal(c.sent('transcribe').length,1);
  assert.equal(c.events.at(-1).status,'listening');
  c.talk.stop();
  assert.equal(c.timers.size,0);
});

test('a waiting announcement yields to overlap, pause, mute, revocation and end',async()=>{
  for(const action of ['overlap','pause','mute','revoke','timeout','end']){
    const c=await finishDuringAcknowledgement();
    if(action==='overlap')c.sample(.35,.25);
    if(action==='pause'){c.talk.setPaused(true);c.talk.setPaused(false)}
    if(action==='mute'){c.talk.setSpoken(false);c.talk.setSpoken(true)}
    if(action==='revoke')await c.talk.setDesktop(false);
    if(action==='timeout')await c.fire(1500);
    if(action==='end')c.talk.stop();
    c.sample(0,.5);
    await settle();
    assert.equal(c.players.length,1,action);
    assert.equal(c.sent('transcribe').length,1);
    if(action==='overlap')assert.match(c.events.at(-1).message,/please repeat/);
    if(action!=='end'){
      c.server.talk_turn={message:'I heard your direction.'};
      await c.speak('Include the launch date.');
      assert.equal(c.sent('talk_turn')[1].body.text,'Include the launch date.');
    }
    c.talk.stop();
    assert.equal(c.timers.size,0);
  }
});

test('a queued spoken direction survives completion during a slow acknowledgement',async()=>{
  const c=fixture(),ack=pending();
  await c.start();
  c.server.talk_turn=ack.promise;
  await c.speak('Research Hubble.');
  await c.speak('Use those findings for a paper.');
  c.server.talk_status={active:true,state:'result',job:'research'};
  c.server.talk_result={message:'Sources ready.',topic:'one',audio:'UklGRg=='};
  await c.poll();
  c.server.talk_turn={message:'Writing the paper.'};
  ack.resolve({message:'Checking the sources.',audio:'UklGRg==',job:'research'});
  await settle();
  assert.deepEqual(c.sent('talk_turn').map(x=>x.body.text),['Research Hubble.','Use those findings for a paper.']);
  assert.equal(c.sent('talk_result').length,1);
  assert.equal(c.players.length,0);
  assert.deepEqual(c.events.filter(x=>x.reply).map(x=>x.reply),
    ['Checking the sources.','Sources ready.','Writing the paper.']);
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

test('revoking desktop preserves only completed non-desktop results, without late audio or settings',async()=>{
  for(const route of ['talk_result','talk_turn'])for(const desktopTask of [false,true]){
    const c=fixture();
    await c.start();
    await c.talk.setDesktop(true);
    const completion=pending();
    c.server[route]=completion.promise;
    if(route==='talk_result'){
      c.server.talk_status={active:true,state:'result',job:'first'};
      await c.poll();
    }else await c.speak('What did you find?');
    assert.equal(c.sent(route).length,1);
    await c.talk.setDesktop(false);
    const saved={message:'Task complete.',desktopTask,topic:'first',audio:'UklGRg==',voiceSettings:{spoken:false}};
    completion.resolve(route==='talk_result'?saved:{message:'New reply.',previous:saved});
    await settle();
    await c.poll();
    assert.deepEqual(c.events.filter(e=>e.reply).map(e=>e.reply),desktopTask?[]:['Task complete.']);
    assert.equal(c.sent(route).length,1);
    assert.equal(c.players.length,0);
    assert.equal(c.events.some(e=>e.voiceSettings),false);
    assert.ok(c.talk.active);
    c.talk.stop();
  }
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

test('a slow planner keeps Talk heartbeats running without replaying the request',async()=>{
  const c=fixture(),turn=pending();
  c.server.talk_turn=turn.promise;
  await c.start();
  await c.speak('I need to present these findings to my class.');
  await c.poll();
  assert.ok([...c.timers.values()].includes(70000));
  assert.ok(![...c.timers.values()].includes(25000));
  assert.equal(c.sent('talk_turn').length,1);
  assert.equal(c.sent('talk_turn')[0].signal.aborted,false);
  turn.resolve({message:'I will prepare the presentation.',job:'slides'});
  await settle();
  assert.equal(c.events.filter(x=>x.reply==='I will prepare the presentation.').length,1);
  assert.ok(![...c.timers.values()].includes(70000));
  assert.equal(c.sent('talk_turn').length,1);
  c.talk.stop();
});

test('standalone Talk disconnect and heartbeat expiry cancel in-flight turns and release the device',async()=>{
  for(const event of ['pagehide','freeze','ended','watchdog','replyTimeout','lost']){
    const c=fixture(),turn=pending();
    c.server.talk_turn=turn.promise;
    await c.start();
    await c.speak('Please explain');
    if(event==='ended')c.track.ended();
    else if(event==='watchdog')await c.fire(15000);
    else if(event==='replyTimeout')await c.fire(70000);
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
