"use strict";

// The server binds the numbered subject to the job and verifies the original
// file. Keep older, ID-based receipts bound to their exact job as well.
function validRenderImage(id,name){
  if(typeof name!=='string'||name.length>220||Array.from(name).length>110)return false;
  if(!/\.(png|jpe?g|webp|bmp|gif)$/.test(name))return false;
  const stem=name.slice(0,name.lastIndexOf('.'));
  return stem==='Relay-render-'+id||
    (/^[\p{L}\p{N}\p{M}]+(?: [\p{L}\p{N}\p{M}]+)*(?: \((?:[2-9]|[1-9]\d{1,3}|10000)\))?$/u.test(stem)&&
      !/^(?:CON|PRN|NUL|AUX|(?:LPT|COM)[0-9¹²³])$/i.test(stem));
}

// The authorized server receipt is the only source of render state. This
// renderer never reads the prompt, submits a workflow or polls ComfyUI.
function renderReceipt(job){
  const receipt=job?.comfyReceipt;
  if(!receipt||job.branched||!['comfy','agent'].includes(job.mode)||data?.pc!==true)return '';
  const invalid='<p class="render-warning" role="status">Relay could not confirm this render. Check ComfyUI and Relay Files before starting another.</p>';
  const {state,workflow,workflowVersion,promptId,seed,output}=receipt;
  const video=workflow==='auto-video'||workflow==='auto-animate';
  const generated=video||workflow==='auto-image';
  const noun=video?'video':'image';
  const active=job.state==='queued'||job.state==='running';
  const stopped=job.state==='failed'||job.state==='cancelled';
  const accepted=typeof promptId==='string'&&/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(promptId);
  if(typeof job.id!=='string'||!/^[0-9a-f]{24}$/.test(job.id)||
    typeof workflow!=='string'||workflow.length>220||Array.from(workflow).length>110||
    (generated?job.mode!=='comfy':!/^.+\.json$/i.test(workflow))||
    /[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(workflow)||
    typeof workflowVersion!=='string'||!/^[a-f0-9]{64}$/.test(workflowVersion)||
    (promptId!==null&&!accepted)||(!active&&!stopped&&job.state!=='done'))return invalid;
  // Never convert the potentially 64-bit seed to a JavaScript Number.
  if(seed!==null&&(typeof seed!=='string'||!/^(0|[1-9]\d{0,19})$/.test(seed)||BigInt(seed)>=2n**64n))return invalid;
  const saved=state==='saved'&&job.state==='done'&&accepted&&typeof output==='string'&&
    output===job.output&&(video?output==='Relay-render-'+job.id+'.mp4':validRenderImage(job.id,output));
  const recheck=stopped&&accepted&&receipt.canRecheck===true&&!data.offline&&
    ['pending','unresolved','publishing','saved'].includes(state);
  const stopLimit='Stop ends Relay’s checks. ComfyUI may keep rendering.';
  let title,hint='',extra='',tone='working';
  if(saved){
    title=video?'Video file verified':'Image file verified';tone='saved';
    if(video)hint='Relay checked the MP4 file. Play it to review the visuals.';
    extra=video?`<div class="render-output"><div><bdi>${esc(output)}</bdi>
      ${btn('playRender','Preview video','Play','secondary',output)}
      ${btn('download','Download video','Download','secondary',output)}</div></div>`:`<div class="render-output">
      <span class="render-thumb" role="img" aria-label="Rendered image preview">${imagePreview(output)}</span>
      <div><bdi>${esc(output)}</bdi>${btn('download','Download image','Download','secondary',output)}
        ${typeof setupImageMask==='function'&&data.pc&&!data.offline&&output.endsWith('.png')?
          btn('imageMask','Mask a region','Image','secondary',job.id):''}</div>
    </div>`;
  }else if(job.state==='done')return invalid;
  else if(state==='approved'&&!accepted){
    title=active?'Approved · waiting to submit':'Stopped before submission';
    if(active)hint=stopLimit;
  }else if(state==='submitting'&&!accepted&&active){
    title='Waiting for ComfyUI to confirm submission';hint=stopLimit;
  }else if((state==='unresolved'||state==='submitting')&&!accepted){
    title='Submission unconfirmed';tone='warning';
    hint='No prompt ID was confirmed. Check the ComfyUI queue before requesting another render. Relay will not resubmit this one.';
  }else if(state==='failed'||state==='cancelled'){
    title=state==='cancelled'?'Render interrupted':accepted?'Render failed':'Workflow rejected';
    tone='warning';hint='Check the result in ComfyUI before starting another render.';
  }else if(accepted&&['pending','unresolved','publishing','saved'].includes(state)){
    const local=state==='publishing'||state==='saved';
    if(active){
      title=local?'Verifying the '+noun+' in Relay Files':state==='pending'?'Accepted · waiting for the '+noun:'Rechecking the original render';
      hint=local?'Stop cannot undo a completed save.':stopLimit;
    }else{
      title=local?(video?'Video':'Image')+' check incomplete':job.state==='cancelled'?'Relay stopped checking':'Render unconfirmed';
      tone='warning';
      hint=local?(video?'A video':'An image')+' may already be in Relay Files.':'ComfyUI may still be rendering.';
      if(recheck){
        hint+=local?' Recheck verifies the existing file.':' Recheck can import the verified '+noun+'.';
        hint+=' It never queues a second render.';
        // The action route resolves the confirmed prompt ID from this Relay job.
        extra=btn('retry','Recheck render','RefreshCw','secondary',job.id);
      }else hint+=' Check the original job before requesting another render.';
    }
  }else return invalid;
  return `<section class="render-receipt rr-${tone}" aria-label="ComfyUI receipt">
    <div class="rr-heading"><strong>ComfyUI</strong><span role="status">${title}</span></div>
    <div class="rr-workflow"><bdi>${esc(workflow)}</bdi>
      <small title="Workflow SHA-256 · ${workflowVersion}">Revision ${workflowVersion.slice(0,12)}</small></div>
    ${accepted?`<p class="small">Prompt ID <bdi>${esc(promptId)}</bdi></p>`:''}
    ${seed!==null?`<p class="small">Seed <bdi>${seed}</bdi></p>`:''}
    ${hint?`<p class="small">${hint}</p>`:''}
    ${extra}
  </section>`;
}
