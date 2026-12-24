"use strict";

// Read the saved map returned by the local catalog. This template does not
// change any preference, load a model or initiate a second pass.
function modelRolesHTML({registry,models}={}){
  const roles=registry?.roles,reasoning=roles?.reasoning;
  const modelName=s=>typeof s==='string'&&s.trim()&&s.length<=512&&Array.from(s).length<=256&&
    !/[\x00-\x1f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(s);
  const revision=n=>Number.isSafeInteger(n)&&n>0?'Revision '+n:'';
  if(!reasoning||!['online','offline'].includes(registry.profile)||!Array.isArray(models)||
    (reasoning.selected!==''&&!modelName(reasoning.selected)))return '';
  const available=new Set(models.filter(modelName));
  const choice=reasoning.selected;
  const missing=choice!==''&&!available.has(choice);
  function option(id,label,disabled=false){
    return `<option value="${esc(id)}"${id===choice?' selected':''}${disabled?' disabled':''}>${esc(label)}</option>`;
  }
  // The empty string restores automatic selection. Null means no rollback.
  const prior=reasoning.previous;
  const restore=prior===''||available.has(prior)
    ?btn('restoreModel','Restore Reasoning · '+(prior||'Automatic'),'RefreshCw','secondary mini','reasoning_model')
    :modelName(prior)?'<p class="small">The previous Reasoning model is unavailable. Refresh after it appears in LM Studio.</p>':'';
  function config(id){
    return typeof id==='string'&&/^[a-f0-9]{24}$/.test(id)?' · Config <code>'+id+'</code>':'';
  }
  function changed(seconds){
    if(typeof seconds!=='number'||!Number.isFinite(seconds)||seconds<=0||seconds>=8640000000000)return '';
    const date=new Date(seconds*1000);
    return `<time datetime="${date.toISOString()}">${esc(date.toLocaleString([],{
      year:'numeric',month:'short',day:'numeric',hour:'numeric',minute:'2-digit'
    }))}</time>`;
  }
  function metadata(info){
    if(!info||typeof info!=='object')return '';
    const facts=[];
    for(const key of ['format','quantization','engine','version']){
      if(typeof info[key]==='string'&&/^[\w.+-]{1,64}$/.test(info[key]))facts.push(info[key]);
    }
    if(Number.isInteger(info.context_length)&&info.context_length>0&&info.context_length<2**31)
      facts.push(info.context_length.toLocaleString()+' tokens');
    if(info.vision===true)facts.push('Vision');
    if(info.trained_for_tool_use===true)facts.push('Tools');
    if(info.reasoning===true)facts.push('Reasoning');
    return facts.length?'<p>Reported · '+esc(facts.join(' · '))+'</p>':'';
  }
  function row(key,label){
    const item=roles[key];
    if(!item||!revision(item.revision))return '';
    const auto=['vision','reasoning'].includes(key)?'Automatic':'Same as chat';
    const name=item.resolved===true&&modelName(item.effective)?item.effective:'';
    const selection=item.auto===true?auto+(name?' · '+name:' · No model assigned'):name||'No model assigned';
    const before=item.previous===''?auto:modelName(item.previous)?item.previous:'';
    const date=changed(item.changedAt);
    return `<div class="role-entry">
      <dt><strong>${esc(label)}</strong><span>${revision(item.revision)}</span></dt>
      <dd><p class="role-selection"><bdi>${esc(selection)}</bdi></p>
        <p>${date||'Saved selection'}${config(item.configId)}</p>
        ${before?`<p>Previous · <bdi>${esc(before)}</bdi>${config(item.previousConfigId)}</p>`:''}
        ${metadata(item.reported)}
      </dd>
    </div>`;
  }
  const version=revision(registry.revision);
  return `<div class="model-field model-reasoning">
    <div class="model-heading"><label for="reasoningchoice">Reasoning</label><small>Complex text tasks</small></div>
    <select id="reasoningchoice" aria-describedby="reasoningchoiceGuide${missing?' reasoningMissing':''}">
      ${option('','Automatic')}
      ${missing?option(choice,choice+' · Unavailable',true):''}
      ${Array.from(available,id=>option(id,id)).join('')}
    </select>
    <p id="reasoningchoiceGuide" class="model-guide">Relay uses this model for complex text requests and second opinions. Automatic prefers a larger installed reasoning model for complex tasks and falls back to the Chat model. Everyday questions use Chat.</p>
    ${missing?'<p id="reasoningMissing" class="small">The saved model is missing from this list. Refresh LM Studio or choose another model.</p>':''}
    ${restore}
  </div>
  <details class="role-revisions">
    <summary>Saved model roles${version?' · '+version:''}</summary>
    <p class="small">${registry.profile==='offline'?'Offline':'Standard'} profile. Reported settings can change. Restore brings back the previous model choice for one role.</p>
    <dl>${row('chat','Chat & documents')}${row('tools','Agent tools')}${row('vision','Vision')}${row('reasoning','Reasoning')}</dl>
  </details>`;
}
