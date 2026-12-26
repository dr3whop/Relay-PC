"use strict";

// Decode one user-picked local file in a paused, detached media element.
// Only the preview canvas can reach the composer's normal upload path.
function setupVideoFrame({attach}){
  const maxBytes=256*1024*1024, maxSeconds=6*3600;
  const unsupported='Choose a local MP4 or WebM video. Links, playlists and streams are unsupported.';
  const decodeError='This browser could not read the video. Try another MP4 or WebM, or attach a screenshot.';
  const pad=(n,digits=2)=>String(n).padStart(digits,'0');
  const stamp=ms=>pad(Math.floor(ms/3600000))+':'+pad(Math.floor(ms/60000)%60)+':'+
    pad(Math.floor(ms/1000)%60)+'.'+pad(ms%1000,3);
  let session=null;
  function cleanup(){session?.dispose()}
  function allowed(){
    return ticket&&data?.pc===true&&['new','chat'].includes(view)&&
      (mode==='chat'||(mode==='agent'&&!namedProject()))&&!branchDraft&&!changingProject&&
      !busy&&!isUploading&&!voice.active&&!$('compose').hidden;
  }
  function full(){return files.length+pcFiles.request().targets.length>=4}

  async function inspect(file){
    if(!(file instanceof File)||!file.size||/[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]/.test(file.name))return unsupported;
    if(file.size>maxBytes)return 'Choose a smaller video, up to 256 MB.';
    const kind=/^.+\.(mp4|webm)$/i.exec(file.name)?.[1].toLowerCase();
    if(!kind||(file.type&&file.type!=='video/'+kind))return unsupported;
    // A file picker filter alone accepts a renamed text playlist. Inspect a
    // bounded header before creating any URL. CSP permits only blob: media.
    const raw=await file.slice(0,4096).arrayBuffer();
    const prefix=String.fromCharCode(...new Uint8Array(raw));
    if(kind==='mp4'){
      if(raw.byteLength<16||prefix.slice(4,8)!=='ftyp')return unsupported;
      const size=new DataView(raw).getUint32(0);
      if(size<16||size%4||size>raw.byteLength||size>=file.size||
        !/^(isom|iso[2-9]|mp4[12]|avc1|M4V )$/.test(prefix.slice(8,12))||
        /dash|cmfc|cmfs/i.test(prefix.slice(16,size)))return unsupported;
    }else if(!prefix.startsWith('\x1a\x45\xdf\xa3')||!prefix.slice(4,512).includes('\x42\x82\x84webm')){
      return unsupported;
    }
    return '';
  }
  function open(initialFile){
    if(!allowed())return;
    if(full())return notify('Remove an attachment first. Each message can include four files.');
    cleanup();
    popup('Choose a video frame',
      '<div id="videoFramePicker" class="stack">'+
      '<p class="hint">The video stays on this PC. Attach frame saves one PNG in '+
      (namedProject()?'this project':'Relay Files')+' and adds it to your draft. You decide when to send.</p>'+
      '<label>Local video<input type="file" id="frameFile" accept=".mp4,.webm,video/mp4,video/webm" aria-describedby="frameLimits"></label>'+
      '<p class="small" id="frameLimits">MP4 or WebM · Up to 256 MB, 6 hours, 12 megapixels and 4,096 pixels per side. Codec support varies by browser.</p>'+
      '<div id="frameTools" class="stack" hidden>'+
      '<div class="frame-stage"><canvas id="framePreview" role="img" aria-label="Selected video frame"></canvas></div>'+
      '<div class="frame-time"><label for="frameSeek">Position</label><output id="frameClock" for="frameSeek frameSeconds"></output></div>'+
      '<input type="range" id="frameSeek" min="0" step="1" value="0" aria-describedby="frameHint">'+
      '<div class="frame-fine"><label>Seconds<input id="frameSeconds" type="number" min="0" step="0.001" value="0" aria-describedby="frameHint"></label>'+
      '<p class="small" id="frameHint">Move the slider or enter seconds. The timestamp uses the browser’s playback position. Check the preview before attaching.</p></div></div>'+
      '<p id="frameStatus" class="small" role="status"></p><p id="frameError" class="err" role="alert"></p>'+
      '<div class="frame-actions"><button type="button" id="frameCancel">Cancel</button>'+
      '<button type="button" class="primary" id="frameAttach" disabled>Attach frame</button></div></div>','videoFrame');
    const picker=$('frameFile'),tools=$('frameTools'),canvas=$('framePreview'),slider=$('frameSeek'),
      seconds=$('frameSeconds'),clock=$('frameClock'),status=$('frameStatus'),error=$('frameError'),save=$('frameAttach');
    const scope={ticket,current,view,mode,pageGeneration,project:data.workspace?.project,
      version:data.workspace?.version,draft:data.draftScope};
    const s=session={dispose};
    let source=null;
    function dispose(){
      if(session!==s)return;
      session=null;
      window.removeEventListener('pagehide',cancel);
      release();
      picker.value='';
    }
    function cancel(){
      if(session!==s)return;
      dispose();
      if(liveDialog==='videoFrame'&&$('frameFile')===picker)closePop();
    }
    function active(m){
      if(session!==s||m!==source)return false;
      if(liveDialog==='videoFrame'&&$('dialog').open&&$('frameFile')===picker&&allowed()&&
        ticket===scope.ticket&&current===scope.current&&view===scope.view&&mode===scope.mode&&
        pageGeneration===scope.pageGeneration&&data.workspace?.project===scope.project&&
        data.workspace?.version===scope.version&&data.draftScope===scope.draft)return true;
      cancel();
      return false;
    }
    function release(){
      const m=source;
      source=null;
      if(m){
        clearTimeout(m.timer);
        const video=m.video;
        if(video){
          video.onloadedmetadata=video.onloadeddata=video.onseeked=video.onerror=null;
          video.pause();
          video.removeAttribute('src');
          video.load();
        }
        if(m.url)URL.revokeObjectURL(m.url);
      }
      tools.hidden=save.disabled=true;
      picker.disabled=seconds.disabled=slider.disabled=false;
      canvas.width=canvas.height=0;
      status.textContent=error.textContent='';
    }
    function fail(m,message){
      if(!active(m))return;
      release();
      picker.value='';
      error.textContent=message;
    }
    function watch(m){
      clearTimeout(m.timer);
      m.timer=setTimeout(()=>fail(m,'The frame took too long to load. Try a smaller video or a screenshot.'),20000);
    }
    function validSize(m){
      const {videoWidth:w,videoHeight:h}=m.video;
      return Number.isSafeInteger(w)&&Number.isSafeInteger(h)&&w>0&&h>0&&w<=4096&&h<=4096&&w*h<=12000000;
    }
    function paint(m){
      if(!active(m)||m.encoding||m.target==null)return;
      const v=m.video;
      if(v.seeking||v.readyState<2)return;
      if(!validSize(m))return fail(m,'Choose a video up to 12 megapixels and 4,096 pixels per side.');
      const at=Math.round(v.currentTime*1000);
      if(!Number.isSafeInteger(at)||at<0||Math.abs(at-m.target)>100)return fail(m,'This video could not seek to that position.');
      const w=v.videoWidth,h=v.videoHeight;
      const scale=Math.min(1,1920/Math.max(w,h),Math.sqrt(1920000/(w*h)));
      canvas.width=Math.max(1,Math.floor(w*scale));
      canvas.height=Math.max(1,Math.floor(h*scale));
      try{
        canvas.getContext('2d',{alpha:false}).drawImage(v,0,0,canvas.width,canvas.height);
      }catch{return fail(m,decodeError)}
      clearTimeout(m.timer);
      m.preview=at;
      canvas.hidden=save.disabled=false;
      canvas.setAttribute('aria-label','Video frame at '+stamp(at));
      clock.textContent=stamp(at)+' / '+stamp(m.duration);
      status.textContent='PNG at '+stamp(at)+' · '+canvas.width+' × '+canvas.height+' px'+(scale<1?' · Scaled to fit':'');
    }
    function select(ms){
      const m=source;
      if(!m||!active(m)||m.encoding||m.max==null)return;
      clearTimeout(m.timer);
      m.preview=m.target=null;
      canvas.hidden=save.disabled=true;
      status.textContent=error.textContent='';
      if(!Number.isSafeInteger(ms)||ms<0||ms>m.max){
        clock.textContent='— / '+stamp(m.duration);
        error.textContent='Enter a time between 0 and '+(m.max/1000)+' seconds with up to three decimal places.';
        return;
      }
      m.target=ms;
      slider.value=String(ms);
      slider.setAttribute('aria-valuetext',stamp(ms));
      clock.textContent=stamp(ms)+' / '+stamp(m.duration);
      status.textContent='Finding frame…';
      watch(m);
      try{
        if(Math.round(m.video.currentTime*1000)!==ms)m.video.currentTime=ms/1000;
        else paint(m);
      }catch{fail(m,decodeError)}
    }
    async function loadVideo(file){
      if(!active(source)||source?.encoding)return;
      release();
      if(!file)return;
      const m=source={};
      status.textContent='Checking local video…';
      watch(m);
      try{
        const problem=await inspect(file);
        if(!active(m))return;
        if(problem)return fail(m,problem);
        const video=m.video=document.createElement('video');
        video.autoplay=video.controls=false;
        video.disableRemotePlayback=video.disablePictureInPicture=true;
        video.muted=video.defaultMuted=video.playsInline=true;
        video.preload='auto';
        video.onerror=()=>fail(m,decodeError);
        video.onloadedmetadata=()=>{
          if(!active(m)||m.max!=null)return;
          if(!Number.isFinite(video.duration)||video.duration<=0||video.duration>maxSeconds)
            return fail(m,'Choose a video with a known duration up to 6 hours.');
          if(!validSize(m))return fail(m,'Choose a video up to 12 megapixels and 4,096 pixels per side.');
          m.duration=Math.round(video.duration*1000);
          m.max=Math.max(0,Math.ceil(video.duration*1000)-1);
          slider.max=String(m.max);
          seconds.max=String(m.max/1000);
          seconds.value='0';
          tools.hidden=false;
          select(0);
        };
        video.onloadeddata=video.onseeked=()=>paint(m);
        video.src=m.url=URL.createObjectURL(file);
      }catch{fail(m,decodeError)}
    }
    picker.onchange=()=>loadVideo(picker.files?.[0]);
    slider.oninput=()=>{
      seconds.value=String(slider.valueAsNumber/1000);
      select(slider.valueAsNumber);
    };
    seconds.oninput=()=>{
      const value=seconds.valueAsNumber*1000,ms=Math.round(value);
      select(Math.abs(value-ms)<1e-7?ms:NaN);
    };
    save.onclick=async()=>{
      const m=source;
      if(!m||!active(m)||m.preview==null||m.encoding||save.disabled)return;
      if(full()){error.textContent='Remove an attachment first.';return}
      m.encoding=save.disabled=picker.disabled=seconds.disabled=slider.disabled=true;
      status.textContent='Making PNG…';
      watch(m);
      let output;
      try{
        const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
        if(!active(m))return;
        if(!blob?.size||blob.size>8*1024*1024||blob.type!=='image/png')
          return fail(m,'Could not make a PNG under 8 MB. Try a smaller video.');
        const name='Frame '+stamp(m.preview).replace(/[:.]/g,'-')+'.png';
        output=new File([blob],name,{type:'image/png'});
      }catch{return fail(m,'Could not make a PNG. Try a screenshot instead.')}
      if(full())return fail(m,'Remove an attachment first.');
      cancel();
      await attach(output);
    };
    $('frameCancel').onclick=cancel;
    window.addEventListener('pagehide',cancel);
    picker.focus();
    if(initialFile)void loadVideo(initialFile);
  }
  return {open,cleanup};
}
