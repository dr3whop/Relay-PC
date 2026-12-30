"use strict";

(function mountShellLayout(){
  const root=document.documentElement;
  const shell=document.getElementById("shell");
  const main=document.getElementById("mainView");
  const nav=document.getElementById("primaryViews");
  const rail=document.getElementById("primaryRail");
  const header=main?.querySelector(".top");
  const settings=nav?.querySelector('[data-shell-view=settings]');
  if(!root||!shell||!main||!nav||!rail||!header||!settings)return;

  const phone=matchMedia("(max-width:640px)");
  const desktop=matchMedia("(min-width:901px)");
  function place(node,host,before=null){
    if(node.parentElement===host)return;
    const focused=node.contains(document.activeElement)?document.activeElement:null;
    host.insertBefore(node,before);
    focused?.focus({preventScroll:true});
  }
  function size(){
    const visible=window.visualViewport;
    const viewportHeight=Math.max(window.innerHeight,root.clientHeight);
    const input=document.activeElement?.matches("input,textarea,select,[contenteditable=true]");
    root.toggleAttribute("data-relay-keyboard",Boolean(phone.matches&&input&&visible&&visible.scale<1.1
      &&viewportHeight-visible.height>100));
  }
  function layout(){
    const legacy=root.hasAttribute("data-relay-legacy-layout");
    if(!legacy&&phone.matches){
      place(settings,header,document.getElementById("more"));
      place(nav,main);
    }else{
      place(settings,nav);
      const fixedRail=!legacy&&desktop.matches&&!shell.classList.contains("compact")
        &&!root.hasAttribute("data-relay-focus");
      if(fixedRail)place(nav,rail);
      else place(nav,header,document.getElementById("title"));
    }
    size();
  }
  new MutationObserver(layout).observe(root,{attributes:true,attributeFilter:["data-relay-legacy-layout","data-relay-focus"]});
  new MutationObserver(layout).observe(shell,{attributes:true,attributeFilter:["class"]});
  phone.addEventListener("change",layout);
  desktop.addEventListener("change",layout);
  window.visualViewport?.addEventListener("resize",size);
  document.addEventListener("focusin",size);
  document.addEventListener("focusout",()=>requestAnimationFrame(size));
  layout();
})();
