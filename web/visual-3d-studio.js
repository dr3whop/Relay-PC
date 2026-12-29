'use strict';

async function openMeshPreview(name){
  popup('Canvas · 3D Print Studio','<p id="meshLoading" role="status">Reading 3D geometry…</p>','meshPreview');
  const pending=$('meshLoading'),row=data.files?.find(f=>f.name===name);
  let report;
  try{report=await api('mesh-preview',{name,id:row?.id})}
  catch(error){if(pending.isConnected)pending.textContent=error.message;return}
  if(!pending.isConnected||liveDialog!=='meshPreview')return;
  const dims=report.dimensions.map(n=>n.toLocaleString(undefined,{maximumFractionDigits:2}));
  const materials=report.filaments.length?report.filaments:[{id:1,label:'Filament 1',color:'',manual:true}];
  const routes=[['','Unassigned'],['1','AMS slot 1'],['2','AMS slot 2'],['3','AMS slot 3'],['4','AMS slot 4'],['external','External spool']];
  const risk=report.overhangPercent===null?'Unavailable':`${report.overhangPercent}% of surface area`;
  popup('Canvas · 3D Print Studio',`<div class="stack mesh-preview">
    <strong class="mesh-title">${esc(name)}</strong>
    <p>${dims.map((d,i)=>`${'XYZ'[i]} ${d} mm`).join(' · ')} <br>${report.fits?'Fits':'Outside'} the ${report.buildVolume} mm P1S build volume.</p>
    <canvas id="meshCanvas" tabindex="0" aria-label="3D plate preview. Use the arrow keys to rotate." width="640" height="400"></canvas>
    <div class="grid2 mesh-controls">
      <div class="stack"><label for="meshStyle">View</label><select id="meshStyle"><option value="shaded">Shaded</option><option value="wire">Wireframe</option></select></div>
      <div class="stack"><label for="meshFrame">Frame</label><select id="meshFrame"><option value="plate">P1S plate</option><option value="model">Model</option></select></div>
    </div>
    <p class="hint">Est. downward overhang above plate · ${risk} at 45°.${report.orientationVerified?'':' Surface orientation is unverified.'}
      ${report.triangleCount>report.triangles.length?` Preview samples ${report.triangles.length.toLocaleString()} of ${report.triangleCount.toLocaleString()} triangles.`:''}</p>
    <fieldset class="stack mesh-mapping"><legend>First-generation AMS mapping</legend>
      ${materials.map((row,i)=>`<div class="stack mesh-material">
        ${row.manual?'<label>Material<select id="meshManualMaterial"><option>Unspecified</option><option>95A TPU</option></select></label>':''}
        <label for="meshSlot${i}">${esc(row.label||'Filament '+row.id)}${row.color?` · <canvas aria-hidden="true" class="mesh-color" width="14" height="14" data-color="${esc(row.color)}"></canvas> ${esc(row.color)}`:''}</label>
        <select id="meshSlot${i}" data-mesh-slot="${i}">${routes.map(([value,label])=>`<option value="${value}" ${String(row.slot||'')===value?'selected':''}>${label}</option>`).join('')}</select>
      </div>`).join('')}
      <p id="meshWarnings" role="status"></p>
      <small>Assignments are a preview. Apply them in the slicer before printing.</small>
    </fieldset>
  </div>`,'meshPreview');
  for(const sample of $('dialog').querySelectorAll('.mesh-color')){
    const swatch=sample.getContext('2d');
    if(swatch){swatch.fillStyle=sample.dataset.color;swatch.fillRect(0,0,14,14)}
  }
  const canvas=$('meshCanvas'),context=canvas.getContext('2d');
  if(!context)return;
  const style=$('meshStyle'),frame=$('meshFrame');
  let yaw=.64,pitch=.9,drag=null,scheduled=false;
  const half=report.buildVolume/2;
  const plate=[[-half,-half,0],[half,-half,0],[half,half,0],[-half,half,0]];
  function paint(){
    scheduled=false;if(!canvas.isConnected)return;
    const bounds=canvas.getBoundingClientRect(),pixelRatio=Math.min(2,window.devicePixelRatio||1);
    const width=canvas.width=Math.max(1,Math.round(bounds.width*pixelRatio));
    const height=canvas.height=Math.max(1,Math.round(bounds.height*pixelRatio));
    const cs=getComputedStyle(canvas),ink=cs.getPropertyValue('--ink'),base=cs.getPropertyValue('--side');
    const size=Math.max(frame.value==='plate'?report.buildVolume:1,...report.dimensions);
    const scale=Math.min(width,height)*.62/size,zCenter=report.dimensions[2]/2;
    const ca=Math.cos(yaw),sa=Math.sin(yaw),cb=Math.cos(pitch),sb=Math.sin(pitch);
    function project([x,y,z]){
      const a=x*ca-y*sa,b=x*sa+y*ca,h=z-zCenter;
      return [width/2+a*scale,height/2+(b*sb-h*cb)*scale,b*cb+h*sb];
    }
    function path(points){
      context.beginPath();context.moveTo(...points[0].slice(0,2));
      for(const point of points.slice(1))context.lineTo(...point.slice(0,2));
      context.closePath();
    }
    context.fillStyle=base;context.fillRect(0,0,width,height);
    if(frame.value==='plate'){
      context.strokeStyle=ink;context.globalAlpha=.55;context.lineWidth=pixelRatio;
      path(plate.map(project));context.stroke();
      context.globalAlpha=.23;
      for(let i=-96;i<=96;i+=32){
        context.beginPath();
        context.moveTo(...project([i,-half,0]).slice(0,2));context.lineTo(...project([i,half,0]).slice(0,2));
        context.moveTo(...project([-half,i,0]).slice(0,2));context.lineTo(...project([half,i,0]).slice(0,2));
        context.stroke();
      }
      context.globalAlpha=1;
    }
    const faces=report.triangles.map(t=>[project(t.slice(0,3)),project(t.slice(3,6)),project(t.slice(6,9))]);
    const depth=points=>points[0][2]+points[1][2]+points[2][2];
    faces.sort((a,b)=>depth(a)-depth(b));
    context.strokeStyle=ink;context.lineWidth=.75*pixelRatio;
    for(const face of faces){
      path(face);
      if(style.value==='shaded'){
        const [[x,y],[u,v],[a,b]]=face;
        const shade=(u-x)*(b-y)-(v-y)*(a-x)>0?58:46;
        context.fillStyle=`hsl(174 43% ${shade}%)`;context.fill();
      }
      context.globalAlpha=style.value==='shaded'?.32:.75;context.stroke();context.globalAlpha=1;
    }
  }
  function draw(){if(!scheduled){scheduled=true;requestAnimationFrame(paint)}}
  function rotate(dx,dy){
    yaw=(yaw+dx)%(2*Math.PI);pitch=Math.max(-1.5,Math.min(1.5,pitch+dy));draw();
  }
  canvas.addEventListener('pointerdown',event=>{
    if(!event.isPrimary)return;
    drag=[event.clientX,event.clientY];canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove',event=>{
    if(!drag||!event.isPrimary)return;
    rotate((event.clientX-drag[0])*.012,(event.clientY-drag[1])*.012);drag=[event.clientX,event.clientY];
  });
  canvas.addEventListener('lostpointercapture',()=>{drag=null});
  canvas.addEventListener('keydown',event=>{
    const direction={ArrowLeft:[-.15,0],ArrowRight:[.15,0],ArrowUp:[0,-.12],ArrowDown:[0,.12]}[event.key];
    if(direction){event.preventDefault();rotate(...direction)}
  });
  style.onchange=frame.onchange=draw;
  const observer=new ResizeObserver(()=>{if(canvas.isConnected)draw();else observer.disconnect()});
  observer.observe(canvas);
  draw();
  function warnings(){
    const cautions=[],used=new Map();
    for(const [index,row] of materials.entries()){
      const route=$('meshSlot'+index).value,id=row.label||`Filament ${row.id}`;
      const flexible=row.isTpu95a||row.manual&&$('meshManualMaterial').value==='95A TPU';
      if(flexible&&route!=='external')cautions.push(`${id}: use the external spool for 95A TPU.`);
      if(route&&used.has(route))cautions.push(`${id} and ${used.get(route)} are assigned to the same feed.`);
      if(route)used.set(route,id);
    }
    $('meshWarnings').textContent=cautions.join(' ');
  }
  $('meshManualMaterial')?.addEventListener('change',warnings);
  $('dialog').querySelectorAll('[data-mesh-slot]').forEach(select=>select.onchange=warnings);
  warnings();
}