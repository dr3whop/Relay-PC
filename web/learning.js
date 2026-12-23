"use strict";

// Only the server can schedule a practice trial. This view reads summaries
// and sends explicit controls for the project selected by the signed-in PC.
function setupLearning(){
  let mounted=null;
  const count=n=>Number.isSafeInteger(n)&&n>=0;
  const formatNames=new Map([['bullets','bullet count'],['json','valid JSON'],['words','word count'],['arithmetic','local arithmetic']]);
  function valid(){
    const w=data?.workspace;
    return view==='memory'&&ticket&&data?.pc===true&&typeof w?.project==='string'
      &&/^(owner|space-[a-f0-9]{24})$/.test(w.project)&&count(w.version)
      &&typeof w.memory==='boolean'&&count(w.memoryRevision);
  }
  function cleanup(){
    const s=mounted;
    if(!s)return;
    mounted=null;
    s.controller?.abort();
    s.root.onclick=null;
    s.root.replaceChildren();
  }
  function current(s){
    if(mounted!==s)return false;
    const w=data?.workspace;
    if(valid()&&s.session===ticket&&s.scope===data.draftScope&&s.root===$('learningPanel')
       &&s.offline===data.offline&&s.model===data.model&&s.project===w.project&&s.version===w.version
       &&s.memory===w.memory&&s.revision===w.memoryRevision)return true;
    cleanup();
    return false;
  }
  function validate(s,v){
    const r=v?.rule;
    if(!v||v.memory!==s.memory||v.profile!==(s.offline?'offline':'online')||
       typeof v.paused!=='boolean'||typeof v.blocked!=='boolean'||v.method!==1||
       !(v.config===null||count(v.config)&&v.config>0)||
       (v.reviewSkills!==undefined&&(!Array.isArray(v.reviewSkills)||v.reviewSkills.length>formatNames.size||
        (v.reviewSkills.length&&(!v.memory||!v.config))||new Set(v.reviewSkills).size!==v.reviewSkills.length||
        !v.reviewSkills.every(code=>formatNames.has(code))))||
       (v.enabled!==undefined&&typeof v.enabled!=='boolean')||
       (r!==null&&(!v.memory||!v.config||typeof r?.id!=='string'||!/^[a-f0-9]{24}$/.test(r.id)||
        !['pending','tested','active','reverted'].includes(r.state)||r.previous!=='direct'||
        ![r.total,r.passed,r.elapsed].every(count)||r.passed>r.total||
        (['tested','active'].includes(r.state)&&(!r.total||r.total!==r.passed)))))
      throw Error('Unexpected learning status');
    return v;
  }
  const button=(op,label,danger=false)=>'<button type="button" class="secondary mini'+
    (danger?' danger':'')+'" data-learning="'+op+'">'+label+'</button>';
  const focus=(s,op)=>s.root.querySelector('[data-learning="'+op+'"]')?.focus({preventScroll:true});
  const enabled=v=>v.memory&&!v.paused&&!v.blocked&&v.enabled!==false;
  const canToggle=v=>v.memory&&(v.paused||v.enabled!==false);
  const canUndo=v=>enabled(v)&&v.rule?.state==='active';
  const confirmations={
    undo:['Undo this rule','Return to the original calculator for future questions. Completed answers stay unchanged.'],
    forget:['Forget this case','Remove this practice result and its rule. Your original chat and attachment stay in Relay.'],
    reset:['Reset learned changes','Remove all arithmetic and format reminders, practice cases and rules for this project across model settings and profiles. Keep your files, chats and preferences.']
  };
  function controls(v){
    if(!v)return ['status'];
    const actions=['status','reset'];
    if(canToggle(v))actions.push(v.paused?'resume':'pause');
    if(v.rule)actions.push('forget');
    if(canUndo(v))actions.push('undo');
    return actions;
  }
  function description(v){
    const r=v.rule;
    if(v.unavailable)return 'A practice check was unavailable. Your original answers are unchanged.';
    if(!v.memory)return 'Project memory is off. Relay skips learning and leaves previous practice records unused.';
    if(!r)return v.blocked?'The previous calculator rule remains blocked.':
      'No practice case for these model settings yet. Relay can check new wording for a part’s share of extra grams.';
    if(r.state==='reverted'||v.blocked)return r.reason==='Undone by owner'?
      'You undid this rule. The original calculator remains in use.':
      'This rule was set aside. The original calculator remains in use.';
    if(r.state==='active')return enabled(v)?
      'The calculator rule is enabled for matching questions. No improvement on later questions has been measured.':
      'This rule is inactive while learning is off.';
    if(r.state==='tested')return 'The practice checks passed. Release checks are still pending. Your answers have not changed.';
    return 'The calculator missed a way of asking about extra grams. Relay could check the math after rewording the question. The original answer was not graded.';
  }
  function render(s,note='',error=false){
    const v=s.value,r=v?.rule;
    let body='';
    if(v){
      const reminders=v.reviewSkills?.map(code=>formatNames.get(code))||[];
      if(reminders.length){
        const paused=v.paused||v.enabled===false;
        const title=v.reviewSkills.includes('arithmetic')?'Review reminders':'Format reminders';
        body='<div class="learning-summary"><strong>'+title+'</strong>'+
          '<span class="learning-label">'+(paused?'Paused':'Active')+'</span></div>'+
          '<p>After correcting earlier drafts, Relay saved reminders about '+new Intl.ListFormat('en').format(reminders)+
          '. They apply only to matching requests in this project.</p>';
      }
      if(!reminders.length||r||v.blocked||v.unavailable){
        const label=!v.memory?'Memory off':v.paused?'Paused':v.blocked?'Blocked':
          v.enabled===false?'Off':canUndo(v)?'Rule enabled':r?.state==='pending'?'Awaiting practice':'Practice only';
        body+='<div class="learning-summary"><strong>'+(r||v.blocked?'Print log percentages':'Project learning')+'</strong>'+
          '<span class="learning-label">'+label+'</span></div><p>'+description(v)+'</p>';
      }
      if(v.paused&&v.memory)body+='<p class="small">Collection and practice are paused in this project. Review reminders are paused too.</p>';
      if(r){
        if(r.total)body+='<p class="learning-score"><b>'+r.passed+' of '+r.total+
          ' checks passed</b> · '+r.elapsed+' ms on sample print logs</p>';
        body+='<p class="small">'+(v.profile==='offline'?'Offline':'Standard')+
          ' · Model settings revision '+v.config+' · Method '+v.method+'</p>';
      }
      if(s.confirm){
        const [label,details]=confirmations[s.confirm];
        body+='<div class="learning-confirm" role="group" aria-labelledby="learnQuestion"><strong id="learnQuestion">'+
          label+'?</strong><p>'+details+'</p><div class="learning-actions">'+button('cancel','Cancel')+
          button('confirm',label,true)+'</div></div>';
      }else{
        body+='<div class="learning-actions">'+
          (canToggle(v)?button(v.paused?'resume':'pause',v.paused?'Resume learning':'Pause learning'):'')+
          (canUndo(v)?button('undo','Undo rule'):'')+(r?button('forget','Forget case',true):'')+
          button('reset','Reset learned changes',true)+'</div>';
      }
      body+='<p class="small">Calculator practice uses invented examples. Temporary chats are excluded.</p>';
    }
    s.root.innerHTML='<div class="card learning-card"><div class="split"><h2>What improved</h2>'+
      button('status','Refresh')+'</div>'+body+'<p class="learning-feedback '+(error?'danger':'small')+
      '" role="'+(error?'alert':'status')+'">'+esc(note)+'</p></div>';
  }
  function snapshot(v){
    return JSON.stringify([v.config,v.profile,v.method,v.paused,v.memory,v.blocked,v.enabled,
      v.revision,v.epoch,v.reviewSkills,v.rule?.revision,v.rule?.id,v.rule?.state,v.rule?.passed,v.rule?.total]);
  }
  async function run(s,op){
    if(!current(s)||s.controller||!controls(s.value).includes(op))return;
    const controller=s.controller=new AbortController();
    const request=body=>api('learning',body,null,controller.signal);
    s.root.setAttribute('aria-busy','true');
    for(const b of s.root.querySelectorAll('button'))b.disabled=true;
    s.confirm=null;
    let writing=false;
    try{
      const body={op};
      if(op in confirmations){
        // A case may have been forgotten or replaced during confirmation.
        const latest=await request({op:'status'});
        if(!current(s))return;
        if(snapshot(validate(s,latest))!==snapshot(s.value)){
          s.value=latest;
          render(s,'Learning status changed. Review the current settings before trying again.');
          focus(s,'status');
          return;
        }
        if(op!=='reset')body.id=s.value.rule.id;
      }
      writing=op!=='status';
      const result=await request(body);
      if(!current(s))return;
      s.value=validate(s,result);
      render(s,writing?'Project learning settings updated.':'');
      if(!s.initial)focus(s,op==='pause'?'resume':op==='resume'?'pause':'status');
    }catch{
      if(!current(s))return;
      s.value=null;
      render(s,writing?'Change unconfirmed. Refresh to check the current settings.':
        'Learning status unavailable. Refresh to try again.',true);
      if(!s.initial)focus(s,'status');
    }finally{
      if(current(s)){
        s.initial=false;
        s.controller=null;
        s.root.setAttribute('aria-busy','false');
      }
    }
  }
  function mount(){
    cleanup();
    const root=$('learningPanel');
    if(!root||!valid())return;
    const w=data.workspace;
    const s=mounted={root,session:ticket,scope:data.draftScope,offline:data.offline,model:data.model,
      project:w.project,version:w.version,memory:w.memory,revision:w.memoryRevision,initial:true,value:null};
    root.onclick=event=>{
      const clicked=event.target.closest('button[data-learning]');
      if(!clicked||!root.contains(clicked)||!current(s)||s.controller)return;
      const op=clicked.dataset.learning;
      if(op==='confirm'&&s.confirm)return run(s,s.confirm);
      if(op==='cancel'&&s.confirm){
        const previous=s.confirm;
        s.confirm=null;
        render(s);
        focus(s,previous);
        return;
      }
      if(!controls(s.value).includes(op))return;
      if(op in confirmations){
        s.confirm=op;
        render(s);
        focus(s,'cancel');
        return;
      }
      return run(s,op);
    };
    render(s,'Checking project learning…');
    return run(s,'status');
  }
  return {mount,cleanup};
}
