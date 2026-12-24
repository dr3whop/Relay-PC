"use strict";

// Only a rectangle, a solid color and the verified source digest leave this
// editor. Relay derives the PNG again from the stored original.
function setupImageMask(){
  const fields=['x','y','width','height'];
  const allowed=()=>ticket&&data?.pc===true&&data.offline===false&&data.workspace?.project==='owner'&&!changingProject;
  const hash=value=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);
  const validColor=value=>typeof value==='string'&&/^#[0-9a-f]{6}$/.test(value);
  const markup='<section id="maskEditor" class="stack">'+
    '<p class="hint">Fill a rectangle with one solid color on this PC. The original stays in Relay Files. No new render is requested.</p>'+
    '<p id="maskStatus" class="small" role="status">Checking the original render…</p>'+
    '<div class="stack" id="maskTools" hidden>'+
    '<div class="mask-stage"><canvas id="maskPreview" role="img" aria-label="Masked copy preview"></canvas></div>'+
    '<p class="small" id="maskHelp">Drag on the preview or enter the area in original pixels. Coordinates start at the top left.</p>'+
    '<fieldset id="maskFields" aria-label="Rectangle and fill" aria-describedby="maskHelp">'+
      '<label>Left<input type="number" id="maskX" min="0" step="1"></label>'+
      '<label>Top<input type="number" id="maskY" min="0" step="1"></label>'+
      '<label>Width<input type="number" id="maskWidth" min="1" step="1"></label>'+
      '<label>Height<input type="number" id="maskHeight" min="1" step="1"></label>'+
      '<label>Fill<input type="color" id="maskSwatch" value="#185e51"></label>'+
      '<label>Hex color<input id="maskColor" maxlength="7" value="#185e51" spellcheck="false" autocomplete="off"></label>'+
    '</fieldset>'+
    '<div class="row wrap"><button type="button" class="secondary" id="maskCompare">Show original</button>'+
      '<button type="button" id="maskReset">Reset</button>'+
      '<button type="button" class="primary" id="maskSave" disabled>Save masked copy</button></div>'+
    '<div id="maskPrevious" hidden><label>Recent copies<select id="maskHistory"></select></label>'+
      '<button id="maskRecheck" class="secondary" type="button">Recheck copy</button></div>'+
    '</div><p id="maskError" role="alert" class="err"></p>'+
    '<div id="maskResult" class="stack" role="status" hidden><p id="maskSummary"></p>'+
      '<details><summary>Source and copy checks</summary><p class="small" id="maskProof"></p></details>'+
      '<button type="button" id="maskDownload" class="secondary" data-do="download">Download verified copy</button></div>'+
    '<button id="maskClose" type="button">Close</button></section>';
  let active=null;
  function cleanup(){
    const s=active;
    if(!s)return;
    active=null;
    s.controller.abort();
    s.bitmap?.close();
    s.canvas.width=s.canvas.height=0;
    window.removeEventListener('pagehide',cleanup);
  }
  async function open(id){
    if(!allowed()||typeof id!=='string'||!/^[0-9a-f]{24}$/.test(id))return;
    cleanup();
    popup('Mask a region',markup,'imageMask');
    const canvas=$('maskPreview'),save=$('maskSave'),error=$('maskError'),status=$('maskStatus');
    const history=$('maskHistory'),recheck=$('maskRecheck'),compare=$('maskCompare'),reset=$('maskReset');
    const color=$('maskColor'),swatch=$('maskSwatch'),result=$('maskResult');
    const inputs={x:$('maskX'),y:$('maskY'),width:$('maskWidth'),height:$('maskHeight')};
    const ref={ticket,current,pageGeneration,scope:data.draftScope,version:data.workspace.version};
    const s=active={controller:new AbortController(),canvas};
    const signal=s.controller.signal;
    const formatError='Could not verify the image and its receipt. Reopen the original render.';
    let source,w,h,drag,busy=false,before=false,edits=[];
    function fresh(){
      if(active!==s)return false;
      if(liveDialog==='imageMask'&&$('dialog').open&&$('maskPreview')===canvas&&allowed()&&
          ref.ticket===ticket&&ref.current===current&&ref.pageGeneration===pageGeneration&&
          ref.scope===data.draftScope&&ref.version===data.workspace.version)return true;
      cleanup();
      return false;
    }
    const ready=()=>!!s.bitmap&&!busy&&fresh();
    $('maskClose').onclick=()=>{if(fresh()){cleanup();closePop()}};
    window.addEventListener('pagehide',cleanup);

    const validRect=r=>r?.sourceWidth===w&&r.sourceHeight===h&&fields.every(k=>Number.isSafeInteger(r[k]))&&
      r.x>=0&&r.y>=0&&r.width>0&&r.height>0&&r.x+r.width<=w&&r.y+r.height<=h&&r.width*r.height<w*h;
    const validEdit=r=>typeof r?.name==='string'&&/^Relay-mask-[a-f0-9]{24}-[a-f0-9]{24}\.png$/.test(r.name)&&
      r.name.startsWith('Relay-mask-'+id+'-')&&validColor(r.color)&&validRect(r.rect)&&['saved','publishing'].includes(r.state);
    const read=()=>({x:inputs.x.valueAsNumber,y:inputs.y.valueAsNumber,width:inputs.width.valueAsNumber,
      height:inputs.height.valueAsNumber,sourceWidth:w,sourceHeight:h});
    function show(r,fill){
      before=false;
      for(const key of fields)inputs[key].value=String(r[key]);
      if(fill)color.value=swatch.value=fill;
      paint();
    }
    function paint(){
      result.hidden=true;
      const r=read(),fill=color.value.toLowerCase(),valid=validRect(r)&&validColor(fill);
      save.disabled=!!drag||before||busy||!valid;
      error.textContent=valid?'':'Use a six-digit hex color and select less than the whole image.';
      const c=canvas.getContext('2d');
      c.clearRect(0,0,w,h);c.drawImage(s.bitmap,0,0);
      if(valid&&!before){c.fillStyle=fill;c.fillRect(r.x,r.y,r.width,r.height)}
      compare.textContent=before?'Show masked copy':'Show original';
      canvas.setAttribute('aria-label',before||!valid?'Original image':'Masked copy preview');
      status.textContent=(before||!valid?'Original':'Preview')+' · '+w+' × '+h+' px'+
        (valid?' · '+r.width+' × '+r.height+' px at '+r.x+', '+r.y+' · '+fill:'');
    }
    function options(){
      history.replaceChildren();
      $('maskPrevious').hidden=!edits.length;
      for(const item of edits){
        const option=document.createElement('option'),r=item.rect;
        option.value=item.name;
        option.textContent=(item.state==='publishing'?'Interrupted · ':'')+r.width+' × '+r.height+
          ' at '+r.x+', '+r.y+' · '+item.color;
        history.appendChild(option);
      }
    }
    function lock(value){
      busy=value;
      $('maskFields').disabled=compare.disabled=reset.disabled=recheck.disabled=history.disabled=value;
      save.disabled=value||before||!validRect(read())||!validColor(color.value.toLowerCase());
    }
    async function apply(existing){
      if(!ready()||drag||(!existing&&save.disabled))return;
      const previous=existing?edits.find(e=>e.name===history.value):null;
      if(existing&&!previous)return;
      if(previous)show(previous.rect,previous.color);
      const rect=read(),fill=color.value.toLowerCase();
      const body=previous?{op:'recheck',id,name:previous.name}:
        {op:'save',id,sourceSha256:source.sourceSha256,rect,color:fill};
      lock(true);
      result.hidden=true;error.textContent='';
      status.textContent=existing?'Checking both images…':'Saving and checking the copy. Closing now may leave a saved file.';
      try{
        const r=await api('image_mask',body,null,signal);
        if(!fresh())return;
        if(!validEdit(r)||r.id!==id||r.state!=='saved'||r.verified!==true||r.source!==source.source||
          r.sourceSha256!==source.sourceSha256||!hash(r.sha256)||r.sha256===source.sourceSha256||
          r.workflowVersion!==source.workflowVersion||r.promptId!==source.promptId||r.seed!==source.seed||
          r.color!==fill||fields.some(k=>rect[k]!==r.rect[k])||(previous&&previous.name!==r.name)||
          !Number.isSafeInteger(r.changedPixels)||r.changedPixels<1||r.changedPixels>rect.width*rect.height)
          throw Error(formatError);
        edits=[r,...edits.filter(e=>e.name!==r.name)].slice(0,20);
        options();
        $('maskSummary').textContent='Verified '+r.changedPixels+' changed pixels inside the mask. All other pixels match. Saved in Relay Files as '+r.name+'.';
        $('maskProof').textContent=[r.source,'Original SHA-256 · '+r.sourceSha256,'Copy SHA-256 · '+r.sha256,
          'Workflow SHA-256 · '+r.workflowVersion,'Prompt ID · '+r.promptId,r.seed===null?'':'Seed · '+r.seed].join('\n');
        $('maskDownload').dataset.id=r.name;
        result.hidden=false;
        status.textContent='Verified copy · '+rect.width+' × '+rect.height+' px at '+rect.x+', '+rect.y+' · '+fill;
        if(!existing)await refresh(true,true).catch(()=>{});
      }catch(e){
        if(fresh()){
          status.textContent='Copy unconfirmed. Recheck a recent copy or retry the same edit.';
          error.textContent=e?.message||formatError;
        }
      }finally{if(fresh())lock(false)}
    }
    save.onclick=()=>apply(false);
    recheck.onclick=()=>apply(true);
    history.onchange=()=>{
      const row=edits.find(e=>e.name===history.value);
      if(row&&ready())show(row.rect,row.color);
    };
    compare.onclick=()=>{if(ready()){before=!before;paint()}};
    reset.onclick=()=>{
      if(!ready())return;
      const width=Math.max(1,Math.floor(w/3)),height=Math.max(1,Math.floor(h/3));
      show({x:Math.floor((w-width)/2),y:Math.floor((h-height)/2),width,height},'#185e51');
    };
    for(const el of [...Object.values(inputs),color,swatch])el.oninput=()=>{
      if(!ready())return;
      before=false;
      if(el===swatch)color.value=swatch.value;
      else if(validColor(color.value.toLowerCase()))swatch.value=color.value.toLowerCase();
      paint();
    };
    function point(e){
      const box=canvas.getBoundingClientRect();
      const pos=(v,start,length,px)=>Math.min(px,Math.max(0,Math.round((v-start)*px/length)));
      return [pos(e.clientX,box.left,box.width,w),pos(e.clientY,box.top,box.height,h)];
    }
    canvas.onpointerdown=e=>{
      if(!ready()||drag||e.button!==0||e.isPrimary===false)return;
      canvas.setPointerCapture(e.pointerId);
      drag={id:e.pointerId,from:point(e),old:read()};
      save.disabled=true;
    };
    canvas.onpointermove=canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=e=>{
      if(!drag||drag.id!==e.pointerId||!ready())return;
      const {old,from:[a,b]}=drag,[x,y]=point(e);
      if(e.type!=='pointermove')drag=null;
      if(x===a||y===b||e.type==='pointercancel'||e.type==='lostpointercapture')show(old);
      else show({x:Math.min(x,a),y:Math.min(y,b),width:Math.abs(x-a),height:Math.abs(y-b)});
    };
    try{
      source=await api('image_mask',{op:'source',id},null,signal);
      if(!fresh())return;
      w=source?.sourceWidth;h=source?.sourceHeight;
      if(![w,h].every(v=>Number.isSafeInteger(v)&&v>0&&v<=2048)||w*h<=1||
        source.id!==id||!validRenderImage(id,source.source)||!source.source.endsWith('.png')||!hash(source.sourceSha256)||
        !hash(source.workflowVersion)||!Array.isArray(source.edits)||source.edits.length>20||
        !source.edits.every(validEdit))throw Error(formatError);
      const blob=await api('download',{name:source.source},null,signal);
      if(!fresh())return;
      if(!blob?.size||blob.size>8388608)throw Error(formatError);
      const digest=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
      if(!fresh())return;
      if(Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,'0')).join('')!==source.sourceSha256)
        throw Error(formatError);
      const bitmap=await createImageBitmap(blob);
      if(!fresh()){bitmap.close();return}
      if(bitmap.width!==w||bitmap.height!==h){bitmap.close();throw Error(formatError)}
      s.bitmap=bitmap;
      canvas.width=w;canvas.height=h;
      inputs.x.max=w-1;inputs.y.max=h-1;inputs.width.max=w;inputs.height.max=h;
      edits=source.edits;
      options();
      reset.onclick();
      $('maskTools').hidden=false;
    }catch(e){
      if(fresh()){
        status.textContent='The original could not be opened.';
        error.textContent=e?.message||formatError;
      }
    }
  }
  return {open,cleanup};
}
