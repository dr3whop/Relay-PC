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
  const pcm=new DataView(new ArrayBuffer(count*2));
  for(let i=0;i<count;i++){
    pcm.setInt16(i*2,Math.round(Math.max(-1,Math.min(1,mono[i]))*32767),true);
  }
  return pcm.buffer;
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
    if(current||busy||isUploading||!data||!prompt||prompt.readOnly||!tools)return;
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
