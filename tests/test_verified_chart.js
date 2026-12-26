// Serialized print-log evidence and local SVG only. No app or browser.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const code=readFileSync(join(__dirname, '..', 'web','verified-chart.js'),'utf8');
const chart=vm.runInNewContext(code+'\nrenderVerifiedChart');

function amount(row,part,planned,used,difference){
  return {row,part,unit:'g',planned_cells:'B'+row,used_cells:'C'+row,
    planned:String(planned),used:String(used),difference:String(difference)};
}
function sample(){
  const rows=[amount(2,'Spool adapter',160,172,12),amount(3,'Parts tray',240,306,66),
    amount(4,'Cable guides',200,212,12)];
  return {source:{name:'sample.xlsx',sheet:'Report',sha256:'a'.repeat(64),last_row:4},
    selected:{...rows[1]},rows};
}
function widths(html){
  return Array.from(html.matchAll(/<rect [^>]*width="([^"]+)"/g),m=>Number(m[1]));
}

test('all parts use the same scale and the selected pair opens the exact evidence row',()=>{
  const data=sample(),original=structuredClone(data);
  const html=chart('job1',data);
  assert.deepEqual(widths(html),[160,172,240,306,200,212].map(n=>100*n/306));
  assert.ok(html.includes('same scale from 0 to 306 g'));
  assert.ok(html.includes('class="ev-row ev-selected" data-do="evidenceCells" data-id="job1.3"'));
  assert.ok(html.includes('B3 · C3 · Selected'));
  assert.match(html,/aria-label="Parts tray\. Selected part\. Planned 240 g, used 306 g\. 66 g over plan\. View Report cells B3 and C3\."/);
  assert.match(html,/<strong>\+66 g<\/strong>/);
  assert.equal((html.match(/aria-hidden="true"/g)||[]).length,3);
  assert.equal((html.match(/<button type="button"/g)||[]).length,3);
  assert.doesNotMatch(html,/style=|href=|src=|<script|<foreignObject|<image/i);
  assert.deepEqual(data,original);
});

test('negative and zero differences stay textual with milligram precision',()=>{
  const data=sample();data.selected=null;data.source.sheet='CSV';data.source.name='test.csv';
  data.rows=[amount(2,'Less','1.000','0.999','-0.001'),amount(3,'Same','0.250','0.250','0.000'),
    amount(4,'More','0','0.001','0.001')];
  const html=chart('x',data);
  assert.deepEqual(widths(html),[100,99.9,25,25,0,0.1]);
  assert.ok(html.includes('−0.001 g</strong><small>under plan'));
  assert.ok(html.includes('0 g</strong><small>on plan'));
  assert.ok(html.includes('+0.001 g</strong><small>over plan'));
  assert.ok(html.includes('View CSV cells B4 and C4.'));
  assert.doesNotMatch(html,/ev-selected/);
});

test('zero weights do not invent a minimum bar or divide by zero',()=>{
  const data=sample();data.selected=null;
  data.rows=data.rows.map(r=>amount(r.row,r.part,0,0,0));
  const html=chart('x',data);
  assert.deepEqual(widths(html),[0,0,0,0,0,0]);
  assert.match(html,/All displayed amounts are zero/);
  assert.doesNotMatch(html,/NaN|Infinity/);
});

test('a bounded preview discloses its limits and keeps a distant selected row',()=>{
  const data=sample();data.source.last_row=10001;
  data.rows=Array.from({length:11},(_,i)=>amount(i+2,'Part '+i,10,10,0));
  data.selected=amount(9876,'Distant part',2,1,-1);data.rows.push({...data.selected});
  const html=chart('abc',data);
  assert.ok(html.includes('Showing 12 of 10000 parts. Totals use the full log.'));
  assert.ok(html.includes('data-id="abc.9876"'));
  assert.ok(html.includes('B9876 · C9876 · Selected'));
  assert.doesNotMatch(html,/data-id="abc\.13"/);
  assert.equal(widths(html).length,24);
});

test('part labels stay escaped text and cannot supply a new action, URL or style',()=>{
  const data=sample();
  data.rows[1].part=data.selected.part='</bdi><img src="//outside"><button data-do="approve"> & "Go"';
  const html=chart('chat-2',data);
  assert.match(html,/&lt;img src=&quot;\/\/outside&quot;&gt;/);
  assert.match(html,/&amp; &quot;Go&quot;/);
  assert.doesNotMatch(html,/<img|data-do="approve"/);
  assert.deepEqual(Array.from(html.matchAll(/data-do="([^"]+)"/g),m=>m[1]),Array(3).fill('evidenceCells'));
  assert.equal(chart('abc.2" data-do="send',data),'');
});

test('missing inputs, incorrect units, invalid cells and mismatched arithmetic produce no controls',()=>{
  for(const missing of [null,{},'model text',{rows:[]}]){
    assert.equal(chart('job',missing),'');
  }
  for(const change of [
    d=>d.rows[0].used='NaN',d=>d.rows[0].planned='-60',d=>d.rows[0].planned=true,
    d=>d.rows[0].part='\u202e',d=>d.rows[0].unit='kg',
    d=>d.rows[0].used='1.0001',d=>d.rows[0].difference='200',d=>d.rows[0].planned_cells='B7',
    d=>d.selected.row=4,d=>d.selected.planned='400',d=>d.rows.reverse(),d=>d.rows.pop(),
    d=>d.source.last_row=10002,d=>d.source.sheet='Other',d=>d.rows[1]=null
  ]){
    const d=sample();change(d);
    assert.equal(chart('job',d),'',String(change));
  }
});
