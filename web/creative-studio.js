"use strict";

function setupCreativeStudio(){
  let current=null;

  function eligible(){
    return !!ticket&&data&&!data.offline&&(data.pc?data.workspace?.project==='owner':true);
  }
  function close(){
    const s=current;
    current=null;
    if(!s)return;
    s.abort.abort();
    clearTimeout(s.refresh);
    s.root.querySelector('video')?.pause();
    if(s.url)URL.revokeObjectURL(s.url);
  }
  const active=s=>current===s&&eligible()&&s.ticket===ticket&&s.scope===data.draftScope&&liveDialog==='creativeStudio';
  const call=(s,op,fields={})=>api('creative-studio',{op,...fields},null,s.abort.signal);
  const select=(values,label=x=>x)=>values.map(value=>'<option value="'+esc(value)+'">'+esc(label(value))+'</option>').join('');
  const action=(label,kind,i)=>'<button type="button" class="secondary" data-studio-action="'+kind+
    '" data-item="'+i+'">'+label+'</button>';

  function choices(s){
    const form=s.form;
    const preset=s.data.presets.find(item=>item.id===form.elements.preset.value);
    const photo=preset.input==='image';
    $('creativePhotoFields').hidden=!photo;
    $('creativeAdvanced').hidden=!preset.render;
    $('creativeRenderOptions').hidden=!preset.render;
    $('creativeUnavailable').hidden=preset.render;
    $('creativeUnavailable').textContent=preset.kind==='sound'?
      'No reviewed sound-effects worker is available on this PC. Stock clips are silent.':
      'Open the original in Workspace to use the existing edit and remix controls.';
    $('creativeGallery').hidden=preset.kind!=='edit'||!data.pc;
    form.elements.seconds.innerHTML=select(preset.seconds,v=>v===1?'Short preview':v+' seconds');
    if(preset.defaultSeconds)form.elements.seconds.value=String(preset.defaultSeconds);
    form.elements.aspect.innerHTML=select(preset.aspects);
    form.elements.aspect.value=preset.aspects.includes('landscape')&&preset.kind!=='image'?'landscape':preset.aspects[0]||'';
    form.elements.quality.innerHTML=select(preset.qualities);
    form.elements.adapter.disabled=!['wan-motion','wan-photo','stock-image'].includes(preset.id);
    if(form.elements.adapter.disabled)form.elements.adapter.value='0';
    $('creativeDuration').hidden=!preset.seconds.length;
    $('creativePresetInfo').textContent=preset.family;
    invalidate(s);
  }
  function invalidate(s){
    s.review=null;
    $('creativeQueue').disabled=true;
    $('creativeReviewResult').replaceChildren();
  }
  function settings(s){
    const f=s.form.elements;
    return {preset:f.preset.value,prompt:f.prompt.value.trim(),source:$('creativePhotoFields').hidden?null:(f.source.value||null),
      aspect:f.aspect.value,seconds:f.seconds.value?Number(f.seconds.value):null,
      seed:f.seed.value===''?null:Number(f.seed.value),adapter:Number(f.adapter.value),quality:f.quality.value};
  }
  function history(s){
    const panel=$('creativeHistory');
    panel.innerHTML=s.data.jobs.map((job,i)=>{
      const cfg=job.settings;
      const type=s.data.presets.find(item=>item.id===cfg.preset)?.name||cfg.preset;
      const output=job.output;
      const seed=job.receipt?.seed??cfg.seed;
      return '<article class="card stack"><strong>'+esc(type)+' · '+esc(job.state)+'</strong>'+
        '<p dir="auto">'+esc(job.prompt)+'</p><p class="small">'+esc(
          [cfg.source,cfg.aspect,cfg.seconds?cfg.seconds+' s':'',seed==null?'':'Seed '+seed].filter(Boolean).join(' · '))+'</p>'+
        (job.error?'<p role="status">'+esc(job.error)+'</p>':'')+
        (output?'<p><bdi>'+esc(output)+'</bdi></p>':'')+'<div class="library-actions">'+
        (output?action('Preview','preview',i)+action('Download','download',i):'')+
        (['queued','running'].includes(job.state)?action('Stop','stop',i):'')+
        (job.receipt?.canRecheck?action('Recheck original','recheck',i):'')+
        action('Revise settings','revise',i)+'</div><div data-studio-preview="'+i+'"></div></article>';
    }).join('')||'<p>No Studio renders in this workspace.</p>';
  }
  async function refresh(s){
    const list=await call(s,'list');
    if(!active(s))return;
    const changed=JSON.stringify(s.data.jobs)!==JSON.stringify(list.jobs);
    s.data.jobs=list.jobs;
    if(changed){
      if(s.url){URL.revokeObjectURL(s.url);s.url=null;}
      history(s);
    }
  }
  function schedule(s){
    s.refresh=setTimeout(async()=>{
      if(!active(s))return;
      if(!s.busy){
        try{await refresh(s);}
        catch(error){if(active(s))$('creativeStatus').textContent=error.message;}
      }
      if(active(s))schedule(s);
    },2200);
  }
  async function run(s,fn){
    if(!active(s)||s.busy)return;
    s.busy=true;
    try{await fn();}
    catch(error){if(active(s))$('creativeStatus').textContent=error.message;}
    finally{s.busy=false;}
  }
  function show(s){
    s.root.innerHTML='<form class="stack"><label>Preset<select name="preset">'+select(s.data.presets.map(item=>item.id),
      id=>s.data.presets.find(item=>item.id===id).name)+'</select></label><p id="creativePresetInfo" class="small"></p>'+
      '<div id="creativeRenderOptions" class="stack"><label>Scene or storyboard<textarea name="prompt" rows="3" maxlength="4000" required></textarea></label>'+
      '<div id="creativePhotoFields" class="stack" hidden><label>Photo from Workspace<select name="source"><option value="">Select an image</option>'+
      select(data.files.filter(item=>/\.(png|jpg|jpeg|webp)$/i.test(item.name)).map(item=>item.name))+'</select></label>'+
      '<label>Upload a new photo<input id="creativePhoto" type="file" accept="image/png,image/jpeg,image/webp"></label></div>'+
      '<details id="creativeAdvanced"><summary>Advanced settings</summary><div class="stack">'+
      '<label id="creativeDuration">Duration<select name="seconds"></select></label><label>Aspect<select name="aspect"></select></label>'+
      '<label>Quality<select name="quality"></select></label>'+
      '<label>Seed<input name="seed" inputmode="numeric" type="number" min="0" max="9007199254740991" step="1" placeholder="Random"></label>'+
      '<label>Matched stock LoRA<select name="adapter">'+select([0,.5,.75,1],v=>v?v+' strength':'None')+'</select></label></div></details>'+
      '<label><input name="rights" type="checkbox" required> I have permission to use the supplied material.</label>'+
      '<div class="library-actions"><button type="button" id="creativeRefine" class="secondary">Draft with Ora</button>'+
      '<button type="submit" class="primary">Review render</button><button type="button" class="secondary" id="creativeQueue" disabled>Queue render</button></div>'+
      '<div id="creativeReviewResult" class="stack"></div></div></form>'+
      '<p id="creativeUnavailable" hidden></p><div id="creativeGallery" hidden>'+btn('mediaGallery','Open Media gallery','Layers3','secondary')+'</div>'+
      '<p role="status" id="creativeStatus"></p><h3>My renders</h3><div id="creativeHistory" class="stack"></div>';
    s.form=s.root.querySelector('form');
    choices(s);
    history(s);
    s.form.oninput=event=>{if(event.target.id!=='creativePhoto')invalidate(s);};
    s.form.elements.preset.onchange=()=>choices(s);
    $('creativePhoto').onchange=event=>run(s,async()=>{
      const file=event.target.files?.[0];
      if(!file)return;
      if(!file.size||file.size>8*1024*1024)throw Error('Choose a photo up to 8 MiB.');
      const name=await uploadName(file,false);
      if(!/\.(png|jpe?g|webp)$/i.test(name))throw Error('Choose a PNG, JPEG or WebP photo.');
      const uploaded=await api('upload?name='+encodeURIComponent(name),{},file,s.abort.signal);
      if(!active(s))return;
      const choice=s.form.elements.source;
      choice.append(new Option(uploaded.name,uploaded.name));
      choice.value=uploaded.name;
      invalidate(s);
      $('creativeStatus').textContent='Photo ready.';
    });
    s.form.onsubmit=event=>{
      event.preventDefault();
      return run(s,async()=>{
        const draft=settings(s);
        const reviewed=await call(s,'review',{settings:draft,rights:s.form.elements.rights.checked});
        if(!active(s)||JSON.stringify(draft)!==JSON.stringify(settings(s)))return;
        $('creativeReviewResult').innerHTML='<p>'+esc(reviewed.message)+'</p>'+
          (reviewed.missing?.length?'<ul>'+reviewed.missing.map(name=>'<li>'+esc(name)+'</li>').join('')+'</ul>':'');
        if(['ready','stopped'].includes(reviewed.state)){s.review=reviewed.review;$('creativeQueue').disabled=false;}
      });
    };
    $('creativeQueue').onclick=()=>run(s,async()=>{
      if(!s.review)return;
      await call(s,'queue',{review:s.review});
      if(!active(s))return;
      invalidate(s);
      $('creativeStatus').textContent='Render queued.';
      await refresh(s);
    });
    $('creativeRefine').onclick=()=>run(s,async()=>{
      const draft=settings(s);
      const response=await call(s,'refine',{settings:draft});
      for(let i=0;i<90&&active(s);i++){
        if(JSON.stringify(draft)!==JSON.stringify(settings(s)))return;
        const task=await api('progress',{id:response.id},null,s.abort.signal);
        if(!active(s))return;
        if(task.state==='done'){
          s.form.elements.prompt.value=task.answer;
          invalidate(s);
          $('creativeStatus').textContent='Review and edit this draft before rendering.';
          return;
        }
        if(!['queued','running'].includes(task.state))throw Error('The prompt draft ended. Your original is still available.');
        $('creativeStatus').textContent=task.stage||'Prompt draft queued…';
        await new Promise(resolve=>setTimeout(resolve,900));
      }
    });
    $('creativeHistory').onclick=event=>{
      const button=event.target.closest('button[data-studio-action]');
      if(!button)return;
      return run(s,async()=>{
        const kind=button.dataset.studioAction, i=Number(button.dataset.item), job=s.data.jobs[i];
        if(!job)return;
        if(kind==='revise'){
          const f=s.form.elements,cfg=job.settings;
          f.preset.value=cfg.preset;choices(s);
          f.prompt.value=job.prompt;f.source.value=cfg.source||'';
          if(cfg.seconds)f.seconds.value=String(cfg.seconds);
          f.aspect.value=cfg.aspect;f.quality.value=cfg.quality;f.adapter.value=String(cfg.adapter);
          f.seed.value=job.receipt?.seed??cfg.seed??'';
          f.rights.checked=false;f.prompt.focus();
          return;
        }
        if(kind==='stop'){await api('action',{id:job.id,action:'cancel'},null,s.abort.signal);return refresh(s);}
        if(kind==='recheck'){await call(s,'recheck',{id:job.id});return refresh(s);}
        if(kind==='download'&&job.output)return download(job.output);
        if(kind==='preview'&&job.output){
          const blob=await api('download',{name:job.output},null,s.abort.signal);
          if(!active(s))return;
          for(const item of s.root.querySelectorAll('[data-studio-preview]'))item.replaceChildren();
          if(s.url)URL.revokeObjectURL(s.url);
          const video=/\.mp4$/i.test(job.output);
          const player=document.createElement(video?'video':'img');
          s.url=URL.createObjectURL(blob.slice(0,blob.size,video?'video/mp4':'image/'+job.output.split('.').at(-1)));
          player.setAttribute('aria-label',job.output);
          if(video){player.controls=true;player.playsInline=true;player.preload='metadata';}
          else{player.alt=job.output;}
          player.src=s.url;
          player.className='studio-preview';
          s.root.querySelector('[data-studio-preview="'+i+'"]').append(player);
        }
      });
    };
    schedule(s);
  }
  async function open(){
    if(!eligible())return;
    popup('Creative Studio','<div id="creativeStudioPanel" class="stack"><p role="status">Loading Creative Studio…</p></div>','creativeStudio');
    const s=current={root:$('creativeStudioPanel'),ticket,scope:data.draftScope,abort:new AbortController()};
    try{
      s.data=await call(s,'list');
      if(active(s))show(s);
    }catch(error){
      if(active(s))s.root.textContent=error.message;
    }
  }
  return {open,close,eligible};
}
