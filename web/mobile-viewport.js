"use strict";

// Layout viewport dimensions handle browser chrome. The visual viewport adds
// the keyboard's visible height and Safari's focus-induced viewport offset.
(()=>{
  const viewport=window.visualViewport;
  if(!viewport)return;
  const narrow=matchMedia('(max-width:640px), (pointer:coarse) and (max-width:950px)');
  const root=document.documentElement;
  let frame=0;
  function update(){
    frame=0;
    const fit=narrow.matches&&Math.abs(viewport.scale-1)<.01&&viewport.height>0;
    const height=fit?Math.floor(viewport.height)+'px':'';
    const offset=fit?Math.max(0,Math.round(viewport.offsetTop))+'px':'';
    for(const [key,value] of [['--relay-visible-height',height],['--relay-visible-top',offset]]){
      if(root.style.getPropertyValue(key)!==value)root.style.setProperty(key,value);
    }
  }
  function schedule(){if(!frame)frame=requestAnimationFrame(update)}
  viewport.addEventListener('resize',schedule);
  viewport.addEventListener('scroll',schedule);
  window.addEventListener('resize',schedule);
  window.addEventListener('pageshow',schedule);
  schedule();
})();
