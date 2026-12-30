"use strict";

// PC preferences belong to this workspace. A paired browser uses its system theme or an explicitly shared appearance.
// Focus stays temporary and changes only layout.
function setupAppearance({defaultTheme='system'}={}){
  const root=document.documentElement.dataset,focus=document.getElementById('focusView');
  if(!focus)return;
  const dark=window.matchMedia?.('(prefers-color-scheme: dark)');
  const options={
    theme:['system','paper','midnight'],accent:['forest','ocean','iris'],
    size:['16','18','20'],density:['comfortable','compact'],
    scenery:[true,false],reduceMotion:[false,true],legacyLayout:[false,true]
  };
  const defaults=()=>({...Object.fromEntries(Object.entries(options).map(([key,values])=>[key,values[0]])),theme:defaultTheme});
  const unavailable='Changes apply here, but this browser could not save them. Earlier choices may return on reload.';
  let key='',paired=false,shared=null,prefs=defaults(),status='';

  function theme(){
    const selected=paired?(shared?.theme||'system'):prefs.theme;
    if(key||paired)root.relayTheme=selected==='system'?(dark?.matches?'midnight':'paper'):selected;
  }
  dark?.addEventListener('change',theme);
  function apply(){
    if(!key){
      for(const name of ['Theme','Accent','Size','Density','Scenery','Motion','LegacyLayout'])delete root['relay'+name];
      theme();
      if(shared)root.relayAccent=shared.accent;
      return;
    }
    theme();
    root.relayAccent=prefs.accent;
    root.relaySize=prefs.size;
    root.relayDensity=prefs.density;
    root.relayScenery=prefs.scenery?'show':'hide';
    root.relayMotion=prefs.reduceMotion?'reduce':'system';
    if(prefs.legacyLayout)root.relayLegacyLayout='on';
    else delete root.relayLegacyLayout;
  }
  function setFocus(on){
    if(on&&key)root.relayFocus='on';
    else delete root.relayFocus;
    focus.hidden=!key;
    focus.setAttribute('aria-pressed',String(!!root.relayFocus));
    focus.title=root.relayFocus?'Leave focus view (Esc)':'Enter focus view';
  }
  focus.setAttribute('aria-label','Focus');
  focus.onclick=()=>setFocus(!root.relayFocus);
  document.addEventListener('keydown',event=>{
    if(event.key!=='Escape'||!root.relayFocus||event.defaultPrevented||event.isComposing||
       event.repeat||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey||
       document.querySelector('dialog[open]'))return;
    setFocus(false);
  });

  function sync(home){
    const scope=home?.pc===true&&typeof home.draftScope==='string'&&/^[\w-]{16,128}$/.test(home.draftScope)
      ?'relay.appearance.v1.'+home.draftScope:'';
    const phone=home?.pc===false,offered=home?.identity?.appearance;
    const grant=phone&&options.theme.includes(offered?.theme)&&options.accent.includes(offered?.accent)
      ?{theme:offered.theme,accent:offered.accent}:null;
    if(scope===key&&phone===paired&&grant?.theme===shared?.theme&&grant?.accent===shared?.accent)return;
    paired=phone;
    shared=grant;
    key=scope;
    prefs=defaults();
    status='';
    setFocus(false);
    document.getElementById('appearancePanel')?.replaceChildren();
    if(key){
      try{
        const text=window.localStorage.getItem(key);
        if(text){
          const saved=JSON.parse(text);
          for(const [name,values] of Object.entries(options)){
            if(values.includes(saved?.[name]))prefs[name]=saved[name];
          }
        }
      }catch(error){
        status=error instanceof SyntaxError?'Saved appearance could not be read. Showing defaults.':
          'Local storage is unavailable. Changes may last only until you reload.';
      }
    }
    apply();
  }

  function mount(){
    const panel=document.getElementById('appearancePanel');
    if(!key||!panel)return;
    panel.innerHTML=`<details>
      <summary>Appearance</summary>
      <div class="stack">
        <div class="appearance-sample"><strong>Live preview</strong><p>What makes a solar eclipse?</p></div>
        <div class="appearance-grid">
          <label>Theme<select name="theme">
            <option value="system">System</option><option value="paper">Paper</option><option value="midnight">Midnight</option>
          </select></label>
          <label>Accent<select name="accent">
            <option value="forest">Forest</option><option value="ocean">Ocean</option><option value="iris">Iris</option>
          </select></label>
          <label>Chat text<select name="size">
            <option value="16">16 px</option><option value="18">18 px</option><option value="20">20 px</option>
          </select></label>
          <label>Spacing<select name="density">
            <option value="comfortable">Comfortable</option><option value="compact">Compact</option>
          </select></label>
          <label class="appearance-check"><input name="scenery" type="checkbox">Show scenery</label>
          <label class="appearance-check"><input name="reduceMotion" type="checkbox">Reduce motion</label>
          <label class="appearance-check"><input name="legacyLayout" type="checkbox">Use previous layout</label>
        </div>
        <p class="small">Use Focus above the chat to hide the sidebar and past steps. Press Esc to return.</p>
        <div class="appearance-save"><button type="button" class="secondary">Reset appearance</button>
          <p class="small" role="status"></p></div>
      </div>
    </details>`;
    const owner=key,reset=panel.querySelector('button'),message=panel.querySelector('[role=status]');
    const current=()=>key===owner&&reset.isConnected&&panel===document.getElementById('appearancePanel');
    const controls=panel.querySelectorAll('select,input');
    function display(){
      for(const input of controls){
        if(input.type==='checkbox')input.checked=prefs[input.name];
        else input.value=prefs[input.name];
      }
      message.textContent=status||'Saved locally in this browser when you make a change.';
    }
    function save(clear){
      apply();
      try{
        if(clear)window.localStorage.removeItem(key);
        else{
          const saved={...prefs};
          if(!saved.legacyLayout)delete saved.legacyLayout;
          window.localStorage.setItem(key,JSON.stringify(saved));
        }
        status=clear?'Appearance reset.':'Appearance saved in this browser.';
      }catch{status=unavailable}
      display();
    }
    for(const input of controls){
      input.onchange=()=>{
        if(!current())return;
        const value=input.type==='checkbox'?input.checked:input.value;
        if(!Object.hasOwn(options,input.name)||!options[input.name].includes(value))return;
        prefs[input.name]=value;
        save(false);
      };
    }
    reset.onclick=()=>{
      if(!current())return;
      prefs=defaults();
      save(true);
    };
    display();
  }
  const shareable=()=>key?{theme:prefs.theme,accent:prefs.accent}:null;
  return {sync,mount,shareable};
}
