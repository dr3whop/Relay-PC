"use strict";

// A review lives only in its message. A render, refresh or reconnect must
// never start generation. Only the two explicit model buttons can do that.
function setupSecondOpinion(){
  const page=$('page');
  let active=null;
  const text=v=>typeof v==='string'&&!!v.trim();
  const model=v=>text(v)&&v.length<=256&&!/[\u0000-\u001f\u007f-\u009f]/.test(v);
  const chat=j=>j.reviewChatModel===undefined?j.model:model(j.reviewChatModel)?j.reviewChatModel:'';
  const reasoning=j=>model(j.reasoningModel)&&j.reasoningModel!==j.model&&j.reasoningModel!==chat(j)?j.reasoningModel:'';
  function eligible(j){
    return ticket&&data?.pc===true&&view==='chat'&&current&&j?.topic===current&&j.canReview===true
      &&j.state==='done'&&j.mode==='chat'&&text(j.prompt)&&text(j.answer)&&model(j.model)&&(chat(j)||reasoning(j))
      &&typeof j.id==='string'&&/^[a-f0-9]{24}$/.test(j.id)
      &&typeof j.reviewDigest==='string'&&/^[a-f0-9]{64}$/.test(j.reviewDigest)
      &&!j.error&&!j.output&&!j.plan&&!j.branched&&!j.evidence&&!j.comfyReceipt
      &&[j.files,j.links,j.targets].every(list=>Array.isArray(list)&&!list.length);
  }
  function slot(j){
    if(!eligible(j))return '';
    const original=chat(j),other=reasoning(j);
    return `<div class="second-opinion" id="opinion-${j.id}" data-source="${j.reviewDigest}" data-job="${j.id}">
      <div class="opinion-controls">
        ${original?`<button type="button" class="mini secondary" data-opinion="chat" title="Review this exchange with ${esc(original)}">Second opinion${other||original!==j.model?' · Chat':''}</button>`:''}
        ${other?`<button type="button" class="mini secondary" data-opinion="reasoning" title="Review this exchange with ${esc(other)}" aria-label="Second opinion with Reasoning, ${esc(other)}">Second opinion · Reasoning</button>`:''}
      </div>
      <div class="opinion-status" role="status" aria-live="polite" aria-atomic="true"></div>
      <div class="opinion-panel" hidden></div>
    </div>`;
  }
  const button=(root,action)=>root.querySelector(`button[data-opinion="${action}"]`);
  function currentRoot(r){
    const j=topicData.find(item=>item.id===r.id),root=$('opinion-'+r.id);
    if(eligible(j)&&r.session===ticket&&r.scope===data.draftScope&&r.offline===data.offline
        &&r.topic===current&&j.reviewDigest===r.digest&&r.prompt===j.prompt&&r.answer===j.answer
        &&r.model===j.model&&r.original===chat(j)&&r.other===reasoning(j)&&root?.dataset.source===r.digest&&page.contains(root))return root;
    return null;
  }
  function cleanup(restoreFocus=false){
    const r=active;
    active=null;
    if(!r)return;
    r.controller?.abort();
    const panel=r.root.querySelector('.opinion-panel');
    panel.hidden=true;
    panel.replaceChildren();
    r.root.querySelector('.opinion-status').textContent='';
    r.root.querySelector('.opinion-controls').hidden=false;
    if(restoreFocus)button(r.root,r.role)?.focus();
  }
  function loading(r,root){
    r.root=root;
    root.querySelector('.opinion-controls').hidden=true;
    root.querySelector('.opinion-status').textContent=`Reviewing with ${r.role==='chat'?'Chat':'Reasoning'}…`;
    const panel=root.querySelector('.opinion-panel');
    panel.innerHTML='<button type="button" class="mini secondary danger" data-opinion="stop" aria-label="Stop second opinion">Stop</button>';
    panel.hidden=false;
  }
  function sync(){
    if(!active)return;
    const root=currentRoot(active);
    if(!root)cleanup();
    else if(root!==active.root){
      // The previous DOM was replaced. Only an in-flight request may follow
      // the same source. Completed reviews have no separate persisted copy.
      if(active.controller)loading(active,root);
      else cleanup();
    }
  }
  function result(r,v){
    if(v?.id!==r.id||v.digest!==r.digest||v.role!==r.role||v.verified!==false
        ||!model(v.model)||!Number.isSafeInteger(v.elapsedMs)||v.elapsedMs<0
        ||!text(v.text)||v.text.length>6000||Array.from(v.text).length>3000)
      throw Error('This review did not match the request. The original answer is unchanged.');
    return `<div class="opinion-meta">${esc(v.model)} · ${(v.elapsedMs/1000).toFixed(1)} s · Disappears when you leave this chat</div>
      <div class="opinion-text" dir="auto">${esc(v.text)}</div>`;
  }
  async function start(j,role,root){
    const r={session:ticket,scope:data.draftScope,offline:data.offline,topic:current,
      id:j.id,digest:j.reviewDigest,prompt:j.prompt,answer:j.answer,model:j.model,
      original:chat(j),other:reasoning(j),role,root,controller:new AbortController()};
    active=r;
    loading(r,root);
    button(root,'stop').focus({preventScroll:true});
    let html,failed=false;
    try{
      const v=await api('second_opinion',{id:r.id,role,digest:r.digest},null,r.controller.signal);
      html=result(r,v);
    }catch(error){
      failed=true;
      html=`<div class="err">${esc(error?.message||'The review could not finish.')}</div>`;
    }
    if(active!==r)return;
    sync();
    if(active!==r)return;
    r.controller=null;
    const focus=document.activeElement===button(r.root,'stop');
    r.root.querySelector('.opinion-status').textContent=failed?'Review unavailable':'Second opinion · Unverified';
    r.root.querySelector('.opinion-panel').innerHTML=html+'<button type="button" class="mini secondary" data-opinion="dismiss" aria-label="Dismiss second opinion">Dismiss</button>';
    if(focus)button(r.root,'dismiss').focus({preventScroll:true});
  }
  page.addEventListener('click',event=>{
    const clicked=event.target.closest('button[data-opinion]'),root=clicked?.closest('.second-opinion');
    if(!root||!page.contains(root))return;
    sync();
    const role=clicked.dataset.opinion;
    if(role==='stop'||role==='dismiss'){
      if(active?.root===root&&!!active.controller===(role==='stop'))cleanup(true);
      return;
    }
    const j=topicData.find(item=>item.id===root.dataset.job);
    if(!eligible(j)||root.dataset.source!==j.reviewDigest||root!==$('opinion-'+j.id)
        ||!(role==='chat'&&chat(j)||role==='reasoning'&&reasoning(j)))return;
    if(active?.controller){
      button(active.root,'stop').focus();
      return;
    }
    if(active?.root===root)return;
    cleanup();
    start(j,role,root);
  });
  return {slot,sync,cleanup};
}
