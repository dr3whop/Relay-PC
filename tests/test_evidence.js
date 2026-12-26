// Simulate the two read-only print-log responses. No profile, network or DOM.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=['verified-chart.js','evidence.js'].map(f=>readFileSync(join(__dirname, '..', 'web',f),'utf8')).join('\n');

function amount(row,part,planned,used,difference,last=4){
  return {row,part,planned_cells:row?'B'+row:'B2:B'+last,used_cells:row?'C'+row:'C2:C'+last,
    planned:String(planned),used:String(used),difference:String(difference),unit:'g'};
}
function ratio(base,numerator,denominator,value){
  return {base,numerator_g:String(numerator),denominator_g:String(denominator),value,unit:'%'};
}
function fixture(){
  const rows=[amount(2,'Spool adapter',160,172,12),amount(3,'Parts tray',240,306,66),
    amount(4,'Cable guides',200,212,12)];
  const facts={source:{name:'sample.xlsx',sheet:'Report',last_row:4,sha256:'a'.repeat(64)},
    request:{metric:'share',part:'parts tray',compare:true},rows,selected:{...rows[1]},
    totals:amount(null,null,600,690,90),
    percentages:[ratio('total excess',66,90,'73.3'),ratio('part plan',66,240,'27.5')]};
  const job={id:'abc123',topic:'one',files:['sample.xlsx'],mode:'chat',state:'done',answer:'The tray',
    evidence:{status:'checked',rechecks:0,current:true,evidence:facts,answer:'The tray'}};
  const calls=[],nodes={dialog:{open:false},'ev-abc123':{outerHTML:''}};
  const reply=row=>({current:true,source:{...facts.source},truncated:!row&&facts.source.last_row>13,
    cells:facts.rows.filter(a=>!row||a.row===row).flatMap(a=>[
      {cell:a.planned_cells,value:a.planned},{cell:a.used_cells,value:a.used}])});
  const live={view:'chat',current:'one',topicData:[job],ticket:'signed-in',data:{draftScope:'local'},
    $:id=>nodes[id],esc:s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
      .replaceAll('"','&quot;').replaceAll("'",'&#39;'),liveDialog:'',
    popup(title,body,dialog){
      assert.equal(title,'Source cells');assert.match(body,/Checking the attachment/);
      nodes.evDetail={innerHTML:'',textContent:''};nodes.dialog.open=true;live.liveDialog=dialog;
    },
    async api(route,body){
      calls.push([route,structuredClone(body)]);
      return live.respond(body.row);
    },respond:reply};
  const {renderEvidence:render,openEvidence:open}=vm.runInNewContext(source+'\n({renderEvidence,openEvidence})',live);
  return {render,open,job,facts,live,nodes,reply,calls};
}

test('verified extra grams and own-plan percentages use their own denominators and exact source rows',async()=>{
  const {render,open,job,calls,nodes}=fixture(),html=render(job);
  assert.match(html,/>Checked</);
  assert.ok(html.includes('306 g − 240 g = 66 g'));
  assert.ok(html.includes('690 g − 600 g = 90 g'));
  assert.ok(html.includes('Share of all extra grams</strong><br>66 g ÷ 90 g × 100 = 73.3%'));
  assert.ok(html.includes('Change from this part’s own plan</strong><br>66 g ÷ 240 g × 100 = 27.5%'));
  assert.match(html,/B2:B4 · C2:C4/);
  assert.match(html,/class="ev-row ev-selected" data-do="evidenceCells" data-id="abc123.3"/);
  assert.match(html,/<th scope="col">Used<\/th>/);
  assert.match(html,/<td>306<small>C3<\/small><\/td>/);
  const widths=[...html.matchAll(/<rect [^>]+width="([^"]+)"/g)].map(m=>Number(m[1]));
  assert.equal(widths.length,6);
  assert.equal(widths[2],100*240/306);assert.equal(widths[3],100);
  await open('abc123.3');
  assert.deepEqual(calls,[['evidence_cells',{id:'abc123',row:3}]]);
  assert.ok(nodes.evDetail.innerHTML.includes('B3</strong><br>240 g'));
  assert.ok(nodes.evDetail.innerHTML.includes('C3</strong><br>306 g'));
  assert.doesNotMatch(nodes.evDetail.innerHTML,/C2|C4/);
  await open('abc123.0');
  assert.deepEqual(calls[1],['evidence_cells',{id:'abc123',row:0}]);
  assert.match(nodes.evDetail.innerHTML,/B2:B4 · C2:C4/);
  assert.match(nodes.evDetail.innerHTML,/C4<\/strong><br>212 g/);
});

test('CSV totals, corrected results, signed decimals and undefined percentages remain distinct',()=>{
  const {job,facts,render}=fixture();
  job.mode='agent';job.files[0]=facts.source.name='Print & use.CSV';facts.source.sheet='CSV';
  job.evidence.status='corrected';job.evidence.rechecks=1;
  facts.request={metric:'overall',part:null,compare:false};
  facts.selected=null;facts.percentages=[ratio('total plan',90,600,'15.0')];
  const html=render(job);
  assert.match(html,/Corrected after recheck/);
  assert.match(html,/Print &amp; use.CSV/);
  assert.match(html,/90 g ÷ 600 g × 100 = 15.0%/);
  for(const [p,u,d,v] of [['0','0','0',null],['2.000','1.999','-0.001','-0.1'],
      ['2.000','2.001','0.001','0.1']]){
    facts.rows=[amount(2,'Sample',p,u,d)];facts.source.last_row=2;
    facts.totals=amount(null,null,p,u,d,2);
    facts.percentages=[ratio('total plan',d,p,v)];
    const output=render(job);
    assert.ok(output.includes(v===null?'Undefined because the planned amount is zero.':v+'%'));
    assert.doesNotMatch(output,/NaN|Infinity/);
  }
});

test('unverified answers and malformed, mismatched or forged facts cannot create a verified card',()=>{
  const {render}=fixture();
  assert.equal(render({state:'done',answer:'{"status":"checked","evidence":{"source":{}}}'}),'');
  for(const mutate of [
    (f,j)=>j.files=['other.xlsx'],(f,j)=>j.answer='Different message',(f,j)=>j.id='id" data-do="approve',
    (f,j)=>j.evidence.status='clarify',(f,j)=>j.evidence.status='conflict',(f,j)=>j.evidence.status='unavailable',
    (f,j)=>j.evidence.current=false,(f,j)=>j.evidence.rechecks=1,
    f=>f.source.sheet='CSV',f=>f.source.sha256='unknown',f=>f.source.last_row=10002,
    f=>f.rows[0].unit='kg',f=>f.rows[0].used='172e0',f=>f.rows[0].used=true,
    f=>f.rows[1].planned_cells='B2',f=>f.selected.row=4,f=>f.selected.part='Something else',
    f=>f.rows.push(f.rows[1]),f=>f.totals.difference='89',f=>f.totals.used_cells='C2:C3',
    f=>f.percentages[0].value='73.4',f=>f.percentages[0].base='part plan',
    f=>f.percentages[1].denominator_g='90',f=>f.percentages[0].value=null,f=>f.percentages[0].unit='g'
  ]){
    const {job,facts}=fixture();mutate(facts,job);
    assert.doesNotMatch(render(job),/<button|<svg|<table|>Checked</,String(mutate));
  }
});

test('file values remain text and no action takes a path, generated argument or unsampled row',async()=>{
  const {job,facts,render,open,nodes,calls}=fixture();
  const name='</bdi><button data-do="approve"><img src=bad>';
  facts.selected.part=facts.rows[1].part=name;
  const html=render(job);
  assert.match(html,/&lt;button data-do=&quot;approve&quot;&gt;/);
  assert.doesNotMatch(html,/<img|data-do="approve"/);
  for(const id of ['abc123.8','abc123.B3','abc123.-1','abc123.03','other.3','abc123.3 + 1','abc123.3/../']){
    await open(id);
  }
  assert.equal(calls.length,0);
  await open('abc123.3');
  assert.doesNotMatch(nodes.evDetail.innerHTML,/<img|<button/);
  assert.deepEqual(calls[0],['evidence_cells',{id:'abc123',row:3}]);
});

test('a changed source, bad hash, reordered cell or different amount withdraws checked controls',async()=>{
  for(const change of [r=>r.current=false,r=>r.source.sha256='b'.repeat(64),r=>r.source.name='other.xlsx',
      r=>r.cells.reverse(),r=>r.cells[0].value='241',r=>r.cells.pop(),r=>r.truncated=true]){
    const {job,render,open,nodes,calls,reply,live}=fixture();
    live.respond=row=>{const r=reply(row);change(r);return r};
    await open('abc123.3');
    assert.match(nodes.evDetail.textContent,/source changed or is unavailable/);
    assert.doesNotMatch(nodes.evDetail.innerHTML,/240|306/);
    assert.match(nodes['ev-abc123'].outerHTML,/source changed or is unavailable/);
    assert.doesNotMatch(render(job),/<button|>Checked</);
    await open('abc123.3');assert.equal(calls.length,1);
  }
});

test('partial logs disclose the sample and keep the selected distant source row',async()=>{
  const {job,facts,render,open,nodes}=fixture();
  facts.source.last_row=101;
  facts.rows=Array.from({length:11},(_,i)=>amount(i+2,'Part '+i,1,1,0));
  facts.selected=amount(99,'Parts tray',2,3,1);facts.rows.push(facts.selected);
  facts.totals=amount(null,null,101,102,1,101);
  facts.percentages=[ratio('total excess',1,1,'100.0'),ratio('part plan',1,2,'50.0')];
  const html=render(job);
  assert.match(html,/Showing 12 of 100 parts/);assert.match(html,/B99 · C99/);
  await open('abc123.0');
  assert.match(nodes.evDetail.innerHTML,/Showing 12 of 100 parts/);
  assert.match(nodes.evDetail.innerHTML,/C99<\/strong><br>3 g/);
  assert.doesNotMatch(nodes.evDetail.innerHTML,/C13/);
});

test('late or failed cell responses cannot reveal another session, topic or dialog',async()=>{
  for(const change of [s=>s.ticket='other',s=>s.current='other',s=>s.view='new',
      s=>s.data.draftScope='other',s=>s.liveDialog='settings',s=>s.topicData=[]]){
    const {open,live,reply,nodes}=fixture();
    let resolve;
    live.respond=()=>new Promise(done=>{resolve=done});
    const pending=open('abc123.3');
    change(live);resolve(reply(3));await pending;
    assert.doesNotMatch(nodes.evDetail.innerHTML,/306|240|Report/);
  }
  const {open,live,nodes}=fixture();
  live.respond=()=>{throw Error('Private error text')};
  await open('abc123.3');
  assert.match(nodes.evDetail.textContent,/try again/);
  assert.doesNotMatch(nodes.evDetail.textContent,/Private/);
});

test('filament costs require the verified milligrams and signed-in question rate, rounded once',()=>{
  const {render,job,facts}=fixture();
  facts.request={metric:'cost',dollars_per_kg:'20',part:null,compare:false};
  facts.cost={extra_kg:'0.09',dollars:'1.80'};
  facts.percentages=[];facts.selected=null;
  assert.ok(render(job).includes('0.09 kg × $20 per kg = $1.80'));
  for(const change of [()=>facts.cost.dollars='1.79',()=>facts.cost.extra_kg='0.90',()=>facts.request.dollars_per_kg='200']){
    const saved=structuredClone(facts);
    change();
    assert.ok(!render(job).includes('>Checked<'));
    Object.assign(facts,saved);
  }
  facts.request.dollars_per_kg='0.50';facts.cost.dollars='0.05';
  assert.ok(render(job).includes('$0.05'));
});
