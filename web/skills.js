"use strict";

function setupSkills(){
  let opened=null,layout=null;
  const act=(label,action,index)=>'<button type="button" class="secondary" data-skill="'+action+'" data-item="'+esc(index)+'">'+esc(label)+'</button>';
  const pick=(values,label,id)=>values.map(value=>'<option value="'+esc(id(value))+'">'+esc(label(value))+'</option>').join('');
  const active=s=>opened===s&&liveDialog==='relaySkills'&&s.root.isConnected&&ticket===s.ticket&&data?.draftScope===s.scope;
  const call=(op,fields={})=>api('skill-catalog',{op,...fields});

  function show(s){
    const changed=s.skills.map((row,i)=>{
      const ref=String(i), enabled=row.state==='enabled';
      const controls=(enabled?act('Run','run',ref):'')+
        (s.pc?act('Dry trial','validate',ref)+
        (enabled?act('Disable','disable',ref):row.state==='validated'?act('Enable','enable',ref):'')+
        act('Edit description','edit',ref)+act('Versions','history',ref):'');
      return '<article class="card stack"><div><h3><bdi>'+esc(row.name)+'</bdi></h3><p class="small">'+esc(row.state)+
        ' · Revision '+Number(row.current)+(row.checkedAt?' · Checked '+esc(new Date(row.checkedAt*1000).toLocaleDateString()):'')+
        '</p></div><p dir="auto">'+esc(row.description)+'</p><p>'+esc(row.input)+' · '+esc(row.output)+'</p>'+
        '<ol>'+row.steps.map(step=>'<li>'+esc(step.replaceAll('_',' '))+'</li>').join('')+'</ol>'+
        '<div class="library-actions">'+controls+'</div></article>';
    }).join('');
    const target=s.root.querySelector('[data-skill-list]');
    target.innerHTML=changed||(s.pc?'<p>Open a completed task with a verified receipt and choose Save as skill.</p>':
      '<p>No enabled skills are shared with this browser.</p>');
  }
  function form(s,kind,row,content,button){
    const target=s.root.querySelector('[data-skill-editor]');
    target.innerHTML='<form class="card stack" data-skill-form="'+kind+'">'+content+
      '<div class="library-actions"><button type="submit" class="primary">'+button+'</button>'+
      act('Close form','close-form','')+'</div></form>';
    s.selected=row;
    target.querySelector('input,select,textarea')?.focus();
  }
  function descriptions(row){
    return '<label>Skill name<input name="skillName" maxlength="60" required value="'+esc(row?.name)+'"></label>'+
      '<label>Purpose<textarea name="description" rows="3" maxlength="240" required>'+esc(row?.description)+'</textarea></label>';
  }
  function runForm(s,row){
    const hint='<p>'+esc(row.output)+'</p>';
    if(row.recipe==='print'){
      const files=data.files.filter(file=>/\.(xlsx|csv)$/i.test(file.name));
      form(s,'run',row,hint+'<label>Workspace print log<select name="file" required>'+
        '<option value="">Choose a CSV or XLSX</option>'+pick(files,f=>f.name,f=>f.name)+'</select></label>',
        'Start verified report');
    }else if(row.recipe==='folder'){
      form(s,'run',row,hint+'<label>PC folder path<input name="folder" autocomplete="off" required></label>','Preview folder plan');
    }else{
      form(s,'run',row,hint+'<p>The Desktop controls ask for fresh permission before moving any matching windows.</p>',
           'Open Desktop review');
    }
  }
  async function refresh(s){
    const result=await call('list');
    if(!active(s))return;
    s.skills=result.skills;s.devices=result.devices;
    show(s);
  }
  function message(s,text){
    if(active(s))s.root.querySelector('[data-skill-status]').textContent=text;
  }
  function closeForm(s){
    s.selected=null;s.request=null;
    s.root.querySelector('[data-skill-editor]').replaceChildren();
  }
  async function run(s, operation){
    if(!active(s)||s.busy)return;
    s.busy=true;
    try{await operation();}
    catch(error){message(s,error.message);}
    finally{s.busy=false;}
  }
  async function versions(s,row){
    const restored=await call('history',{id:row.id,revision:row.current});
    if(!active(s))return;
    const revision=restored.versions.filter(entry=>entry.revision!==row.current);
    const opts=pick(revision,entry=>'Revision '+entry.revision+' · '+entry.name,entry=>entry.revision);
    const shares=row.shareable&&row.state==='enabled'?'<div class="stack"><strong>Paired browsers</strong>'+
      (s.devices.map((device,i)=>'<div class="listrow"><span>Browser '+esc(new Date(device.created*1000).toLocaleString())+
       '</span>'+act(restored.shared.includes(device.id)?'Revoke sharing':'Share skill','share',i)+'</div>').join('')||
       '<p>No active paired browsers.</p>')+'</div>':'';
    s.selected=row;
    s.shared=restored.shared;
    const target=s.root.querySelector('[data-skill-editor]');
    target.innerHTML='<section class="card stack"><h3>Versions and sharing</h3>'+
      (revision.length?'<form class="stack" data-skill-form="restore"><label>Previous revision<select name="previous">'+
       opts+'</select></label><button class="secondary" type="submit">Restore as draft</button></form>':
      '<p>No prior revisions.</p>')+shares+act('Close form','close-form','')+'</section>';
  }
  async function open(job=''){
    if(!ticket||data?.offline||job&&!data.pc)return;
    popup('Skills','<section id="relaySkillsPanel" class="stack"><p role="status" data-skill-status>Loading skills…</p>'+
      '<div data-skill-editor></div><div class="stack" data-skill-list></div></section>','relaySkills');
    const s=opened={ticket,scope:data.draftScope,pc:data.pc,root:$('relaySkillsPanel'),skills:[],selected:null,job};
    await run(s,async()=>{
      await refresh(s);
      message(s,'');
      if(active(s)&&job)form(s,'capture',null,'<h3>Save the verified procedure</h3>'+descriptions()+
        act('Suggest details with Ora','suggest',''),'Save draft');
    });
    if(!active(s))return;
    s.root.addEventListener('click',event=>{
      const button=event.target.closest('button[data-skill]');
      if(!button)return;
      const {skill:action,item}=button.dataset;
      run(s,async()=>{
        if(action==='close-form')return closeForm(s);
        if(action==='suggest'){
          const editor=s.root.querySelector('[data-skill-form="capture"]');
          if(!editor)return;
          const before=[editor.elements.skillName.value,editor.elements.description.value];
          const result=await call('suggest',{job:s.job});
          if(active(s)&&editor.isConnected&&editor.elements.skillName.value===before[0]&&editor.elements.description.value===before[1]){
            editor.elements.skillName.value=result.name;
            editor.elements.description.value=result.description;
            message(s,'Review and edit the suggested skill details before saving.');
          }
          return;
        }
        if(action==='share'){
          const row=s.selected,device=s.devices[Number(item)];
          if(!row||!device)return;
          const enabled=!s.shared.includes(device.id);
          if(enabled&&!window.confirm('Share this read-only skill with this paired browser?'))return;
          await call('share',{id:row.id,revision:row.current,device:device.id,enabled});
          return versions(s,row);
        }
        const row=s.skills[Number(item)];
        if(!row)return;
        if(action==='run')return runForm(s,row);
        if(action==='edit')return form(s,'edit',row,descriptions(row),'Save revision');
        if(action==='history')return versions(s,row);
        const base={id:row.id,revision:row.current};
        if(action==='validate'){
          const result=await call('validate',base);
          message(s,result.message);
        }else if(action==='enable'||action==='disable'){
          await call('state',{...base,enabled:action==='enable'});
          message(s,action==='enable'?'Skill enabled.':'Skill disabled.');
        }
        if(active(s))closeForm(s);
        await refresh(s);
      });
    });
    s.root.addEventListener('submit',event=>{
      const target=event.target;
      if(!target.matches('[data-skill-form]'))return;
      event.preventDefault();
      const payload=new FormData(target),kind=target.dataset.skillForm,row=s.selected;
      run(s,async()=>{
        const base=row?{id:row.id,revision:row.current}:{};
        if(kind==='run'){
          const inputs=row.recipe==='print'?{file:payload.get('file')}:
            row.recipe==='folder'?{folder:payload.get('folder')}:{};
          const key=JSON.stringify(inputs);
          if(s.request?.key!==key)s.request={key,id:Array.from(crypto.getRandomValues(new Uint8Array(16)),
            octet=>octet.toString(16).padStart(2,'0')).join('')};
          const received=await call('run',{...base,inputs,requestId:s.request.id});
          if(!active(s))return;
          if(received.desktop_prompt){
            await navigate('new');
            if($('prompt').value.trim())throw Error('Finish the current draft before opening Desktop review.');
            chooseMode('desktop');
            $('prompt').value=received.desktop_prompt;
            layout={ticket,scope:data?.draftScope,prompt:received.desktop_prompt,review:received.skillReview};
            return pickDesktop();
          }
          if(received.topic){closePop();return navigate('chat',received.topic);}
          return;
        }
        if(kind==='restore')await call('restore',{...base,previous:Number(payload.get('previous'))});
        else await call(kind==='capture'?'capture':'edit',
          {...(kind==='capture'?{job:s.job}:base),name:payload.get('skillName'),description:payload.get('description')});
        if(active(s)){
          closeForm(s);
          message(s,'Draft saved. Run a dry trial before enabling it.');
          return refresh(s);
        }
      });
    });
  }
  function desktopReview(prompt){
    return layout?.ticket===ticket&&layout.scope===data?.draftScope&&layout.prompt===prompt?layout.review:undefined;
  }
  return {open,desktopReview};
}
