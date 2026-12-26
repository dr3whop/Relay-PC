const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {test}=require('node:test');
const {runInNewContext}=require('node:vm');

const app=readFileSync(join(__dirname,'..','web','app.js'),'utf8');
const memoryViews=app.slice(app.indexOf('function memory(){'),app.indexOf('function rich('));
const navigate=app.slice(app.indexOf('async function navigate('),app.indexOf('async function updateChat('));

function sidebar(analysisReady){
  let panels=[];
  let heading='';
  const noop=()=>{};
  const page={
    querySelector(){return {insertAdjacentHTML(position,html){
      assert.equal(position,'beforeend');
      assert.match(html,/id="learningPanel"/);
      panels.push('learningPanel');
    }}}
  };
  const elements={page,compose:{},dock:{appendChild:noop},composeGuidance:{}};
  const sandbox={
    $:id=>elements[id]||(panels.includes(id)?{}:null),
    view:'tasks',current:'',mode:'chat',lastHome:Date.now(),pageGeneration:0,
    desktopWindow:null,desktopAccess:null,threadRequest:0,
    projectSpaces:{memory(){heading='Memory';panels=[];return true}},
    assistantProfiles:{mount(){panels.push('Assistant profile')},cleanup:noop},
    analysis:{mount(){heading='Analyze tables';panels=[];return analysisReady},cleanup:noop},
    learning:{mount(){panels.push('Improve Relay','Idle improvements','What improved')},cleanup:noop},
    talkPanel:null,gameTalk:null,codeCheck:null,recurrences:null,library:null,
    temporaryChat:null,opinions:null,readAloud:null,workPanel:null,drafts:null,
    voice:{cancel:noop},chatLinks:{reset:noop},pcFiles:{reset:noop},
    stopUpload:noop,closePop:noop,setSidebarOverlay:noop,resetDraft:noop,
    autoRoute:()=>false,clearLiveAnswer:noop,syncSidebarSelection:noop,tick:noop,
    notify:message=>assert.fail(message)
  };
  runInNewContext(memoryViews+navigate,sandbox);
  return {navigate:sandbox.navigate,visible:()=>[heading,...panels.filter(id=>id!=='learningPanel')]};
}

test('improvements mount in Analyze & Improve and Memory shows just notes and profiles',async()=>{
  const views=sidebar();
  await views.navigate('analysis');
  assert.deepEqual(views.visible(),['Analyze tables','Improve Relay','Idle improvements','What improved']);
  await views.navigate('memory');
  assert.deepEqual(views.visible(),['Memory','Assistant profile']);
  await views.navigate('analysis');
  assert.deepEqual(views.visible(),['Analyze tables','Improve Relay','Idle improvements','What improved']);
});

test('a late analysis mount cannot attach improvements to Memory',async()=>{
  let finish;
  const views=sidebar(new Promise(resolve=>{finish=resolve}));
  await views.navigate('analysis');
  await views.navigate('memory');
  finish();
  await Promise.resolve();
  assert.deepEqual(views.visible(),['Memory','Assistant profile']);
});
