"use strict";

// One explicit playback per tab. Keep neither the audio nor the source text in storage.
function setupReadAloud(){
  let play=null;
  function caption(p){
    if(!p)return 'Read aloud';
    if(p.playing)return 'Stop reading';
    return `Preparing audio\u2026 ${((performance.now()-p.started)/1000).toFixed(1)}s`;
  }
  function button(j){
    if(!data?.pc||!j.canSpeak)return '';
    const p=play?.id===j.id?play:null;
    const classes=p&&!p.playing?'secondary mini preparing-speech':'secondary mini';
    return btn('speak',caption(p),'',classes,j.id);
  }
  function updateButton(id,p){
    for(const el of document.querySelectorAll('[data-do="speak"]')){
      if(el.dataset.id!==id)continue;
      el.textContent=caption(p);
      el.classList.toggle('preparing-speech',!!p&&!p.playing);
    }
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
    if(p.url)URL.revokeObjectURL(p.url);
    updateButton(p.id,null);
  }
  function currentPage(p){
    return play===p&&data?.pc&&p.session===ticket&&p.topic===current&&view==='chat'&&
      !document.hidden&&!liveDialog&&!voice.active&&topicData.some(j=>j.id===p.id&&j.canSpeak);
  }
  function sync(){if(play&&!currentPage(play))stop()}
  async function toggle(id){
    const active=play?.id===id;
    stop();
    if(active)return;
    const p=play={id,topic:current,session:ticket,req:new AbortController(),started:performance.now()};
    if(!currentPage(p))return stop();
    updateButton(id,p);
    p.timer=setInterval(()=>updateButton(id,p),100);
    const finish=()=>{if(play===p)stop()};
    function fail(){
      if(play!==p)return;
      stop();
      notify('Could not read this answer. Check the installed Windows English (US) voice and playback permission.');
    }
    try{
      const bytes=await api('speak',{id},null,p.req.signal);
      if(!currentPage(p))return finish();
      if(bytes.type!=='audio/wav'||bytes.size<=44||bytes.size>2880044)return fail();
      p.audio=new Audio();
      p.audio.onerror=fail;p.audio.onended=finish;
      p.url=URL.createObjectURL(bytes);
      p.audio.src=p.url;
      await p.audio.play();
      if(!currentPage(p))return finish();
      clearInterval(p.timer);
      p.playing=true;
      updateButton(id,p);
    }catch{fail()}
  }
  document.addEventListener('visibilitychange',sync);
  window.addEventListener('pagehide',stop);
  return {toggle,button,stop,sync,get active(){return !!play}};
}
