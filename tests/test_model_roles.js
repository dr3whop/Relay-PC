// Synthetic registry and local catalog. No browser, API or saved settings.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','model-roles.js'),'utf8');
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
  .replaceAll('"','&quot;').replaceAll("'",'&#39;');
const render=vm.runInNewContext(source+'\nmodelRolesHTML',{
  esc,btn:(action,text,icon,cls,id)=>'<button data-do="'+esc(action)+'" data-id="'+esc(id)+'">'+esc(text)+'</button>'
});
function fixture(){
  const shared={selected:'',auto:true,effective:'everyday',configId:'1'.repeat(24),previous:null,
    previousConfigId:null,revision:3,changedAt:1700000000.25,resolved:true,
    reported:{context_length:8192,quantization:'Q4_K_M',format:'gguf',engine:'local',version:'1.1.3',
      vision:true,trained_for_tool_use:true,reasoning:false}};
  const roles={
    chat:{...shared,selected:'everyday',auto:false,previous:'older',revision:4,previousConfigId:'2'.repeat(24)},
    tools:{...shared,previous:''},vision:{...shared,previous:'eye'},
    reasoning:{...shared,selected:'check',auto:false,effective:'check',configId:'3'.repeat(24),previous:'',
      previousConfigId:'1'.repeat(24),reported:{reasoning:true},revision:2}
  };
  return {registry:{profile:'online',revision:9,roles},models:['everyday','check','eye','older']};
}

test('Reasoning explains complex tasks and automatic fallback without changing the selection',()=>{
  const args=fixture(),before=structuredClone(args),html=render(args);
  assert.equal((html.match(/<select /g)||[]).length,1);
  assert.match(html,/<label for="reasoningchoice">Reasoning<\/label>/);
  assert.match(html,/<select id="reasoningchoice" aria-describedby="reasoningchoiceGuide">/);
  assert.match(html,/<option value="">Automatic<\/option>/);
  assert.match(html,/<option value="check" selected>check<\/option>/);
  assert.match(html,/complex text requests and second opinions/);
  assert.match(html,/Automatic prefers a larger installed reasoning model.*falls back to the Chat model/);
  assert.equal((html.match(/ selected>/g)||[]).length,1);
  assert.deepEqual(args,before);
});

test('saved roles distinguish profile, role revisions, effective models and reported configuration history',()=>{
  const args=fixture();args.registry.profile='offline';
  const html=render(args);
  assert.match(html,/Saved model roles · Revision 9/);
  assert.match(html,/Offline profile/);
  assert.match(html,/Chat &amp; documents<\/strong><span>Revision 4/);
  assert.match(html,/Agent tools<\/strong><span>Revision 3/);
  assert.match(html,/Vision<\/strong><span>Revision 3/);
  assert.match(html,/Reasoning<\/strong><span>Revision 2/);
  assert.match(html,/Same as chat · everyday/);
  assert.match(html,/Automatic · everyday/);
  assert.ok(html.includes('datetime="2023-11-14T22:13:20.250Z"'));
  assert.ok(html.includes('Previous · <bdi>older</bdi> · Config <code>'+'2'.repeat(24)+'</code>'));
  assert.ok(html.includes('Config <code>'+'3'.repeat(24)+'</code>'));
  assert.match(html,/Reported · gguf · Q4_K_M · local · 1.1.3/);
  assert.match(html,/Reported · Reasoning/);
  assert.doesNotMatch(html,/verified|strongest|top pick/i);
});

test('an explicit rollback to Automatic differs from no history or a named prior model',()=>{
  const args=fixture(),item=args.registry.roles.reasoning;
  const shared=render(args);
  assert.match(shared,/data-do="restoreModel" data-id="reasoning_model">Restore Reasoning · Automatic/);
  assert.equal((shared.match(/data-do="restoreModel"/g)||[]).length,1);
  item.previous=null;
  assert.doesNotMatch(render(args),/data-do=/);
  item.previous='older';
  assert.match(render(args),/data-do="restoreModel" data-id="reasoning_model">Restore Reasoning · older/);
  item.previous='missing';
  assert.doesNotMatch(render(args),/data-do=/);
  assert.match(render(args),/previous Reasoning model is unavailable/);
});

test('automatic selection survives an unresolved role without guessing a loaded model',()=>{
  const args=fixture(),item=args.registry.roles.reasoning;
  Object.assign(item,{selected:'',auto:true,effective:null,resolved:false,configId:null,reported:{},previous:null});
  const html=render(args);
  assert.match(html,/<option value="" selected>Automatic<\/option>/);
  assert.match(html,/Automatic · No model assigned/);
  assert.doesNotMatch(html,/loaded|Unavailable/);
});

test('a missing saved model stays selected but disabled until the owner makes an available choice',()=>{
  const args=fixture();args.models=['everyday','everyday',null,'','eye'];
  const html=render(args);
  assert.match(html,/<option value="check" selected disabled>check · Unavailable/);
  assert.match(html,/aria-describedby="reasoningchoiceGuide reasoningMissing"/);
  assert.equal((html.match(/<option value="everyday"/g)||[]).length,1);
  assert.equal((html.match(/ selected/g)||[]).length,1);
  assert.doesNotMatch(html,/<option value="" selected/);
});

test('catalog IDs, saved names and reported values cannot add controls or disclose unrelated metadata',()=>{
  const text='x"><img src="external"><button data-do="send"> & test',args=fixture();
  args.models.push(text);
  const item=args.registry.roles.reasoning;
  Object.assign(item,{selected:text,effective:text,previous:text,configId:text,previousConfigId:text,changedAt:Infinity,
    reported:{format:'gguf',engine:'<svg onload="run()">',key:'private-path',token:'secret-token',context_length:'bad'}});
  const html=render(args);
  assert.ok(html.includes('<option value="'+esc(text)+'" selected>'));
  assert.ok(html.includes('Restore Reasoning · '+esc(text)));
  assert.doesNotMatch(html,/<img|<svg|data-do="send"|private-path|secret-token|bad tokens|Invalid Date/);
  assert.equal((html.match(/<button /g)||[]).length,1);
});

test('an older or malformed registry adds no selection that might overwrite a preference',()=>{
  assert.equal(render(), '');
  assert.equal(render({models:['demo']}),'');
  for(const change of [args=>args.registry.profile='unknown',args=>args.models=null,
      args=>args.registry.roles.reasoning=null,args=>args.registry.roles.reasoning.selected='\u202etest']){
    const args=fixture();change(args);assert.equal(render(args),'');
  }
});
