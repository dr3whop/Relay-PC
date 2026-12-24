"use strict";

// Only an explicit Settings click requests a fixed local sample. The server
// chooses the sentence and voice. Never pass typed text or a URL to playback.
function setupVoicePreview(){
  let current=null,volume=1;
  function setVolume(percent){
    if(!Number.isFinite(percent)||percent<0||percent>100)return;
    volume=percent/100;
    if(current?.audio)current.audio.volume=volume;
  }
  function stop(){
    const p=current;
    if(!p)return;
    current=null;
    clearTimeout(p.timer);
    p.request.abort();
    if(p.audio){
      p.audio.onended=p.audio.onerror=null;
      p.audio.pause();
      p.audio.removeAttribute('src');
      p.audio.load();
    }
    if(p.url)URL.revokeObjectURL(p.url);
    p.button.textContent=p.label;
    p.button.setAttribute('aria-pressed','false');
  }
  function ready(p){
    return current===p&&ticket&&ticket===p.ticket&&!changingProject&&personalPC()&&
      liveDialog==='settings'&&$('dialog').open&&!document.hidden&&
      p.button.isConnected&&!p.button.disabled&&data.voiceSettings?.voice===p.voice&&
      data.voiceSettings?.speed===p.speed&&!voice.active&&!gameTalk?.active&&!readAloud?.active;
  }
  function sample(encoded){
    const limit=44+90*16000*2;
    if(typeof encoded!=='string'||encoded.length>Math.ceil(limit/3)*4)throw Error();
    const raw=atob(encoded);
    if(raw.length<=44||raw.length>limit||raw.length%2||!raw.startsWith('RIFF')||
       raw.slice(8,16)!=='WAVEfmt '||raw.slice(36,40)!=='data')throw Error();
    const bytes=Uint8Array.from(raw,c=>c.charCodeAt(0));
    const wav=new DataView(bytes.buffer);
    if(wav.getUint32(4,true)!==bytes.length-8||wav.getUint32(16,true)!==16||
       wav.getUint16(20,true)!==1||wav.getUint16(22,true)!==1||wav.getUint32(24,true)!==16000||
       wav.getUint16(34,true)!==16||wav.getUint32(40,true)!==bytes.length-44)throw Error();
    return new Blob([bytes],{type:'audio/wav'});
  }
  async function play(p){
    const finish=()=>{if(current===p)stop()};
    function fail(){
      const report=ready(p);
      finish();
      if(report)notify('Could not play the preview. Check the selected voice and browser audio permissions.');
    }
    p.timer=setTimeout(fail,22000);
    try{
      const response=await api('voice_preview',{},null,p.request.signal);
      if(!ready(p))return finish();
      const blob=sample(response.audio);
      p.audio=new Audio();
      p.audio.volume=volume;
      p.audio.onended=finish;
      p.audio.onerror=fail;
      p.url=URL.createObjectURL(blob);
      p.audio.src=p.url;
      clearTimeout(p.timer);
      p.timer=setTimeout(fail,95000);
      await p.audio.play();
      if(!ready(p))finish();
    }catch{fail()}
  }
  function toggle(button){
    const cancel=current?.button===button;
    stop();
    if(cancel||!data?.voiceSettings)return;
    const p=current={button,label:button.textContent,ticket,voice:data.voiceSettings.voice,
      speed:data.voiceSettings.speed,request:new AbortController()};
    if(!ready(p))return stop();
    button.textContent='Stop preview';
    button.setAttribute('aria-pressed','true');
    play(p);
  }
  document.addEventListener('visibilitychange',()=>{if(document.hidden)stop()});
  window.addEventListener('pagehide',stop);
  return {stop,toggle,setVolume};
}
