"use strict";

// One explicit playback per tab. Keep neither the audio nor the source text in storage.
function setupReadAloud(){
  let play=null;
  const preparing=p=>Boolean(p&&!p.playing&&!p.ready);
  function caption(p){
    if(!p)return 'Read aloud';
    if(p.playing)return 'Stop reading';
    if(p.ready)return 'Tap to play audio';
    return `Preparing audio\u2026 ${((performance.now()-p.started)/1000).toFixed(1)}s`;
  }
  function button(j){
    if(!data||!j.canSpeak)return '';
    const p=play?.id===j.id?play:null;
    const classes=preparing(p)?'secondary mini preparing-speech':'secondary mini';
    return btn('speak',caption(p),'',classes,j.id);
  }
  function updateButton(id,p){
    for(const el of document.querySelectorAll('[data-do="speak"]')){
      if(el.dataset.id!==id)continue;
      el.textContent=caption(p);
      el.classList.toggle('preparing-speech',preparing(p));
    }
  }
  function closeContext(p){
    if(p.source){
      p.source.onended=null;
      p.source.disconnect();
    }
    p.context?.close().catch(()=>{});
    p.context=null;
  }
  function stop(){
    const p=play;
    if(!p)return;
    play=null;
    clearInterval(p.timer);
    p.req.abort();
    if(p.audio){
      p.audio.onended=p.audio.onerror=null;
      p.audio.pause();
      p.audio.removeAttribute('src');
      p.audio.load();
    }
    closeContext(p);
    if(p.url)URL.revokeObjectURL(p.url);
    updateButton(p.id,null);
  }
  function currentPage(p){
    return play===p&&data&&p.session===ticket&&p.topic===current&&view==='chat'&&
      !document.hidden&&!liveDialog&&!voice.active&&topicData.some(j=>j.id===p.id&&j.canSpeak);
  }
  function sync(){if(play&&!currentPage(play))stop()}
  function playing(p){
    clearInterval(p.timer);
    p.playing=true;
    updateButton(p.id,p);
  }
  async function playOnTap(p){
    if(!currentPage(p)||p.starting)return;
    p.starting=true;
    try{
      if(!p.audio){
        p.audio=new Audio();
        p.audio.onended=()=>{if(play===p)stop()};
        p.audio.src=p.url;
      }
      await p.audio.play();
      if(currentPage(p))playing(p);
    }catch{
      if(currentPage(p))notify('Safari could not play the audio. Check playback permissions and tap again.');
    }finally{
      p.starting=false;
    }
  }
  async function toggle(id){
    if(play?.id===id&&play.ready&&!play.playing)return playOnTap(play);
    const active=play?.id===id;
    stop();
    if(active)return;
    const p=play={id,topic:current,session:ticket,req:new AbortController(),started:performance.now()};
    if(!currentPage(p))return stop();
    updateButton(id,p);
    p.timer=setInterval(()=>updateButton(id,p),100);
    // Unlock Web Audio during the original gesture. If it stays suspended
    // or is unavailable, keep the WAV in memory for an explicit second tap.
    try{
      const AudioContextClass=globalThis.AudioContext||globalThis.webkitAudioContext;
      if(AudioContextClass){
        p.context=new AudioContextClass();
        p.context.resume().catch(()=>{});
      }
    }catch{closeContext(p)}
    try{
      const bytes=await api('speak',{id},null,p.req.signal);
      if(!currentPage(p))return;
      if(bytes.type!=='audio/wav'||bytes.size<=44||bytes.size>2880044)throw Error('Invalid speech audio.');
      if(p.context?.state==='running'){
        try{
          const buffer=await p.context.decodeAudioData(await bytes.arrayBuffer());
          if(!currentPage(p))return;
          p.source=p.context.createBufferSource();
          p.source.buffer=buffer;
          p.source.onended=()=>{if(play===p)stop()};
          p.source.connect(p.context.destination);
          p.source.start();
          playing(p);
          return;
        }catch{if(!currentPage(p))return}
      }
      closeContext(p);
      p.url=URL.createObjectURL(bytes);
      p.ready=true;
      clearInterval(p.timer);
      updateButton(id,p);
    }catch{
      if(play!==p)return;
      stop();
      notify('Could not read this answer. Check the installed Windows English (US) voice.');
    }
  }
  document.addEventListener('visibilitychange',sync);
  window.addEventListener('pagehide',stop);
  return {toggle,button,stop,sync,get active(){return !!play}};
}
