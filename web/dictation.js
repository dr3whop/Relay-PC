"use strict";

// Decode the browser's own recording format in memory. Relay accepts only
// 16 kHz mono PCM, so the server needs no separate codec or temporary files.
async function voiceSamples(blob){
  const rate=16000;
  const decoder=new OfflineAudioContext(1,1,rate);
  const audio=await decoder.decodeAudioData(await blob.arrayBuffer());
  const count=Math.min(audio.length,120*rate);
  const mono=new Float32Array(count);
  for(let channel=0;channel<audio.numberOfChannels;channel++){
    const input=audio.getChannelData(channel);
    for(let i=0;i<count;i++)mono[i]+=input[i]/audio.numberOfChannels;
  }
  return voicePCM(mono,rate);
}

function voicePCM(mono,rate){
  const ratio=rate/16000,count=Math.floor(mono.length/ratio);
  const pcm=new DataView(new ArrayBuffer(count*2));
  for(let i=0;i<count;i++){
    const start=Math.floor(i*ratio),end=Math.max(start+1,Math.floor((i+1)*ratio));
    let sum=0;
    for(let j=start;j<end;j++)sum+=mono[j];
    pcm.setInt16(i*2,Math.round(Math.max(-1,Math.min(1,sum/(end-start)))*32767),true);
  }
  return pcm.buffer;
}

// Also loaded as a same-origin AudioWorklet. Count audio frames, not DOM timers,
// so switching to another app doesn't stretch a phrase into a long recording.
if(typeof AudioWorkletProcessor!=='undefined'){
  registerProcessor('relay-game-voice',class extends AudioWorkletProcessor{
    constructor({processorOptions}={}){
      super();
      this.desktop=processorOptions?.desktop===true;
      this.ring=new Float32Array((this.desktop?12:5)*sampleRate);
      this.at=this.length=this.voiced=this.quiet=0;
      this.port.onmessage=({data}={})=>{
        if(data==='discard'){
          // Revocation must discard partial words, queued clips and pre-roll.
          this.waiting=null;
          this.pending=false;
          this.voiced=this.length=this.quiet=this.at=0;
          this.ring.fill(0);
          this.changing=this.muted=true;
          return;
        }
        if(data==='unhold'){
          this.changing=this.muted=false;
          return;
        }
        if(data==='speak'||data==='announce'||data==='grant'){
          // Give an overlapping question or a quick "stop" priority. Acknowledge
          // the gate on the audio thread *before* the speaker can start.
          if(this.voiced||(this.waiting&&currentTime<this.waiting.expires)||(data!=='speak'&&this.pending)){
            this.port.postMessage(data==='grant'?'occupied':'busy');
            return;
          }
          this.muted=true;
          this.changing=data==='grant';
          this.ring.fill(0);
          this.quiet=this.at=0;
          this.port.postMessage(data==='grant'?'idle':'quiet');
          return;
        }
        if(data==='listen'){
          if(this.muted)this.tail=true;
          this.muted=false;
          return;
        }
        this.pending=false;
        const next=this.waiting;
        this.waiting=null;
        if(next&&currentTime<next.expires)this.send(next.clip);
      };
    }
    send(clip){
      this.pending=true;
      this.port.postMessage(clip,[clip.buffer]);
    }
    process([input]){
      // Keep segmenting through recognition. Resuming mid-sentence could turn
      // "don't move left" into "left". Queue only one fresh, complete follow-up.
      if(this.waiting&&currentTime>=this.waiting.expires)this.waiting=null;
      const frame=input?.[0];
      if(!frame||(this.muted&&!this.changing))return true;
      let power=0;
      for(const sample of frame){
        power+=sample*sample;
        if(this.tail||this.changing)continue;
        this.ring[this.at++]=sample;
        if(this.at===this.ring.length)this.at=0;
      }
      const loud=power>frame.length*0.012**2;
      if(this.changing||this.tail){
        // Discard the speaker's trailing echo. Don't turn the tail of a
        // sentence that started during playback into a new command.
        if(loud)this.tail=true;
        this.quiet=loud?0:this.quiet+frame.length;
        if(this.quiet>=sampleRate*0.3)this.tail=false;
        return true;
      }
      if(loud){
        this.voiced+=frame.length;
        this.quiet=0;
      }else this.quiet+=frame.length;
      if(!this.voiced)return true;
      this.length+=frame.length;
      if(this.quiet<sampleRate*0.42)return true;
      // Reject clicks and long conversations. Never split a sentence at a
      // timeout and accidentally execute a word from the middle of it.
      const size=this.length+Math.round(sampleRate*0.18);
      if(this.voiced>=sampleRate*0.08&&(this.desktop?size<=this.ring.length:this.length<=sampleRate*4.5)){
        const clip=new Float32Array(size);
        const start=this.at-clip.length;
        if(start<0)clip.set(this.ring.subarray(start));
        clip.set(this.ring.subarray(Math.max(0,start),this.at),Math.max(0,-start));
        // A model reply can take longer than a legacy game command.
        if(this.pending)this.waiting={clip,expires:currentTime+(this.desktop?10:3)};
        else this.send(clip);
      }else if(this.desktop&&!this.pending&&size>this.ring.length)this.port.postMessage('long');
      this.length=this.voiced=this.quiet=0;
      return true;
    }
  });
}

function gameVoiceCommand(text){
  // Match whole utterances. Never forward arbitrary words or use the formatter.
  const words=text.toLowerCase().trim().replace(/^relay[, ]+/, '').replace(/[.!?]+$/,'').replace(/\s+/g,' ');
  const direct=words.match(/^(?:(?:go|move|slide) )?(up|down|left|right)$/)
    ||words.match(/^(pause|resume|stop)(?: (?:the )?game)?$/);
  if(direct)return direct[1];
  if(words==='continue')return 'resume';
  if(['status','what are you doing','how are you doing'].includes(words))return 'status';
  if(['why','why that move','why did you do that'].includes(words))return 'why';
}

function setupGameTalk(){
  let current=null;
  function setSpoken(enabled){
    const s=current;
    if(!s||typeof enabled!=='boolean'||s.spoken===enabled)return;
    s.spoken=enabled;
    s.audioRevision++;
    if(!enabled)s.finishReply?.();
  }
  function show(s,message,status='listening'){
    if(current!==s)return;
    s.message=message;
    if(s.session)return s.session.onUpdate({status,message});
    const state=$('gameTalkState');
    if(state)state.textContent=message;
  }
  function endSession(id){
    if(id)api('talk_end',{id}).catch(()=>{}); // The server also expires a missing heartbeat.
  }
  function stop(reason='Microphone off.',notify=true){
    const s=current;
    if(!s)return;
    if(!s.session)show(s,reason);
    current=null;
    clearTimeout(s.limit);
    clearTimeout(s.watchdog);
    clearTimeout(s.commandTimeout);
    clearTimeout(s.poll);
    clearTimeout(s.accessTimeout);
    s.accessGate?.(false);
    s.controller.abort();
    s.finishReply?.();
    s.stream?.getTracks().forEach(track=>track.stop());
    s.source?.disconnect();
    s.node?.port.close();
    s.context?.close().catch(()=>{});
    if(s.session){
      endSession(s.session.id);
      if(notify)s.session.onEnd(reason);
      return;
    }
    for(const id of ['gameTalkOff','gameTalkHelp']){
      const node=$(id);
      if(node)node.hidden=true;
    }
  }
  window.addEventListener('pagehide',()=>stop());
  document.addEventListener('freeze',()=>stop());
  function watch(s,ms){
    clearTimeout(s.watchdog);
    s.deadline=Date.now()+ms;
    s.watchdog=setTimeout(()=>{if(current===s)stop('Microphone off. Task progress timed out.')},ms);
  }
  function ready(s){
    if(current!==s)return false;
    if(Date.now()>=s.deadline||Date.now()>=s.expires){
      stop('Microphone off. Session expired.');
      return false;
    }
    return true;
  }
  // Use the AudioContext unlocked by the original Start gesture. Decode only
  // bounded WAV bytes from this turn. Never navigate to, cache or fetch a URL.
  async function speak(s,audio,message,announcement=false){
    // Local speech returns a 44-byte WAV header and at most 90s of 16kHz mono.
    const maxBase64=Math.ceil((44+90*16000*2)/3)*4;
    if(!s.spoken||typeof audio!=='string'||!audio||audio.length>maxBase64)return false;
    const audioRevision=s.audioRevision;
    const revision=s.session?.revision;
    let buffer;
    try{
      const bytes=Uint8Array.from(atob(audio),ch=>ch.charCodeAt(0));
      buffer=await s.context.decodeAudioData(bytes.buffer);
      if(!(buffer.duration>0&&buffer.duration<=90))return false;
    }catch{return false}
    if(!ready(s)||!s.spoken||s.audioRevision!==audioRevision||s.session?.revision!==revision||s.session?.changing||s.session?.clip)return false;
    clearTimeout(s.commandTimeout);
    return new Promise(resolve=>{
      let source,timer;
      function finish(played=false){
        if(s.finishReply!==finish)return;
        clearTimeout(timer);
        s.finishReply=s.startReply=null;
        if(source){
          source.onended=null;
          if(!played)try{source.stop()}catch{} // start() may have failed
          source.disconnect();
        }
        if(current===s)s.node.port.postMessage('listen');
        resolve(played);
      }
      s.finishReply=finish;
      s.startReply=quiet=>{
        s.startReply=null;
        if(!quiet)return finish();
        if(!ready(s))return;
        clearTimeout(timer);
        timer=setTimeout(finish,buffer.duration*1000+2000);
        try{
          source=s.context.createBufferSource();
          source.buffer=buffer;
          source.connect(s.context.destination);
          source.onended=()=>finish(true);
          show(s,s.session?'':'Speaking · '+message,'speaking');
          source.start();
        }catch{finish()}
      };
      timer=setTimeout(finish,1500);
      s.node.port.postMessage(announcement?'announce':'speak');
    });
  }
  async function converse(s,transcript){
    const text=transcript.trim();
    if(!text||Array.from(text).length>500)return show(s,'Listening · Please use a shorter phrase.');
    const heard='“'+text+'”';
    show(s,'Thinking · '+heard);
    clearTimeout(s.commandTimeout);
    s.commandTimeout=setTimeout(()=>{
      if(current===s)stop('Microphone off. Reply timed out.');
    },25000);
    const audioRevision=s.audioRevision;
    const result=await api('desktop_talk',{id:s.id,text},null,s.controller.signal);
    if(!ready(s))return;
    const message=heard+' · '+result.message;
    if(result.stopped)return stop(message+' · Microphone off.');
    const fresh=audioRevision===s.audioRevision;
    if(fresh&&result.voiceSettings)setSpoken(result.voiceSettings.spoken);
    const played=fresh&&await speak(s,result.audio,message);
    if(ready(s))show(s,(result.paused?'Paused · ':'')+'Listening · '+message+(played?'':' · Text only'));
  }
  async function heard(s,clip){
    if(!ready(s))return;
    const signal=s.controller.signal;
    const revision=s.session?.revision;
    show(s,'Transcribing on this PC…','transcribing');
    // A hung recognition request must not keep the mic busy or issue a much
    // later command after the user has assumed it was missed.
    s.commandTimeout=setTimeout(()=>{
      if(current===s)stop('Microphone off. Voice control timed out.');
    },15000);
    try{
      const {text}=await api('transcribe',{},voicePCM(clip,s.context.sampleRate),signal);
      if(!ready(s))return;
      if(s.session){
        const phrase=text.trim();
        if(s.session.revision!==revision)return;
        if(!phrase||Array.from(phrase).length>500)return show(s,'Please use a shorter phrase.');
        s.session.onUpdate({user:phrase});
        if(s.session.result)await completeTask(s);
        if(ready(s)&&s.session.revision===revision)
          await sessionTurn(s,'talk_turn',{text:phrase,desktop:s.session.desktop,...s.session.videoChanges?.()});
        return;
      }
      if(s.desktop)return await converse(s,text);
      const command=gameVoiceCommand(text),heard='“'+text.slice(0,100)+'”';
      if(!command)return show(s,'Listening · '+heard+' · No matching command.');
      const result=await api('live_game',{id:s.id,command},null,signal);
      if(!ready(s))return;
      if(command==='stop')return stop(heard+' · '+result.message+' Microphone off.');
      show(s,(result.paused?'Paused · ':'')+'Listening · '+heard+' · '+result.message);
    }catch(error){
      if(current!==s||s.session?.revision!==revision)return;
      if(/^(No (speech|sound) detected|Relay is still transcribing)/.test(error.message))
        show(s,'Listening · Please repeat the command.');
      else stop('Microphone off. '+error.message);
    }finally{
      clearTimeout(s.commandTimeout);
      if(current===s&&s.session?.revision===revision)s.node.port.postMessage('next');
    }
  }
  async function prepare({desktop=false,session=null}={}){
    if(current||!window.AudioContext||!window.AudioWorkletNode||!navigator.mediaDevices?.getUserMedia)
      throw Error('Voice controls need microphone and Web Audio support. Turn them off to continue without voice.');
    const s=current={desktop,session,spoken:session?.spoken!==false,audioRevision:0,
      controller:new AbortController(),expires:Date.now()+45*60*1000,
      message:desktop?'Microphone on · Waiting for the desktop task…':'Microphone on · Waiting for the 2048 board…'};
    s.limit=setTimeout(()=>{if(current===s)stop('Microphone off. Session expired.')},45*60*1000);
    watch(s,60000);
    try{
      s.context=new window.AudioContext();
      if(!s.context.audioWorklet)throw Error();
      const mic=navigator.mediaDevices.getUserMedia({audio:{channelCount:1,noiseSuppression:true,echoCancellation:true},video:false})
        .then(stream=>{
          if(!ready(s))return stream.getTracks().forEach(track=>track.stop());
          s.stream=stream;
          for(const track of stream.getTracks())track.addEventListener('ended',()=>{
            if(current===s)stop('Microphone disconnected.');
          });
        });
      const aborted=new Promise((_,reject)=>s.controller.signal.addEventListener('abort',()=>reject(Error()),{once:true}));
      await Promise.race([aborted,Promise.all([mic,s.context.resume(),s.context.audioWorklet.addModule('/dictation.js')])]);
      if(!ready(s))throw Error();
      s.node=new window.AudioWorkletNode(s.context,'relay-game-voice',{numberOfOutputs:0,channelCount:1,
        channelCountMode:'explicit',processorOptions:{desktop}});
      s.node.onprocessorerror=()=>{if(current===s)stop('Microphone off. Audio processing stopped.')};
      s.node.port.onmessage=({data})=>{
        if(!s.listening||!ready(s))return;
        if(data==='idle'||data==='occupied')return s.accessGate?.(data==='idle');
        if(data==='quiet'||data==='busy')return s.startReply?.(data==='quiet');
        if(data==='long')return show(s,'Listening · Keep each phrase under 12 seconds.');
        if(s.session){
          if(s.session.changing)return s.node.port.postMessage('next');
          s.session.clip=data;
          return drain(s);
        }
        return heard(s,data);
      };
      s.source=s.context.createMediaStreamSource(s.stream);
      watch(s,30000);
      return s;
    }catch{
      if(current===s)stop(undefined,!session);
      throw Error('Could not start voice controls. Check microphone permission or turn off voice controls and try again.');
    }
  }
  // Standalone voice has its own session identifier. It is never a thread job
  // ID. Poll even while the Relay tab is hidden, decoding or playing a reply.
  async function startSession({onUpdate,onEnd,spoken=true,videoChanges}){
    const session={onUpdate,onEnd,spoken,desktop:false,revision:0,videoChanges};
    const s=await prepare({desktop:true,session});
    try{
      if(!ready(s))return;
      show(s,'Connecting to Relay…','waiting');
      const {id}=await api('talk_start',{desktop:false,...videoChanges?.()},null,s.controller.signal);
      if(!ready(s))return endSession(id);
      if(!id)throw Error('Could not start a conversation.');
      session.id=id;
      watch(s,15000);
      await heartbeat(s);
      if(!ready(s))return;
      s.source.connect(s.node);
      s.listening=true;
      show(s,'');
    }catch(error){
      if(current!==s)return;
      stop(undefined,false);
      throw error;
    }
  }
  async function heartbeat(s){
    if(!ready(s))return;
    const session=s.session;
    const status=await api('talk_status',{id:session.id},null,s.controller.signal);
    if(!ready(s))return;
    if(status.active!==true)return stop('Conversation ended.');
    watch(s,15000);
    const {job,state,stage,paused}=status;
    session.onUpdate({job,state,stage,paused});
    if(state==='result'&&job&&session.lastResult!==job){
      session.result=job;
      drain(s);
    }
    if(ready(s))s.poll=setTimeout(()=>heartbeat(s).catch(()=>{
      if(current===s)stop('Microphone off. Lost connection to Relay.');
    }),600);
  }
  // Only saved task results can add links or file actions to the panel.
  function showTaskResult(session,{message,sources,topic,output}){
    if(message)session.onUpdate({reply:message,sources,topic,output});
  }
  async function sessionTurn(s,route,body){
    const session=s.session,revision=session.revision,audioRevision=s.audioRevision;
    show(s,'','thinking');
    clearTimeout(s.commandTimeout);
    s.commandTimeout=setTimeout(()=>{
      if(current===s)stop('Microphone off. Reply timed out.');
    },25000);
    try{
      const result=await api(route,{id:session.id,...body},null,s.controller.signal);
      if(!ready(s))return;
      if(result.stopped)return stop('Conversation ended.');
      if(session.revision!==revision)return;
      const fresh=audioRevision===s.audioRevision;
      if(fresh&&result.voiceSettings){
        setSpoken(result.voiceSettings.spoken);
        session.onUpdate({voiceSettings:result.voiceSettings});
      }
      if(route==='talk_result')showTaskResult(session,result);
      else{
        // A follow-up can reach Relay before the next status poll. Show the
        // completed task once and play only the reply to the newest question.
        if(result.previous)showTaskResult(session,result.previous);
        if(result.message)session.onUpdate({reply:result.message});
      }
      const played=fresh&&await speak(s,result.audio,result.message,route==='talk_result');
      if(ready(s)&&session.revision===revision)show(s,played||!result.message?'':'Text only');
    }finally{
      clearTimeout(s.commandTimeout);
    }
  }
  async function completeTask(s){
    const session=s.session,job=session.result;
    session.result=null;
    session.lastResult=job;
    await sessionTurn(s,'talk_result',{job});
  }
  async function drain(s){
    const session=s.session;
    if(session.working||session.changing)return;
    session.working=true;
    try{
      while(ready(s)&&!session.changing){
        if(session.result)await completeTask(s);
        else if(session.clip){
          const clip=session.clip;
          session.clip=null;
          await heard(s,clip);
        }else break;
      }
    }catch(error){
      if(current===s)stop('Microphone off. '+error.message);
    }finally{
      session.working=false;
    }
  }
  async function setDesktop(desktop){
    const s=current,session=s?.session;
    if(!session?.id||!ready(s)||!s.listening||session.changing||typeof desktop!=='boolean')
      throw Error('Wait until Relay is listening.');
    if(session.desktop===desktop)return {desktop};
    const wait='Wait for a quiet moment, then enable desktop control again.';
    if(desktop&&(session.working||session.clip))throw Error(wait);
    session.changing=true;
    let sent=false;
    try{
      if(desktop){
        // Check the audio thread too. Never promote a partial utterance or
        // pending answer from a questions-only session to a desktop command.
        const idle=await new Promise(resolve=>{
          s.accessGate=resolve;
          s.accessTimeout=setTimeout(()=>resolve(false),1500);
          s.node.port.postMessage('grant');
        });
        if(!idle||!ready(s))throw Error(wait);
      }else{
        // Revocation never waits for the end of a reply or for silence.
        s.finishReply?.();
        session.clip=null;
        session.desktop=false;
        s.node.port.postMessage('discard');
      }
      session.revision++;
      sent=true;
      clearTimeout(s.accessTimeout);
      s.accessTimeout=setTimeout(()=>{
        if(current===s)stop('Microphone off. Could not confirm desktop access.');
      },8000);
      const answer=await api('talk_access',{id:session.id,desktop},null,s.controller.signal);
      if(!ready(s)||answer.desktop!==desktop)throw Error('Desktop access could not be confirmed.');
      session.desktop=desktop;
      session.onUpdate({desktop});
      show(s,'');
      return {desktop};
    }catch(error){
      if(sent&&current===s)stop('Microphone off. Could not confirm desktop access.');
      throw error;
    }finally{
      clearTimeout(s.accessTimeout);
      s.accessGate=null;
      session.changing=false;
      if(current===s){
        s.node.port.postMessage('unhold');
        drain(s);
      }
    }
  }
  function sync(job){
    const s=current;
    if(!s?.id||!ready(s))return;
    if(!job||job.id!==s.id||job.mode!=='desktop'||(!s.desktop&&(job.desktopLive!==true||job.desktopGuide!==false))
      ||!['queued','running'].includes(job.state))return stop();
    if(job.state!=='running'||(s.desktop?job.desktopTalk:job.liveGame)!==true){
      if(s.listening)stop();
      return;
    }
    watch(s,12000);
    if(s.listening)return;
    try{s.source.connect(s.node)}catch{return stop('Microphone off. Could not read the audio stream.')}
    s.listening=true;
    show(s,s.desktop?'Listening · Ask Relay about this task.':'Listening for a command…');
  }
  return {prepare,stop,sync,startSession,setDesktop,setSpoken,bind(id){if(current&&!current.session&&id)current.id=id},
    get standalone(){return !!current?.session},
    get active(){return !!current},get id(){return current?.id},get message(){return current?.message}};
}

function setupDictation(){
  const mainTools=$('promptTools'),bar=$('voice'),stop=$('voiceStop'),clock=$('voiceTime');
  const choices=setupVoiceModes();
  choices.bind($('voiceChoice'));
  let current=null;

  function show(label,recording=false){
    current.tools.hidden=true;
    bar.hidden=false;
    bar.classList.toggle('recording',recording);
    $('voiceStatus').textContent=label;
    stop.hidden=!recording;
    clock.hidden=!recording;
    $('voiceRaw').hidden=!current.raw;
    current.prompt.readOnly=true;
  }

  function release(s){
    clearTimeout(s.limit);
    clearInterval(s.timer);
    if(s.recorder?.state==='recording')s.recorder.stop();
    s.stream?.getTracks().forEach(track=>track.stop());
  }

  function cancel(){
    if(!current)return;
    const s=current;
    current=null;
    s.controller.abort();
    release(s);
    s.prompt.readOnly=false;
    bar.hidden=true;
    $('voiceRaw').hidden=true;
    s.tools.hidden=false;
    if(s.tools!==mainTools)mainTools.before(bar);
  }

  function discard(){
    const prompt=current?.prompt;
    cancel();
    prompt?.focus();
  }

  function fail(s,message){
    if(current!==s)return;
    cancel();
    notify(message);
  }

  function finish(){
    if(current?.recorder?.state!=='recording')return;
    show('Transcribing on PC…');
    release(current);
  }

  function clearReview(prefix){
    const panel=$(prefix+'Review');
    if(!panel)return;
    panel.hidden=true;
    $(prefix+'Restore').onclick=null;
    $(prefix+'Restore').hidden=false;
    $(prefix+'Remove').onclick=null;
    $(prefix+'Alternate').hidden=true;
    $(prefix+'Alternate').value='';
  }

  function cancelSteer(){
    if(current&&current.tools!==mainTools)cancel();
    clearReview('steer');
  }

  // Keep a reversible edit in the current field only. Never replace subsequent typing.
  function review(prefix,prompt,start,original,formatted,label,prior){
    const panel=$(prefix+'Review'),button=$(prefix+'Restore'),copy=$(prefix+'Alternate');
    const status=$(prefix+'Label');
    let applied=formatted,expected=prompt.value;
    panel.hidden=false;
    const remove=$(prefix+'Remove');
    remove.onclick=()=>{
      if(current||prompt.readOnly)return;
      if(prompt.value!==expected){
        notify('The text changed. Select the words to remove so your other edits stay intact.');
        return;
      }
      prompt.setRangeText(prior,start,start+applied.length,'end');
      clearReview(prefix);
      prompt.dispatchEvent(new Event('input',{bubbles:true}));
      prompt.focus();
    };
    status.textContent=original===formatted?'Dictation inserted':label+' applied';
    button.hidden=original===formatted;
    button.textContent='Use original';
    button.onclick=()=>{
      if(current||prompt.readOnly)return;
      const undo=applied===formatted;
      const next=undo?original:formatted;
      if(prompt.value!==expected||expected.length-applied.length+next.length>prompt.maxLength){
        copy.value=next.trim();
        copy.hidden=!copy.hidden;
        status.textContent=undo?'Original transcript':'Formatted version';
        button.textContent=copy.hidden?'Show text':'Hide text';
        if(!copy.hidden)copy.focus();
        return;
      }
      prompt.setRangeText(next,start,start+applied.length,'end');
      applied=next;
      expected=prompt.value;
      prompt.dispatchEvent(new Event('input',{bubbles:true}));
      status.textContent=undo?'Original transcript':label+' applied';
      button.textContent=undo?'Use formatted':'Use original';
      copy.hidden=true;
      prompt.focus();
    };
  }

  function put(s,result=s.raw){
    if(current!==s)return;
    const {prompt,start,end,raw,choice}=s;
    const steering=s.tools!==mainTools,prefix=steering?'steer':'voice';
    const before=prompt.value.slice(0,start),after=prompt.value.slice(end);
    function wrap(value){
      value=value.replace(/\r\n?/g,'\n');
      const block=value.includes('\n')||/^(?:[-*] |# |\d+\. )/.test(value);
      const left=block?(/[^\n][ \t]*$/.test(before)?'\n':''):(/\S$/.test(before)?' ':'');
      const right=block?(/^[^\n]/.test(after)?'\n':''):(/^[^\s.,!?;:]/.test(after)?' ':'');
      return left+value+right;
    }
    const original=wrap(raw),formatted=wrap(result);
    const room=prompt.maxLength-before.length-after.length;
    cancel();
    if(formatted.length>room){
      if(original.length<=room){
        notify('The formatted version was too long. Inserted the original transcript.');
      }else if(steering){
        $('steerTranscript').value=raw;
        $('steerOverflow').hidden=false;
        $('steerTranscript').focus();
        return;
      }else{
        popup('Dictation ready','<p>This would exceed the message length. Copy the part you need.</p><textarea aria-label="Dictation transcript" readonly rows="6">'+esc(raw)+'</textarea>');
        return;
      }
    }
    const text=formatted.length<=room?formatted:original;
    const prior=prompt.value.slice(start,end);
    clearReview(prefix);
    prompt.setRangeText(text,start,end,'end');
    prompt.dispatchEvent(new Event('input',{bubbles:true}));
    review(prefix,prompt,start,original,text,choice.label,prior);
    prompt.focus();
  }

  async function insert(s){
    if(s!==current)return;
    show('Transcribing on PC…');
    release(s);
    let samples;
    try{
      samples=await voiceSamples(new Blob(s.parts,{type:s.recorder.mimeType}));
    }catch{
      return fail(s,'Could not read this recording. Check your microphone and try again.');
    }
    if(s!==current)return;
    try{
      const reply=await api('transcribe',{},samples,s.controller.signal);
      if(s!==current)return;
      s.raw=reply.text;
      if(s.choice.mode==='verbatim')return put(s);
      show('Formatting on PC…');
      const request={mode:s.choice.mode,text:s.raw,target:s.tools===mainTools?'message':'steer'};
      if(s.choice.mode==='custom')request.instructions=s.choice.instructions;
      const result=await api('format_dictation',request,null,s.controller.signal);
      if(typeof result.text!=='string'||!result.text.trim())throw Error('No formatted text.');
      put(s,result.text);
    }catch(e){
      if(current!==s)return;
      if(s.raw){
        put(s);
        notify('Formatting unavailable. Kept the original transcript.');
      }else fail(s,e.name==='TypeError'?'Could not reach Relay for dictation. Check your connection.':e.message);
    }
  }

  async function start(prompt,tools,hold=false){
    if(current||busy||isUploading||!data||!prompt||prompt.readOnly||!tools||
      (typeof gameTalk!=='undefined'&&gameTalk?.active))return;
    if(typeof readAloud!=='undefined')readAloud?.stop();
    if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder||!window.OfflineAudioContext){
      notify('Dictation needs microphone support at the local PC address or your private HTTPS link.');
      return;
    }
    const s={prompt,tools,hold,choice:choices.selected(),start:prompt.selectionStart,end:prompt.selectionEnd,parts:[],controller:new AbortController()};
    current=s;
    if(tools!==mainTools){
      tools.before(bar);
      $('msg').textContent='';
    }
    show('Allow microphone access…');
    try{
      s.stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1},video:false});
      if(current!==s){release(s);return}
      s.recorder=new MediaRecorder(s.stream);
      s.recorder.ondataavailable=e=>{if(current===s&&e.data.size)s.parts.push(e.data)};
      s.recorder.onstop=()=>insert(s);
      s.recorder.onerror=()=>fail(s,'Recording stopped unexpectedly. Check the microphone and try again.');
      s.recorder.start();
      show('Listening',true);
      const began=performance.now();
      function updateTime(){
        const seconds=Math.floor((performance.now()-began)/1000);
        clock.textContent=Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
      }
      updateTime();
      s.timer=setInterval(updateTime,500);
      s.limit=setTimeout(finish,120000);
      stop.focus();
    }catch(e){
      const messages={
        NotAllowedError:'Microphone access is blocked. Allow the microphone for Relay in your browser, then try again.',
        NotFoundError:'No microphone found. Connect a microphone and try again.',
        NotReadableError:'Your microphone is unavailable. Check whether another app is using it.'
      };
      fail(s,messages[e.name]||'Could not start recording. Check your microphone and browser permissions.');
    }
  }

  $('mic').addEventListener('click',()=>start($('prompt'),mainTools));
  $('voiceRaw').onclick=()=>{if(current?.raw)put(current)};
  stop.addEventListener('click',finish);
  $('voiceCancel').addEventListener('click',discard);
  document.addEventListener('keydown',e=>{
    if(e.code==='Space'&&e.ctrlKey&&e.shiftKey&&!e.altKey&&!e.metaKey&&data?.pc){
      const steering=liveDialog==='steer'&&e.target===$('steerText');
      if(steering||(!liveDialog&&e.target===$('prompt')&&!$('compose').hidden)||current?.hold){
        e.preventDefault();
        if(!e.repeat&&!current)start(e.target,steering?$('steerTools'):mainTools,true);
        return;
      }
    }
    if(current&&e.key==='Escape'&&(!$('dialog').open||current.tools!==mainTools)){
      e.preventDefault();
      discard();
    }
  });
  document.addEventListener('keyup',e=>{
    if(!current?.hold||!(e.code==='Space'||e.key==='Control'||e.key==='Shift'))return;
    e.preventDefault();
    current.hold=false;
    if(current.recorder)finish();
    else cancel();
  });
  window.addEventListener('blur',()=>{if(current?.hold)cancel()});
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden)return;
    if(current?.hold)return cancel();
    if(current?.recorder)finish();
    else cancel();
  });
  window.addEventListener('pagehide',cancel);
  return {start,cancel,cancelSteer,choices,clearReview,get active(){return !!current}};
}
