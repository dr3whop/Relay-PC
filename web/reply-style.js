"use strict";

// The preview uses only these fixed examples. Only an acknowledged selection
// reaches app state, and only while the same PC Settings panel is open.
function setupReplyStyle({onChange}){
  const fields={
    profile:['Writing preset','replyProfile',{default:'General',work:'Work',maker:'Maker',study:'Study',home:'Home'}],
    length:['Answer length','replyLength',{auto:'Automatic',brief:'Brief',detailed:'Detailed'}],
    tone:['Tone','replyTone',{auto:'Automatic',direct:'Direct',friendly:'Friendly',formal:'Formal'}],
    style:['Answer format','replyFormat',{auto:'Automatic',steps:'Step by step',bullets:'Bullets',paragraphs:'Paragraphs'}]
  };
  const names=Object.keys(fields);
  const valid=values=>values&&names.every(key=>typeof values[key]==='string'&&Object.hasOwn(fields[key][2],values[key]));
  function snapshot(values){
    if(!valid(values)||!Number.isSafeInteger(values.version)||values.version<0||typeof values.canRestore!=='boolean')return null;
    return Object.fromEntries([...names,'version','canRestore'].map(key=>[key,values[key]]));
  }
  function example({profile,length,tone,style}){
    const [amount,calculation,check]={
      default:['30 items per box','Divide 90 items among 3 boxes.','Three boxes of 30 account for all 90 items.'],
      work:['30 minutes per review','Assign each review a 30-minute slot.','Three reviews fit in the available 90 minutes.'],
      maker:['30 g per part','Divide 90 g of material by 3 parts.','Three parts at 30 g use the full 90 g.'],
      study:['30 minutes per topic','Split a 90-minute session into 3 equal blocks.','Review one topic per block.'],
      home:['30 cm per strip','Divide a 90 cm ribbon into 3 equal lengths.','Mark the ribbon at 30 cm and 60 cm before cutting.']
    }[profile];
    const lead={auto:'That gives you ',direct:'Use ',friendly:'You can use ',formal:'Allocate '}[tone];
    const lines=[lead+amount+'.'];
    if(length!=='brief')lines.push(calculation);
    if(length==='detailed')lines.push(check);
    if(style==='steps')return lines.map((text,i)=>(i+1)+'. '+text).join('\n');
    if(style==='bullets')return lines.map(text=>'• '+text).join('\n');
    return lines.join(style==='paragraphs'?'\n\n':' ');
  }

  function mount(){
    const panel=$('replyPanel');
    if(!panel||!ticket||data?.pc!==true||liveDialog!=='settings')return;
    const owner=ticket,scope=data.draftScope;
    let saved=snapshot(data.replyStyle),pending=false;
    if(!saved){panel.textContent='Reply settings are unavailable. Reopen Settings to try again.';return}
    const inputs=Object.entries(fields).map(([name,[label,id,options]])=>
      '<label>'+label+'<select id="'+id+'" name="'+name+'">'+Object.entries(options).map(
        ([key,text])=>'<option value="'+key+'">'+text+'</option>').join('')+'</select></label>').join('');
    panel.innerHTML=`<details>
      <summary>Reply style</summary>
      <div class="stack">
        <p class="small">These defaults apply to new Chat and Agent replies on this PC. You can ask for a different style in any message.</p>
        <div class="appearance-grid">`+inputs+`</div>
        <div class="hint"><strong>Example reply</strong><p class="prose" id="replyExample"></p></div>
        <div class="row wrap">
          <button type="button" id="replySave" class="primary" disabled>Save style</button>
          <button type="button" id="replyReset" class="secondary">Reset style</button>
          <button type="button" id="replyRestore" class="secondary" disabled>Restore previous</button>
          <button type="button" id="replyReload" class="secondary" hidden>Reload settings</button>
        </div>
        <p class="small" id="replyStatus" role="status"></p>
      </div>
    </details>`;
    const select=Object.fromEntries(names.map(key=>[key,$(fields[key][1])]));
    const save=$('replySave'),reset=$('replyReset'),restore=$('replyRestore'),reload=$('replyReload');
    const message=$('replyStatus'),preview=$('replyExample');
    const current=()=>owner===ticket&&data?.pc===true&&data.draftScope===scope&&liveDialog==='settings'
      &&panel===$('replyPanel')&&save===$('replySave')&&save.isConnected;
    const values=()=>Object.fromEntries(names.map(key=>[key,select[key].value]));
    function render(){
      const draft=values();
      for(const input of Object.values(select))input.disabled=pending;
      preview.textContent=valid(draft)?example(draft):'Choose a supported reply style.';
      save.disabled=pending||!valid(draft)||names.every(key=>draft[key]===saved[key]);
      reset.disabled=reload.disabled=pending;
      restore.disabled=pending||!saved.canRestore;
    }
    function showSaved(){
      for(const key of names)select[key].value=saved[key];
      render();
    }
    async function apply(op){
      if(!current()||pending||op==='restore'&&restore.disabled||op==='save'&&save.disabled)return;
      const request=op==='get'?{op}:{op,version:saved.version};
      if(op==='save'){
        const draft=values();
        if(!valid(draft))return;
        Object.assign(request,draft);
      }
      pending=true;render();
      message.textContent=op==='get'?'Loading reply settings…':'Saving reply settings…';
      try{
        const result=await api('reply_style',request);
        if(!current())return;
        const next=snapshot(result);
        if(!next||next.version<saved.version||next.version<data.replyStyle?.version)
          throw Error('Reload settings to check the latest reply style.');
        saved=next;
        showSaved();
        onChange({...saved});
        reload.hidden=true;
        message.textContent={save:'Reply style saved.',restore:'Previous style restored.',
          reset:'Reply style reset.',get:'Latest settings loaded.'}[op];
      }catch(error){
        if(!current())return;
        message.textContent=error.message||'Could not update reply settings.';
        reload.hidden=false;
      }finally{
        pending=false;
        if(current())render();
      }
    }
    for(const input of Object.values(select))input.onchange=()=>{
      if(!current()||pending)return;
      render();
      message.textContent=save.disabled?'':'Preview only. Save style to use these choices.';
    };
    save.onclick=()=>apply('save');
    reset.onclick=()=>apply('reset');
    restore.onclick=()=>apply('restore');
    reload.onclick=()=>apply('get');
    showSaved();
  }
  return {mount};
}
