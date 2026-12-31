"use strict";

// Called only from the existing local PC Workspace shell.
const ProjectHandoffEntry = (() => {
  let mounted=null;
  const route=(operation,data,signal)=>api("project-handoff/"+operation,data,null,signal);

  function scope(){
    const workspace=data?.workspace;
    if(!localRelay || !ticket || data?.pc!==true || data.offline || data.repositoryCoding!==true ||
      workspace?.project!=="owner" || !Number.isSafeInteger(workspace.version) || workspace.version<0 ||
      typeof data.draftSession!=="string" || !data.draftSession)return null;
    return {actor:data.draftSession,project:"owner",version:workspace.version};
  }

  function close(){
    mounted?.dispose();
    mounted=null;
  }

  function open(){
    if(!scope())return;
    close();
    popup("Project Handoff",'<div id="projectHandoffPanel"></div>',"projectHandoff");
    mounted=ProjectHandoffView.mount($("projectHandoffPanel"),{
      getScope:()=>liveDialog==="projectHandoff"?scope():null,
      previewGoal:(file,{signal})=>api("project-handoff/preview-goal",{},file,signal),
      importGoal:(previewId,{signal})=>route("import-goal",{previewId},signal),
      createDraft:({taskId,repoAlias},{signal})=>route("create-draft",{taskId,repoAlias},signal),
      async openDraft(draft){
        const selected=scope();
        if(!selected||liveDialog!=="projectHandoff"||!connections)return;
        await navigate("new");
        const current=scope();
        if(current?.actor===selected.actor&&current.version===selected.version&&view==="new"){
          await connections.open(true,draft);
        }
      },
      previewResult:(taskId,{signal})=>route("preview-result",{taskId},signal),
      exportResult:(exportId,{signal})=>route("release-result",{exportId},signal),
      download:({name,text})=>saveDownload(name,new Blob([text],{type:"application/json"})),
    });
  }

  return Object.freeze({available:()=>Boolean(scope()),open,close});
})();
