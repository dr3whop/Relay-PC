"use strict";

// One explicit playback per tab. Keep neither the audio nor the source text in storage.
function setupReadAloud(){
  let play=null;
  function button(j){
    if(!data?.pc||!j.canSpeak)return '';
    return btn('speak',play?.id===j.id?'Stop reading':'Read aloud','','secondary mini',j.id);
  }
  function label(id,text){
    for(const el of document.querySelectorAll('[data-do="speak"]')){
      if(el.dataset.id===id)el.textContent=text;
    }
  }
  function stop(){
    const p=play;
    if(!p)return;
    play=null;
    p.req.abort();
    if(p.audio){
      p.audio.onended=p.audio.onerror=null;
      p.audio.pause();
      p.audio.removeAttribute('src');
      p.audio.load();
    }
    if(p.url)URL.revokeObjectURL(p.url);
    label(p.id,'Read aloud');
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
    const p=play={id,topic:current,session:ticket,req:new AbortController()};
    if(!currentPage(p))return stop();
    label(id,'Stop reading');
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
      if(!currentPage(p))finish();
    }catch{fail()}
  }
  document.addEventListener('visibilitychange',sync);
  window.addEventListener('pagehide',stop);
  return {toggle,button,stop,sync,get active(){return !!play}};
}
