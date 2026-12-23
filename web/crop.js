"use strict";

// The caller owns authentication and the attachment list. The editor only ever
// receives a downloaded Blob and returns a new PNG after a deliberate Save.
function setupCrop({popup,closePop,download,deriveOnServer=false}){
  const byteLimit=8*1024*1024, sideLimit=16384, pixelLimit=32*1024*1024;
  const clamp=(n,low,high)=>Math.max(low,Math.min(n,high));
  const get=id=>document.getElementById(id);
  let session=null;
  function dispose(){session?.finish(false)}

  function dimensions(w,h){
    if(!Number.isSafeInteger(w)||!Number.isSafeInteger(h)||w<1||h<1
        ||w>sideLimit||h>sideLimit||w*h>pixelLimit)
      throw Error('Choose an image up to 33.5 megapixels and 16,384 pixels on each side.');
  }
  // Check the raster signature and encoded dimensions before handing a full-size
  // file to the browser decoder. Relay Files can also contain manually added files.
  function inspect(bytes,ext){
    const view=new DataView(bytes);
    const u16=(at,little=true)=>view.getUint16(at,little);
    const u32=(at,little=true)=>view.getUint32(at,little);
    const has=(at,text)=>Array.from(text).every((v,i)=>view.getUint8(at+i)===v.charCodeAt(0));
    if(bytes.byteLength>=26){
      if(ext==='png'&&has(0,'\x89PNG\r\n\x1a\n')&&has(12,'IHDR'))
        return dimensions(u32(16,false),u32(20,false));
      if(ext==='gif'&&(has(0,'GIF89a')||has(0,'GIF87a')))return dimensions(u16(6),u16(8));
      if(ext==='bmp'&&has(0,'BM')){
        if(u32(14)===12)return dimensions(u16(18),u16(20));
        if(u32(14)>=40)return dimensions(u32(18),Math.abs(view.getInt32(22,true)));
      }
      if(ext==='webp'&&bytes.byteLength>=30&&has(0,'RIFF')&&has(8,'WEBP')){
        if(has(12,'VP8X')){
          const u24=i=>u16(i)+65536*view.getUint8(i+2);
          return dimensions(u24(24)+1,u24(27)+1);
        }
        if(has(12,'VP8L')&&view.getUint8(20)===47)
          return dimensions((u32(21)&16383)+1,((u32(21)>>>14)&16383)+1);
        if(has(12,'VP8 ')&&has(23,'\x9d\x01\x2a'))return dimensions(u16(26)&16383,u16(28)&16383);
      }
      if((ext==='jpeg'||ext==='jpg')&&has(0,'\xff\xd8')){
        let at=2;
        while(at+9<bytes.byteLength&&view.getUint8(at++)===255){
          while(at<bytes.byteLength&&view.getUint8(at)===255)at++;
          if(at+8>=bytes.byteLength)break;
          const marker=view.getUint8(at++),size=u16(at,false);
          if(marker===218||marker===217||size<2||at+size>bytes.byteLength)break;
          if(marker>=192&&marker<=207&&![196,200,204].includes(marker)&&size>=8)
            return dimensions(u16(at+5,false),u16(at+3,false));
          at+=size;
        }
      }
    }
    throw Error('This file does not match a supported image. Choose a PNG, JPEG, WebP, GIF or BMP.');
  }
  function fit(canvas,w,h,width,height){
    const scale=Math.min(width/w,height/h);
    canvas.width=Math.max(1,Math.round(w*scale));
    canvas.height=Math.max(1,Math.round(h*scale));
  }
  function point(canvas,event,w,h){
    const box=canvas.getBoundingClientRect();
    return {
      x:clamp(Math.round((event.clientX-box.left)/box.width*w),0,w),
      y:clamp(Math.round((event.clientY-box.top)/box.height*h),0,h)
    };
  }
  function outputName(name){
    const base=name.slice(0,name.lastIndexOf('.')).slice(0,98).replace(/[\ud800-\udbff]$/,'').replace(/[ .]+$/,'');
    return (base||'Image')+' - crop.png';
  }
  async function encode(image,rect){
    const canvas=document.createElement('canvas');
    const {x,y,width,height}=rect;
    canvas.width=width;canvas.height=height;
    try{
      const ctx=canvas.getContext('2d');
      if(!ctx)throw Error('Choose a smaller area to crop.');
      ctx.drawImage(image,x,y,width,height,0,0,width,height);
      const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
      if(!blob||blob.type!=='image/png'||!blob.size||blob.size>byteLimit)
        throw Error('The cropped PNG could not fit in 8 MB. Select a smaller area.');
      return blob;
    }finally{canvas.width=canvas.height=1}
  }
  const markup=`<section id="relayCrop" class="stack">
    <p id="cropName" class="small cut"></p>
    <p id="cropStatus" class="hint" role="status">Reading the original image…</p>
    <div id="cropTools" class="stack" hidden>
      <div class="crop-views">
        <div class="crop-stage"><canvas id="cropSource" tabindex="0" role="img"
          aria-label="Original image and crop selection" aria-describedby="cropHelp cropSize"></canvas></div>
        <div class="crop-detail">
          <div><strong>Crop preview</strong><p id="cropSize" class="small" aria-live="polite"></p></div>
          <div class="crop-stage"><canvas id="cropPreview" role="img" aria-label="Selected area"></canvas></div>
          <button type="button" id="cropReset" class="secondary">Reset selection</button>
        </div>
      </div>
      <p id="cropHelp" class="small">Drag to select an area or enter pixels below. Use the arrow keys on the image to move the selection. Hold Shift to resize.</p>
      <fieldset id="cropFields" aria-label="Selection in original image pixels">
        <label>Left<input id="cropX" type="number" min="0" step="1" inputmode="numeric"></label>
        <label>Top<input id="cropY" type="number" min="0" step="1" inputmode="numeric"></label>
        <label>Width<input id="cropWidth" type="number" min="1" step="1" inputmode="numeric"></label>
        <label>Height<input id="cropHeight" type="number" min="1" step="1" inputmode="numeric"></label>
      </fieldset>
    </div>
    <p id="cropError" class="err" role="alert" hidden></p>
    <div class="crop-actions">
      <p class="small">The original stays in Relay Files.</p>
      <button type="button" id="cropCancel" class="secondary">Cancel</button>
      <button type="button" id="cropSave" class="primary" disabled>Use crop</button>
    </div>
  </section>`;

  function open(name,{isCurrent=()=>true,submit}){
    dispose();
    if(typeof name!=='string'||name.length>110||!/^[^\\/:*?"<>|\x00-\x1f]+\.(png|jpe?g|webp|gif|bmp)$/i.test(name))
      throw Error('Choose an image from Relay Files.');
    popup('Crop image',markup,'crop');
    const panel=get('relayCrop'),dialog=get('dialog'),stage=get('cropSource'),preview=get('cropPreview');
    const status=get('cropStatus'),error=get('cropError'),save=get('cropSave'),reset=get('cropReset');
    const controls={x:get('cropX'),y:get('cropY'),width:get('cropWidth'),height:get('cropHeight')};
    const controller=new AbortController(),signal=controller.signal;
    let resolve,bitmap,rect,drag,w,h,sourceSha256,busy=false;
    const outcome=new Promise(done=>{resolve=done});
    const own=()=>session?.finish===finish;
    const visible=()=>own()&&dialog.open&&panel.isConnected&&get('relayCrop')===panel;
    function finish(saved,close=false){
      if(!own())return;
      const hide=close&&visible();
      session=null;
      controller.abort();
      dialog.removeEventListener('close',closed);
      bitmap?.close();
      bitmap=null;
      stage.width=stage.height=preview.width=preview.height=1;
      if(hide)closePop();
      resolve(saved);
    }
    function fresh(){
      if(visible()&&isCurrent())return true;
      finish(false,true);
      return false;
    }
    function closed(){if(!dialog.open)finish(false)}
    session={finish};
    dialog.addEventListener('close',closed);
    get('cropCancel').onclick=()=>finish(false,true);
    get('cropName').textContent=name;
    function fail(e){
      status.hidden=true;
      error.hidden=false;
      error.textContent=e?.message||'Could not crop this image. Try a different file.';
    }
    function paint(){
      const {x,y,width,height}=rect;
      const ctx=stage.getContext('2d'),sx=stage.width/w,sy=stage.height/h;
      const a=x*sx,b=y*sy,c=width*sx,d=height*sy;
      ctx.clearRect(0,0,stage.width,stage.height);
      ctx.drawImage(bitmap,0,0,stage.width,stage.height);
      ctx.fillStyle='rgba(6,28,24,.6)';
      ctx.fillRect(0,0,stage.width,b);ctx.fillRect(0,b+d,stage.width,stage.height-b-d);
      ctx.fillRect(0,b,a,d);ctx.fillRect(a+c,b,stage.width-a-c,d);
      ctx.lineWidth=7;ctx.strokeStyle='#174f42';ctx.strokeRect(a,b,c,d);
      ctx.lineWidth=3;ctx.strokeStyle='white';ctx.strokeRect(a,b,c,d);
      fit(preview,width,height,460,360);
      preview.getContext('2d').drawImage(bitmap,x,y,width,height,0,0,preview.width,preview.height);
      get('cropSize').textContent=width+' × '+height+' px';
      for(const [key,input] of Object.entries(controls))input.value=String(rect[key]);
      controls.x.max=w-1;controls.y.max=h-1;
      controls.width.max=w-x;controls.height.max=h-y;
      save.disabled=busy||!!drag||(width===w&&height===h);
      reset.disabled=busy;
      error.hidden=true;
    }
    function change(next){
      const x=clamp(next.x,0,w-1),y=clamp(next.y,0,h-1);
      rect={x,y,width:clamp(next.width,1,w-x),height:clamp(next.height,1,h-y)};
      paint();
    }
    const ready=()=>!!bitmap&&!busy&&fresh();
    reset.onclick=()=>{if(ready()){drag=null;change({x:0,y:0,width:w,height:h})}};
    for(const [key,input] of Object.entries(controls)){
      input.onchange=()=>{
        if(!ready())return;
        const value=input.valueAsNumber;
        if(Number.isFinite(value))change({...rect,[key]:Math.round(value)});
        else paint();
      };
    }
    stage.onkeydown=e=>{
      const move={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
      if(!move||!ready()||drag)return;
      e.preventDefault();
      const [dx,dy]=move;
      if(e.shiftKey)change({...rect,width:rect.width+dx,height:rect.height+dy});
      else change({...rect,x:clamp(rect.x+dx,0,w-rect.width),y:clamp(rect.y+dy,0,h-rect.height)});
    };
    stage.onpointerdown=e=>{
      if(!ready()||drag||e.button!==0||e.isPrimary===false)return;
      stage.setPointerCapture(e.pointerId);
      drag={id:e.pointerId,from:point(stage,e,w,h),previous:rect};
      save.disabled=true;
    };
    stage.onpointermove=stage.onpointerup=e=>{
      if(!drag||drag.id!==e.pointerId||!ready())return;
      const {from,previous}=drag,to=point(stage,e,w,h);
      const width=Math.abs(to.x-from.x),height=Math.abs(to.y-from.y);
      if(e.type==='pointerup')drag=null;
      if(!width||!height)change(previous);
      else change({x:Math.min(to.x,from.x),y:Math.min(to.y,from.y),width,height});
    };
    stage.onpointercancel=stage.onlostpointercapture=e=>{
      if(!drag||drag.id!==e.pointerId||!ready())return;
      const previous=drag.previous;
      drag=null;change(previous);
    };
    save.onclick=async()=>{
      if(!ready()||save.disabled||drag)return;
      busy=true;save.disabled=reset.disabled=get('cropFields').disabled=true;
      error.hidden=true;status.hidden=false;status.textContent='Preparing the new PNG…';
      try{
        const blob=deriveOnServer?null:await encode(bitmap,rect);
        if(!fresh())return;
        const filename=outputName(name),file=blob?new File([blob],filename,{type:'image/png'}):null;
        const crop={...rect,sourceWidth:w,sourceHeight:h,normalized:{
          x:rect.x/w,y:rect.y/h,width:rect.width/w,height:rect.height/h}};
        status.textContent='Saving the new image…';
        await submit({file,name:filename,crop,sourceSha256},signal);
        if(visible())finish(true,true);else finish(false);
      }catch(e){
        if(!fresh())return;
        busy=false;save.disabled=reset.disabled=get('cropFields').disabled=false;
        fail(e);
      }
    };
    async function load(){
      try{
        if(!fresh())return;
        const blob=await download(name,signal);
        if(!fresh())return;
        if(!blob||!Number.isSafeInteger(blob.size)||blob.size<1||blob.size>byteLimit)
          throw Error('Choose a nonempty image up to 8 MB.');
        const bytes=await blob.arrayBuffer();
        if(!fresh())return;
        inspect(bytes,name.split('.').pop().toLowerCase());
        if(deriveOnServer){
          const digest=await crypto.subtle.digest('SHA-256',bytes);
          if(!fresh())return;
          sourceSha256=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
        }
        // No object URL, network image or metadata is needed. The bitmap uses
        // the oriented first frame, just like Relay's local image reader.
        const loaded=await createImageBitmap(blob,{imageOrientation:'from-image'});
        if(!fresh()){loaded.close();return}
        bitmap=loaded;w=bitmap.width;h=bitmap.height;
        dimensions(w,h);
        if(w===1&&h===1)throw Error('This image is already one pixel.');
        fit(stage,w,h,1280,880);
        change({x:0,y:0,width:w,height:h});
        get('cropName').textContent=name+' · '+w+' × '+h+' px';
        status.hidden=true;get('cropTools').hidden=false;
        stage.focus({preventScroll:true});
      }catch(e){
        if(!fresh())return;
        bitmap?.close();bitmap=null;
        fail(e);
      }
    }
    load();
    return outcome;
  }
  return {open,dispose};
}
