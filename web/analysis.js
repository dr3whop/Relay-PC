"use strict";

// Personal-only, explicit local table operations. No prompt or model is used.
function setupAnalysis({onCheck}={}){
  let mounted=null;
  const recent=new Map(),store='relay.analysis.requests.v1';
  const keys=['sheet','range','label','planned','used','totals'];
  const measures=['planned','used','difference'];
  const text=value=>'<bdi>'+esc(value)+'</bdi>';
  const h64=value=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);
  const decimal=value=>typeof value==='string'&&/^-?\d{1,12}(?:\.\d{1,3})?$/.test(value);
  const amount=value=>text(value);
  const hex=bytes=>Array.from(bytes,n=>n.toString(16).padStart(2,'0')).join('');
  const supported=()=>data.files.filter(f=>/\.(?:xlsx|csv|tsv)$/i.test(f.name));
  const stamp=f=>JSON.stringify(f&&[f.id,f.name,f.size,f.ts]);
  const eligible=()=>!!ticket&&view==='analysis'&&data?.pc===true&&data.workspace?.project==='owner';
  const active=s=>s===mounted&&eligible()&&s.session===ticket&&s.root===$('analysisPanel')
    &&s.scope===data.draftScope&&s.version===data.workspace.version;
  const action=(kind,label,cls='secondary',suffix='')=>'<button type="button" data-analysis="'+kind+
    '" class="'+cls+'"'+suffix+'>'+esc(label)+'</button>';
  const option=(value,label,selected)=>'<option value="'+esc(value)+'"'+(selected?' selected':'')+'>'+esc(label)+'</option>';
  const equal=(a,b)=>a===b||!!(a&&b&&typeof a==='object'&&typeof b==='object'&&
    Array.isArray(a)===Array.isArray(b)&&Object.keys(a).length===Object.keys(b).length&&
    Object.keys(a).every(key=>Object.hasOwn(b,key)&&equal(a[key],b[key])));

  // Store only an opaque operation fingerprint and its random request ID in
  // this tab. An uncertain response must not turn Retry into a second write.
  async function operationKey(s,body){
    const binding=JSON.stringify([s.scope,'owner',s.version,body]);
    if(s.scope&&crypto.subtle){
      try{return hex(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(binding))))}
      catch{/* Storage is optional. The open screen still retains its retry ID. */}
    }
    return null;
  }
  function previous(key){
    if(!key)return null;
    if(recent.has(key))return recent.get(key);
    try{
      const value=JSON.parse(sessionStorage.getItem(store)||'{}')[key];
      if(typeof value==='string'&&/^[a-f0-9]{32}$/.test(value))return value;
    }catch{}
    return null;
  }
  function remember(key,id){
    if(!key)return;
    recent.set(key,id);
    if(recent.size>12)recent.delete(recent.keys().next().value);
    try{
      const entries=Object.entries(JSON.parse(sessionStorage.getItem(store)||'{}'))
        .filter(([k,v])=>k!==key&&h64(k)&&typeof v==='string'&&/^[a-f0-9]{32}$/.test(v));
      sessionStorage.setItem(store,JSON.stringify(Object.fromEntries([...entries.slice(-11),[key,id]])));
    }catch{}
  }
  function status(message='',error=''){
    $('analysisStatus').textContent=message;
    $('analysisError').textContent=error;
    if(error)$('analysisError').scrollIntoView?.({block:'nearest'});
  }
  function cleanup(){
    if(!mounted)return;
    const s=mounted;
    mounted=null;
    s.pending?.abort();
    s.root.replaceChildren();
  }
  function clearProof(s){
    s.report=s.body=s.saved=s.requestId=s.key=null;
    s.outputStamp=undefined;
    s.verified=false;
    $('analysisResult').replaceChildren();
    status();
  }
  function checked(){
    const s=mounted;
    if(!s||!active(s)||s.pending||!s.report||!s.verified)return null;
    const differences=s.report.rows.map(row=>Number(row.difference));
    if(!differences.every(n=>Number.isSafeInteger(n)&&Math.abs(n)<=1_000_000_000))return null;
    return {name:s.body.name,sha256:s.body.sha256,unit:s.report.unit,
      selections:s.body.selections.map(row=>({...row})),differences,exportId:s.saved?.id||null};
  }
  function columns(range){
    const start=/^([A-Z]{1,3})\d+:/.exec(range)?.[1];
    if(!start)return ['','',''];
    const base=Array.from(start).reduce((n,c)=>26*n+c.charCodeAt(0)-64,0);
    return [base,base+1,base+2].map(n=>{
      let col='';
      if(n>16384)return col;
      while(n){n--;col=String.fromCharCode(65+n%26)+col;n=Math.floor(n/26)}
      return col;
    });
  }
  function defaultRange(sheet){
    const [label,planned,used]=columns(sheet.range);
    return {sheet:sheet.name,range:sheet.range||'',label,planned,used,totals:false};
  }
  function renderRanges(s){
    const sheets=s.catalog.sheets;
    $('analysisRanges').innerHTML=s.rows.map((row,i)=>{
      const sheet=sheets.find(item=>item.name===row.sheet);
      const id=key=>'analysis'+key+i;
      const col=(key,title)=>'<label>'+title+'<input id="'+id(key)+'" value="'+esc(row[key])+
        '" maxlength="3" required autocomplete="off" spellcheck="false" pattern="[A-Za-z]{1,3}"></label>';
      return '<fieldset class="analysis-range"><legend>Range '+(i+1)+'</legend>'+
        '<div class="analysis-fields"><label>Sheet<select id="'+id('sheet')+'">'+
        sheets.filter(item=>item.range).map(item=>option(item.name,item.name,item===sheet)).join('')+'</select></label>'+
        '<label>Cells including headers<input id="'+id('range')+'" value="'+esc(row.range)+
        '" maxlength="21" required placeholder="A1:C4" autocomplete="off" spellcheck="false"></label>'+
        col('label','Item column')+col('planned','Planned')+col('used','Used')+'</div>'+
        '<p class="small">Stored range '+text(sheet.range)+' · '+esc(sheet.formulas)+' formulas · '+
        esc(sheet.uncached)+' without cached values</p><div class="analysis-actions">'+
        '<label class="analysis-total"><input type="checkbox" id="'+id('totals')+'"'+(row.totals?' checked':'')+
        ' aria-describedby="analysisFormulaHelp">Check a final Total row</label>'+
        (s.rows.length>1?action('remove','Remove','secondary mini',' data-index="'+i+'" aria-label="Remove range '+(i+1)+'"'):'')+
        '</div></fieldset>';
    }).join('');
    $('analysisMore').disabled=s.rows.length>=s.catalog.limits.ranges;
    s.rows.forEach((row,i)=>{
      const el=k=>$('analysis'+k+i);
      el('sheet').onchange=()=>{
        if(!active(s)||s.pending)return;
        const sheet=sheets.find(item=>item.name===el('sheet').value&&item.range);
        if(!sheet)return;
        s.rows[i]=defaultRange(sheet);
        clearProof(s);renderRanges(s);el('sheet').focus();
      };
      for(const key of ['range','label','planned','used']){
        el(key).oninput=()=>{
          if(!active(s)||s.pending)return;
          const prior=columns(row.range),auto=['label','planned','used'].every((k,n)=>row[k]===prior[n]);
          row[key]=el(key).value.trim().toUpperCase();
          if(key==='range'&&auto){
            const next=columns(row.range);
            ['label','planned','used'].forEach((k,n)=>{el(k).value=row[k]=next[n]});
          }
          clearProof(s);
        };
      }
      el('totals').onchange=()=>{
        if(active(s)&&!s.pending){row.totals=el('totals').checked;clearProof(s)}
      };
    });
  }
  function setCatalog(s,catalog){
    if(catalog.name!==s.name||!h64(catalog.sha256)||!Array.isArray(catalog.sheets)
        ||!catalog.sheets.some(row=>row.range))throw Error('No populated visible sheet was found.');
    s.catalog=catalog;
    s.rows=[defaultRange(catalog.sheets.find(row=>row.range))];
    $('analysisUnit').innerHTML=option('','Use header units',true)+catalog.units.map(u=>option(u,u)).join('');
    $('analysisSetup').hidden=false;
    $('analysisBounds').textContent='Use up to '+catalog.limits.ranges+' ranges and '+
      catalog.limits.rows.toLocaleString()+' data rows. Include a header and choose the three column letters in each range.';
    renderRanges(s);
  }
  function selection(s){
    const selections=s.rows.map(row=>Object.fromEntries(keys.map(k=>[k,row[k]])));
    return {name:s.name,sha256:s.catalog.sha256,selections,unit:$('analysisUnit').value||null};
  }
  function validReport(body,result){
    return result?.name===body.name&&result.sha256===body.sha256&&[1,2].includes(result.version)&&
      equal(result.selections,body.selections)&&typeof result.unit==='string'&&(!body.unit||body.unit===result.unit)&&
      Array.isArray(result.rows)&&result.rows.length>0&&result.rows.length<=2000&&
      Array.isArray(result.ranges)&&result.ranges.length===body.selections.length&&
      ['ranges','rows'].includes(result.chart?.scope)&&result.chart.points===result[result.chart.scope].length&&
      result.chart.points<=24&&[...result.rows,...result.ranges.map(r=>r.totals),result.totals]
        .every(row=>measures.every(k=>decimal(row?.[k])));
  }
  function validReceipt(s,r){
    const proof=r?.receipt;
    const report=r?.report;
    // An existing request ID can still point to a workbook saved before insights.
    const checked=s.report.version===2&&report?.version===1
      ?{...s.report,version:1,ranges:s.report.ranges.map(({insights,...range})=>range)}
      :s.report;
    return r?.state==='saved'&&r.verified===true&&/^[0-9a-f]{24}$/.test(r.id)&&
      r.output==='Relay analysis '+r.id+'.xlsx'&&equal(checked,report)&&
      proof?.name===s.name&&proof.sourceSha256===s.body.sha256&&h64(proof.outputSha256)&&h64(proof.reportSha256)&&
      proof.version===report.version&&proof.rowCount===report.rows.length&&proof.unit===report.unit&&
      ['selections','ranges','totals','chart'].every(k=>equal(proof[k],report[k]))&&
      (!s.saved||s.saved.id===r.id&&equal(s.saved.receipt,proof));
  }
  function graph(report){
    const byRow=report.chart.scope==='rows';
    const bars=report[report.chart.scope].map(row=>({
      name:byRow?row.label+' · '+row.sheet+'!'+row.labelCell:row.sheet+'!'+row.range,
      value:byRow?row.difference:row.totals.difference
    }));
    const max=Math.max(...bars.map(item=>Math.abs(Number(item.value))))||1;
    return '<figure class="card analysis-graph"><figcaption>Difference by '+(byRow?'item':'selected range')+
      '</figcaption><p class="small">Used minus planned. Negative values are below plan.'+
      (byRow?'':' Each bar includes every selected row in that range.')+'</p><ul>'+bars.map(item=>{
        const v=Number(item.value),width=Math.abs(v)*99/max;
        return '<li>'+text(item.name)+'<svg viewBox="0 0 200 14" preserveAspectRatio="none" aria-hidden="true">'+
          '<line x1="100" x2="100" y1="0" y2="14"></line><rect x="'+(v<0?100-width:100)+'" y="2" height="10" rx="2" width="'+
          width+'" class="'+(v<0?'below':'above')+'"></rect></svg><strong>'+amount(item.value)+' '+text(report.unit)+'</strong></li>';
      }).join('')+'</ul></figure>';
  }
  function table(report){
    const numbers=(row,tag)=>measures.map(k=>'<'+tag+'>'+amount(row[k])+
      (row[k+'Cell']?'<small>'+text(row[k+'Cell'])+'</small>':'')+'</'+tag+'>').join('');
    return '<div class="analysis-scroll" tabindex="0" role="region" aria-label="Source rows and checked totals">'+
      '<table><caption>'+report.rows.length+' rows · '+text(report.unit)+'</caption>'+
      '<thead><tr><th scope="col">Item</th><th scope="col">Source</th><th scope="col">Planned</th>'+
      '<th scope="col">Used</th><th scope="col">Difference</th></tr></thead><tbody>'+
      report.rows.map(row=>'<tr><th scope="row">'+text(row.label)+'</th><td>'+text(row.sheet)+'<small>'+
        text(row.labelCell)+'</small></td>'+numbers(row,'td')+'</tr>').join('')+
      '</tbody><tfoot><tr><th scope="row" colspan="2">Total</th>'+numbers(report.totals,'td')+'</tr></tfoot></table></div>';
  }
  function proof(report){
    return '<div class="card analysis-proof"><h3>Source checks</h3>'+report.ranges.map(row=>{
      const checks=['planned','used'].map(k=>row.checks?.[k]).filter(Boolean).map(c=>
        text(c.cell)+' · '+(c.method==='SUM'?'SUM recomputed, '+(c.cache==='missing'?'cache missing':'cache matched'):'literal total matched'));
      return '<div><strong>'+text(row.sheet+'!'+row.range)+'</strong> · '+esc(row.rowCount)+' rows · '+
        amount(row.totals.difference)+' '+text(report.unit)+' difference<p class="small">'+
        (checks.length?checks.join(' · '):'Totals calculated from the selected inputs. No final total row selected.')+'</p></div>';
    }).join('')+'<details><summary>Source fingerprint</summary><code>'+esc(report.sha256)+'</code></details></div>';
  }
  function buttons(s){
    const box=$('analysisButtons');
    if(!box)return;
    let content='';
    if(s.saved){
      const r=s.saved;
      content='<div class="card analysis-proof"><h3>'+(s.verified?'Verified copy':'Copy needs rechecking')+'</h3><p>'+
        text(r.output)+'</p><div class="analysis-actions">'+action('recheck','Recheck saved copy')+
        (s.verified?btn('download','Download','Download','primary',r.output):'')+'</div>'+
        '<details><summary>Export receipt</summary><p>Export ID</p><code>'+esc(r.id)+
        '</code><p>Workbook SHA-256</p><code>'+esc(r.receipt.outputSha256)+
        '</code><p>Report SHA-256</p><code>'+esc(r.receipt.reportSha256)+'</code></details></div>';
    }else if(data.workbookCopies===true){
      content='<div class="analysis-actions">'+action('export',s.requestId?'Retry same export':'Save verified copy','primary')+
        '<span class="small">Creates a separate editable XLSX in Files. Your source stays unchanged.</span></div>';
    }else{
      content='<p class="hint">Workbook copies are off. Enable them in Settings to save an XLSX. '+
        btn('settings','Settings','Settings','secondary mini')+'</p>';
    }
    if(s.requestId&&!s.verified&&!s.pending&&data.workbookCopies===true)
      content+='<div class="analysis-actions">'+action('fresh','Start a separate request','secondary mini')+
        '<span class="small">Check Files first. A separate request can create another copy.</span></div>';
    if(typeof onCheck==='function'&&s.verified)
      content+=checked()?action('check','Check differences with code','secondary'):
        '<p class="small">Code checks require whole-number differences.</p>';
    box.innerHTML=content;
  }
  function renderResult(s){
    const report=s.report;
    $('analysisResult').innerHTML='<div class="analysis-summary"><h2 id="analysisHeading" tabindex="-1">Results for '+
      text(report.name)+'</h2><p>Total difference <strong>'+amount(report.totals.difference)+' '+text(report.unit)+
      '</strong></p></div><div id="analysisButtons" class="stack"></div>'+graph(report)+table(report)+proof(report);
    buttons(s);
  }
  function stop(s){
    if(!s.pending)return;
    const pending=s.pending;
    s.pending=null;
    pending.abort();
    busy(false);
    if(s.report)buttons(s);
    status(s.operation==='export'?'Stopped waiting. A copy may already be in Files. Retry uses the same request.':'Stopped.');
  }
  function busy(on){
    $('analysisControls').disabled=on;
    $('analysisControls').setAttribute('aria-busy',String(on));
    $('analysisStop').hidden=!on;
  }
  async function request(s,body){
    if(!active(s)||s.pending)return;
    const controller=s.pending=new AbortController();
    const current=()=>active(s)&&s.pending===controller;
    s.operation=body.op;
    busy(true);
    status({catalog:'Reading sheet names…',analyze:'Checking cells and reconciling totals…',
      export:'Saving and reopening a separate workbook…',recheck:'Rechecking the source, copy and chart…'}[body.op]);
    if(body.op==='recheck'){s.verified=false;buttons(s)}
    try{
      const result=await api('analysis',body,null,controller.signal);
      if(!current())return;
      if(body.op==='catalog'){
        setCatalog(s,result);
        status('Choose the ranges to analyze.');
      }else if(body.op==='analyze'){
        const {op,...payload}=body;
        if(!validReport(payload,result))throw Error('The source or selected ranges changed. Analyze again.');
        const key=await operationKey(s,payload);
        if(!current())return;
        s.body=payload;s.report=result;s.verified=true;
        s.key=key;s.requestId=previous(key);
        status('Checked '+result.rows.length+' rows against the selected source.');
      }else{
        if(!validReceipt(s,result))throw Error('This receipt does not match the checked source and report.');
        s.saved=result;s.report=result.report;s.verified=true;
        s.outputStamp=stamp(data.files.find(f=>f.name===s.saved.output));
        status(body.op==='export'?'The separate workbook was saved and reopened.':'The saved workbook and source still match.');
      }
      s.pending=null;
      busy(false);
      if(body.op==='catalog')$('analysissheet0').focus();
      else{renderResult(s);$('analysisHeading').focus()}
    }catch(error){
      if(!current())return;
      s.pending=null;busy(false);
      if(s.report){s.verified=false;buttons(s)}
      status('',error.message||'Could not complete this table operation.');
    }
  }
  function filesChanged(s){
    const list=supported();
    const oldName=$('analysisChoice').value;
    const selected=list.find(file=>file.name===oldName);
    if(s.name&&s.stamp!==stamp(list.find(file=>file.name===s.name))){
      stop(s);clearProof(s);
      s.name='';s.catalog=null;
      $('analysisSetup').hidden=true;
      status('','The selected file changed or disappeared. Read the current file again.');
    }
    const labels=list.map(f=>f.name);
    if(!equal(labels,s.names)){
      s.names=labels;
      $('analysisChoice').innerHTML=option('',list.length?'Select a file':'No compatible files',!selected)+
        labels.map(name=>option(name,name,name===oldName)).join('');
      $('analysisChoice').value=selected?.name||'';
      $('analysisChoice').disabled=!list.length;
      $('analysisLoadButton').disabled=!selected;
      $('analysisEmpty').hidden=!!list.length;
    }
    if(s.saved){
      const current=stamp(list.find(file=>file.name===s.saved.output));
      if(s.outputStamp&&s.outputStamp!==current){
        s.verified=false;
        status('','The saved copy changed or disappeared. Recheck it before relying on the receipt.');
        buttons(s);
      }
      s.outputStamp=current;
    }
  }
  function sync(){
    if(!eligible())return cleanup();
    const s=mounted;
    if(!s||!active(s))return mount();
    filesChanged(s);
    if(s.copies!==data.workbookCopies){
      s.copies=data.workbookCopies;
      if(!s.copies&&s.operation==='export')stop(s);
      if(s.report)buttons(s);
    }
  }
  function mount(){
    cleanup();
    if(!eligible())return;
    screen('Analyze tables','Compare planned and used quantities across sheets in one file.',
      btn('files','Go to Files','FolderClosed'),
      '<div id="analysisPanel" class="stack">'+
      '<div class="analysis-actions analysis-progress"><p id="analysisStatus" role="status" aria-live="polite"></p>'+
      '<button type="button" id="analysisStop" class="secondary danger" hidden>Stop</button></div>'+
      '<p class="err" id="analysisError" role="alert"></p>'+
      '<fieldset id="analysisControls" class="stack" aria-label="Analyze tables">'+
      '<form id="analysisLoad" class="analysis-bar"><label>Relay file<select id="analysisChoice" required></select></label>'+
      '<button id="analysisLoadButton" class="secondary" type="submit" disabled>Read file</button></form>'+
      '<p id="analysisEmpty" class="hint" hidden>Upload an XLSX, CSV or TSV in Files to get started.</p>'+
      '<form id="analysisSetup" class="card stack" hidden><h2>Selected ranges</h2>'+
      '<p id="analysisBounds" class="small"></p><div id="analysisRanges" class="stack"></div>'+
      '<div class="analysis-actions"><button type="button" id="analysisMore" class="secondary mini">Add range</button>'+
      '<label class="analysis-unit">Unit<select id="analysisUnit"></select></label></div>'+
      '<p class="small">Use headers such as Planned_g and Used_g or Target and Actual. Choose one unit if both headers omit it. Units are never converted.</p>'+
      '<p class="hint" id="analysisFormulaHelp">Use literal quantities. A final Total row may contain numbers or SUM over exactly the selected rows in its column. Relay recomputes totals and flags conflicting cached values. Other formulas are unsupported.</p>'+
      '<div class="analysis-actions"><button class="primary" type="submit">Analyze</button></div></form>'+
      '<section id="analysisResult" class="stack" aria-label="Analysis results"></section></fieldset></div>');
    const s=mounted={root:$('analysisPanel'),version:data.workspace.version,scope:data.draftScope,
      session:ticket,copies:data.workbookCopies,name:'',pending:null};
    filesChanged(s);
    const choice=$('analysisChoice');
    $('analysisStop').onclick=()=>{if(active(s))stop(s)};
    choice.onchange=()=>{
      if(!active(s)||s.pending)return;
      s.name='';s.catalog=null;clearProof(s);
      $('analysisLoadButton').disabled=!s.names.includes(choice.value);
      $('analysisSetup').hidden=true;
    };
    $('analysisLoad').onsubmit=event=>{
      event.preventDefault();
      if(!active(s)||s.pending||!s.names.includes(choice.value))return;
      const source=supported().find(f=>f.name===choice.value);
      if(!source)return;
      clearProof(s);s.catalog=null;s.name=source.name;s.stamp=stamp(source);
      $('analysisSetup').hidden=true;
      return request(s,{op:'catalog',name:s.name});
    };
    $('analysisMore').onclick=()=>{
      if(!active(s)||s.pending||!s.catalog||s.rows.length>=s.catalog.limits.ranges)return;
      const available=s.catalog.sheets.filter(sheet=>sheet.range);
      const sheet=available.find(item=>!s.rows.some(row=>row.sheet===item.name));
      const next=defaultRange(sheet||available[0]);
      if(!sheet)next.range='';
      s.rows.push(next);clearProof(s);renderRanges(s);
      $('analysisrange'+(s.rows.length-1)).focus();
    };
    $('analysisUnit').onchange=()=>{if(active(s)&&!s.pending)clearProof(s)};
    $('analysisSetup').onsubmit=event=>{
      event.preventDefault();
      if(!active(s)||s.pending||!s.catalog)return;
      const body=selection(s);
      for(const row of body.selections){
        if(!/^[A-Z]{1,3}[1-9]\d{0,6}:[A-Z]{1,3}[1-9]\d{0,6}$/.test(row.range)||
            new Set([row.label,row.planned,row.used]).size!==3){
          status('','Use an A1 range and three different column letters.');return;
        }
      }
      clearProof(s);
      return request(s,{op:'analyze',...body});
    };
    s.root.onclick=event=>{
      const button=event.target.closest('button[data-analysis]');
      if(!button||!active(s)||s.pending||!s.catalog)return;
      const kind=button.dataset.analysis;
      if(kind==='remove'){
        const i=Number(button.dataset.index);
        if(s.rows.length<2||!Number.isSafeInteger(i)||!s.rows[i])return;
        s.rows.splice(i,1);clearProof(s);renderRanges(s);$('analysisMore').focus();return;
      }
      if(!s.report||!equal(selection(s),s.body))return;
      if(kind==='fresh'&&s.requestId&&!s.verified&&data.workbookCopies===true){
        // Keep the previous ID in tab storage until a new Save is explicit.
        s.saved=s.requestId=null;s.outputStamp=undefined;
        buttons(s);
        status('Ready for a separate copy. Nothing has been saved by this new request.');
        return;
      }
      if(kind==='export'&&!s.saved&&data.workbookCopies===true){
        if(!s.requestId){
          s.requestId=hex(crypto.getRandomValues(new Uint8Array(16)));
          remember(s.key,s.requestId);
        }
        return request(s,{op:'export',...s.body,requestId:s.requestId});
      }
      if(kind==='recheck'&&s.saved)return request(s,{op:'recheck',id:s.saved.id});
      if(kind==='check'&&typeof onCheck==='function'){
        const input=checked();
        if(input)return onCheck(input);
      }
    };
  }
  return {mount,cleanup,sync,checked};
}
