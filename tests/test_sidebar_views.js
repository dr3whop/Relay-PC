const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {test}=require('node:test');
const {runInNewContext}=require('node:vm');

const app=readFileSync(join(__dirname,'..','web','app.js'),'utf8');
const css=readFileSync(join(__dirname,'..','web','style.css'),'utf8');
const memoryViews=app.slice(app.indexOf('function memory(){'),app.indexOf('function rich('));
const pendingTurn=app.slice(app.indexOf('let pendingTurn='),app.indexOf('function responseDetails('));
const navigate=app.slice(app.indexOf('async function navigate('),app.indexOf('async function updateChat('));
const transferStatus=app.slice(app.indexOf('function clearWorkspaceTransferStatus('),app.indexOf('let uploadController;'));
const repositoryStatus=app.slice(app.indexOf('function syncRepositoryJobStatus('),app.indexOf('function review('));

function sidebar(analysisReady){
  let panels=[];
  let learningPanel=null;
  let improvements=[];
  let heading='';
  const noop=()=>{};
  const page={
    querySelector(){return {insertAdjacentHTML(position,html){
      assert.equal(position,'beforeend');
      assert.match(html,/id="learningPanel"/);
      learningPanel={hidden:false};
    }}}
  };
  const elements={page,compose:{},dock:{appendChild:noop},composeGuidance:{},repositoryJobStatus:{textContent:'Previous task'},
    workspaceUploadStatus:{textContent:''},workspaceDownloadStatus:{textContent:''}};
  const sandbox={
    $:id=>id==='learningPanel'?learningPanel:elements[id],
    view:'tasks',current:'',mode:'chat',lastHome:Date.now(),pageGeneration:0,
    desktopWindow:null,desktopAccess:null,threadRequest:0,
    projectSpaces:{memory(){heading='Memory';panels=[];learningPanel={hidden:false};return true}},
    assistantProfiles:{mount(){panels.push('Assistant profile')},cleanup:noop},
    analysis:{mount(){heading='Analyze tables';panels=[];learningPanel=null;return analysisReady},cleanup:noop},
    learning:{mount(){improvements=['Improve Relay','Idle improvements','What improved']},cleanup(){improvements=[]}},
    talkPanel:null,gameTalk:null,codeCheck:null,recurrences:null,library:null,
    temporaryChat:null,opinions:null,readAloud:null,workPanel:null,drafts:null,
    voice:{cancel:noop},chatLinks:{reset:noop},pcFiles:{reset:noop},
    stopScreenCapture:noop,stopUpload:noop,closePop:noop,setSidebarOverlay:noop,resetDraft:noop,updateJumpLatest:noop,
    autoRoute:()=>false,clearLiveAnswer:noop,syncMobileRunActions:noop,syncSidebarSelection:noop,tick:noop,
    notify:message=>assert.fail(message)
  };
  runInNewContext(memoryViews+pendingTurn+repositoryStatus+transferStatus+navigate,sandbox);
  return {navigate:sandbox.navigate,status:()=>elements.repositoryJobStatus.textContent,visible:()=>[heading,...panels,...(learningPanel?.hidden?[]:improvements)]};
}

test('improvements mount in Analyze & Improve and Memory shows just notes and profiles',async()=>{
  assert.match(css,/\.memory-page\s+:is\(#learningPanel,\.learning-card\)\s*\{\s*display:\s*none\s*!important\s*\}/);
  const views=sidebar();
  await views.navigate('analysis');
  assert.equal(views.status(),'');
  assert.deepEqual(views.visible(),['Analyze tables','Improve Relay','Idle improvements','What improved']);
  await views.navigate('memory');
  assert.deepEqual(views.visible(),['Memory','Assistant profile']);
  await views.navigate('analysis');
  assert.equal(views.status(),'');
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
