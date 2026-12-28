"use strict";

function setupRelayConnection({active,status,events,recovered,disconnected}){
  let attempt=null,retry,lastStart=-Infinity;
  const available=()=>active()&&!document.hidden&&navigator.onLine!==false;

  function suspend(){
    clearTimeout(retry);
    attempt?.abort();
    attempt=null;
  }

  function resume(force=false){
    if(!available())return;
    if(!force&&performance.now()-lastStart<250&&(attempt||retry))return;
    suspend();
    lastStart=performance.now();
    const request=attempt=new AbortController();
    const {signal}=request;
    let watchdog,validated=false;
    const current=()=>attempt===request&&!signal.aborted;
    const arm=()=>{clearTimeout(watchdog);watchdog=setTimeout(()=>request.abort(),12000)};
    const ready=()=>{
      if(!current()||validated)return;
      validated=true;
      recovered();
    };
    arm();
    // Independently validate HTTP even on networks that buffer or disallow SSE.
    const validation=status(signal).then(value=>{
      if(!value?.connected)throw Error('Relay is unavailable.');
      ready();
    });
    (async()=>{
      let reader;
      try{
        const response=await events(signal);
        if(!response.ok||!response.headers.get('content-type')?.startsWith('text/event-stream'))
          throw Error('Relay event stream unavailable.');
        reader=response.body.getReader();
        const decoder=new TextDecoder();
        let pending='';
        while(current()){
          const {done,value}=await reader.read();
          if(done)break;
          pending+=decoder.decode(value,{stream:true});
          for(let end;(end=pending.indexOf('\n\n'))!==-1;){
            const frame=pending.slice(0,end);
            pending=pending.slice(end+2);
            if(frame.startsWith('event: ready\n'))arm();
          }
          if(pending.length>4096)break;
        }
      }catch{/* Status and polling still work through a buffering proxy. */}
      finally{
        reader?.cancel().catch(()=>{});
        await validation.catch(()=>{});
        clearTimeout(watchdog);
        if(attempt===request){
          attempt=null;
          if(!validated&&available())disconnected();
          if(available())retry=setTimeout(resume,validated?2000:700);
        }
      }
    })();
    // Install a rejection handler before the stream finishes.
    validation.catch(()=>{if(current())request.abort()});
  }

  document.addEventListener('visibilitychange',()=>{if(document.hidden)suspend();else resume()});
  globalThis.addEventListener('pageshow',event=>resume(event.persisted));
  globalThis.addEventListener('pagehide',suspend);
  globalThis.addEventListener('focus',()=>resume());
  globalThis.addEventListener('online',()=>resume());
  globalThis.addEventListener('offline',()=>{suspend();if(active())disconnected()});
  return {resume,suspend};
}
