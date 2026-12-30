// Exercise the browser controller without reading real settings or starting Relay.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','appearance.js'),'utf8');
const home={pc:true,draftScope:'example-maker-123456',model:'first'};
const key='relay.appearance.v1.'+home.draftScope;

function fixture(records=new Map()){
  const access=[],root={},keyboard={},media={matches:false,addEventListener(type,fn){this[type]=fn}};
  const window={
    matchMedia:()=>media,
    localStorage:{
      getItem(name){access.push(name);return records.get(name)??null},
      setItem(name,value){access.push(name);records.set(name,value)},
      removeItem(name){access.push(name);records.delete(name)}
    }
  };
  const panel={
    replaceChildren(){
      if(this.reset)this.reset.isConnected=false;
      this.controls={};this.markup='';
    },
    set innerHTML(value){
      this.replaceChildren();this.markup=value;
      this.reset={isConnected:true};this.status={};
      for(const [,tag,name] of value.matchAll(/<(select|input) name="(\w+)"/g)){
        this.controls[name]={type:tag==='input'?'checkbox':'select-one',name};
      }
    },
    querySelector(selector){return selector==='button'?this.reset:this.status},
    querySelectorAll(){return Object.values(this.controls)}
  };
  const focus={hidden:true,setAttribute(name,value){this[name]=value}};
  const document={
    documentElement:{dataset:root},
    getElementById:id=>({focusView:focus,appearancePanel:panel})[id],
    querySelector:selector=>selector==='dialog[open]'&&document.dialogOpen,
    addEventListener(type,fn){keyboard[type]=fn}
  };
  const appearance=vm.runInNewContext(source+'\nsetupAppearance()',{window,document});
  const open=(data=home)=>{appearance.sync(data);appearance.mount()};
  const change=(name,value)=>{
    const input=panel.controls[name];
    input[input.type==='checkbox'?'checked':'value']=value;
    input.onchange();
  };
  const escape=extra=>keyboard.keydown({key:'Escape',...extra});
  return {root,window,document,media,panel,focus,access,records,appearance,open,change,escape};
}

test('previous layout stays local and resets independently of the grant',()=>{
  const {open,change,root,appearance,panel}=fixture();
  open();
  const theme=appearance.shareable();
  change('legacyLayout',true);
  assert.equal(root.relayLegacyLayout,'on');
  assert.deepEqual(appearance.shareable(),theme);
  panel.reset.onclick();
  assert.equal(root.relayLegacyLayout,undefined);
});

test('live controls update one sample in place and save only appearance values for offline reopening',()=>{
  const {open,panel,root,records,change,appearance}=fixture();
  open({...home,displayName:'Private',token:'secret',targets:['private.xlsx'],desktop:true});
  const original=panel.controls;
  assert.match(panel.markup,/<summary>Appearance<\/summary>/);
  assert.match(panel.markup,/role="status"/);
  assert.deepEqual(root,{relayTheme:'paper',relayAccent:'forest',relaySize:'16',relayDensity:'comfortable',
    relayScenery:'show',relayMotion:'system'});
  const choices={theme:'midnight',accent:'ocean',size:'20',density:'compact',scenery:false,reduceMotion:true};
  for(const [name,value] of Object.entries(choices))change(name,value);
  assert.equal(panel.controls,original);
  assert.deepEqual(root,{relayTheme:'midnight',relayAccent:'ocean',relaySize:'20',relayDensity:'compact',
    relayScenery:'hide',relayMotion:'reduce'});
  assert.equal(records.size,1);
  assert.deepEqual(JSON.parse(records.get(key)),choices);
  appearance.sync({...home,model:'other'});
  assert.equal(panel.controls,original);
  const restart=fixture(records);
  restart.open({...home,offline:true,model:'other'});
  assert.deepEqual(restart.root,root);
  assert.equal(restart.panel.controls.scenery.checked,false);
  assert.equal(restart.panel.controls.reduceMotion.checked,true);
  assert.equal(restart.panel.controls.accent.value,'ocean');
});

test('paired appearance applies only an allowlisted grant and clears it when revoked',()=>{
  const {appearance,root,records}=fixture();
  appearance.sync({pc:false,identity:{appearance:{theme:'midnight',accent:'ocean',size:'20'}}});
  assert.deepEqual(root,{relayTheme:'midnight',relayAccent:'ocean'});
  appearance.sync({pc:false,identity:{appearance:{theme:'paper',accent:'unknown'}}});
  assert.deepEqual(root,{relayTheme:'paper'});
  appearance.sync({pc:false,identity:{appearance:{theme:'midnight',accent:'iris'}}});
  appearance.sync({pc:false});
  assert.deepEqual(root,{relayTheme:'paper'});
  assert.equal(records.size,0);
});

test('System tracks OS theme changes while explicit themes remain selected',()=>{
  const {media,open,root,change}=fixture();
  media.matches=true;open();
  assert.equal(root.relayTheme,'midnight');
  media.matches=false;media.change();
  assert.equal(root.relayTheme,'paper');
  change('theme','midnight');media.change();
  assert.equal(root.relayTheme,'midnight');
  change('theme','paper');media.matches=true;media.change();
  assert.equal(root.relayTheme,'paper');
  change('theme','system');
  assert.equal(root.relayTheme,'midnight');
});

test('Focus survives polling but never persists and Escape yields to dialogs, shortcuts and input composition',()=>{
  const {open,root,focus,escape,document,appearance,records}=fixture();
  open();
  assert.equal(focus.hidden,false);
  focus.onclick();
  appearance.sync({...home,model:'other'});
  assert.equal(focus['aria-pressed'],'true');
  assert.equal(root.relayFocus,'on');
  document.dialogOpen=true;escape();document.dialogOpen=false;
  for(const e of [{key:'Enter'},{defaultPrevented:true},{isComposing:true},{repeat:true},{ctrlKey:true}])escape(e);
  assert.equal(root.relayFocus,'on');
  escape();
  assert.equal(root.relayFocus,undefined);
  assert.equal(focus['aria-pressed'],'false');
  focus.onclick();focus.onclick();
  assert.equal(root.relayFocus,undefined);
  assert.equal(records.size,0);
});

test('phone, lock and invalid scopes cannot load or retain PC choices or reactivate stale controls',()=>{
  const {open,panel,root,focus,change,media,access}=fixture();
  open();change('theme','midnight');focus.onclick();
  const stale=panel.controls.theme,reset=panel.reset;
  access.length=0;
  for(const data of [null,{...home,pc:false},{...home,pc:'true'},{pc:true},{...home,draftScope:'../invalid/scope'}]){
    open(data);
    focus.onclick();media.change();stale.onchange();reset.onclick();
    assert.deepEqual(root,data?.pc===false?{relayTheme:'paper'}:{});
    assert.equal(focus.hidden,true);
    assert.equal(panel.markup,'');
  }
  assert.deepEqual(access,[]);
});

test('changing workspace drops focus and protects the previous scope, including when its panel is reused',()=>{
  const {open,root,panel,focus,change,records}=fixture();
  open();change('accent','iris');focus.onclick();
  const prior=panel.reset;
  open({...home,draftScope:'example-study-123456'});
  assert.equal(root.relayFocus,undefined);
  assert.equal(root.relayAccent,'forest');
  change('accent','ocean');
  open();prior.onclick();
  assert.equal(root.relayAccent,'iris');
  assert.equal(records.size,2);
});

test('reset touches only appearance, preserving draft, focus, model and greeting',()=>{
  const records=new Map([['relay.drafts.v1.'+home.draftScope,'my draft'],['model','old'],['greeting','private']]);
  const prior=new Map(records);
  const {open,root,panel,focus,change}=fixture(records);
  open();focus.onclick();change('accent','iris');change('size','18');change('scenery',false);
  panel.reset.onclick();
  assert.deepEqual(records,prior);
  assert.equal(root.relayAccent,'forest');
  assert.equal(root.relayFocus,'on');
  assert.equal(panel.controls.size.value,'16');
  assert.equal(panel.controls.scenery.checked,true);
  assert.match(panel.status.textContent,/reset/);
});

test('malformed or unexpected storage values cannot add attributes or restore authority',()=>{
  const invalid={theme:'<script>',accent:'ocean',size:10000,density:['compact'],scenery:'false',
    reduceMotion:'yes',desktop:true,relayFocus:'on',token:'secret'};
  const {open,root,change,records,panel}=fixture(new Map([[key,JSON.stringify(invalid)]]));
  open();
  assert.deepEqual(root,{relayTheme:'paper',relayAccent:'ocean',relaySize:'16',relayDensity:'comfortable',
    relayScenery:'show',relayMotion:'system'});
  change('theme','unknown');change('size','18');
  assert.doesNotMatch(records.get(key),/unknown|secret|desktop|script/);
  assert.doesNotMatch(panel.markup,/secret|script/);
  const corrupt=fixture(new Map([[key,'{broken']]));
  corrupt.open();
  assert.equal(corrupt.root.relayTheme,'paper');
  assert.match(corrupt.panel.status.textContent,/could not be read/);
});

test('blocked browser storage leaves session changes and reset usable with a visible warning',()=>{
  const {open,window,panel,root,change,appearance}=fixture();
  Object.defineProperty(window,'localStorage',{get(){throw Error('blocked')}});
  open();change('size','20');
  appearance.sync(home);
  assert.equal(root.relaySize,'20');
  assert.match(panel.status.textContent,/could not save/);
  panel.reset.onclick();
  assert.equal(root.relaySize,'16');
  assert.match(panel.status.textContent,/could not save/);
});
