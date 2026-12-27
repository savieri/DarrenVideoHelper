'use strict';

// Runs in the page's isolated world so that the media host sees the normal
// document origin. Never copies cookies or changes request headers. Port
// disconnect aborts the request, including when the popup is closed.
function pageReader(channel, src, limit) {
  const port = chrome.runtime.connect({name:channel});
  const controller = new AbortController();
  let resume;
  port.onDisconnect.addListener(()=>{controller.abort(); resume?.();});
  port.onMessage.addListener(()=>resume?.());
  async function send(data) {
    const pending = new Promise(resolve=>{resume=resolve;});
    port.postMessage(data);
    await pending;
    if (controller.signal.aborted) throw Error('cancel');
  }
  // Capture only the selected HTML video. No microphone, screen, canvas or
  // tab capture. Chrome enforces media origin and encryption restrictions.
  function record(source) {
    return new Promise((resolve,reject)=>{
      const v=document.querySelectorAll('video')[source.index];
      const same=()=>v?.isConnected && v.currentSrc===source.src && location.href===source.href &&
        !v.mediaKeys && !v.srcObject && !v.controlsList?.contains('nodownload') &&
        !document.querySelector('#movie_player.ad-showing');
      if (!same() || v.paused || v.ended || v.readyState<2 || !v.videoWidth ||
          !Number.isFinite(v.duration) || !v.checkVisibility()) return reject(Error('changed'));
      const sourceRect=v.getBoundingClientRect();
      if (sourceRect.width<=0 || sourceRect.height<=0 || sourceRect.bottom<=0 ||
          sourceRect.top>=innerHeight || sourceRect.right<=0 || sourceRect.left>=innerWidth) return reject(Error('changed'));
      let stream, recorder, timer, closed=false, size=0;
      const parts=[], listeners=new AbortController();
      function cleanup() {
        closed=true;
        clearInterval(timer);
        listeners.abort();
        port.onMessage.removeListener(onCommand);
        if (recorder?.state==='recording') recorder.stop();
        stream?.getTracks().forEach(track=>track.stop());
      }
      function fail(reason) {
        if (closed) return;
        cleanup();
        reject(Error(reason));
      }
      function finish() {
        if (closed || recorder?.state!=='recording') return;
        if (!same()) return fail('changed');
        recorder.stop();
      }
      function onCommand(command) {
        if (command==='finish') finish();
      }
      try {
        stream=v.captureStream();
        const tracks=stream.getTracks();
        if (!stream.getVideoTracks().length || !stream.getAudioTracks().length ||
            tracks.some(t=>t.muted || t.readyState!=='live')) return fail('capture');
        const mimeType='video/webm;codecs=vp8,opus';
        recorder=new MediaRecorder(stream,{mimeType,videoBitsPerSecond:3000000});
        const listen=(obj,type,fn)=>obj.addEventListener(type,fn,{signal:listeners.signal});
        listen(controller.signal,'abort',()=>fail('cancel'));
        listen(v,'encrypted',()=>fail('capture'));
        listen(v,'emptied',()=>fail('changed'));
        for (const type of ['pause','ended','seeking']) listen(v,type,finish);
        for (const track of tracks) listen(track,'mute',()=>v.ended?finish():fail('capture'));
        port.onMessage.addListener(onCommand);
        recorder.onerror=()=>fail('capture');
        recorder.ondataavailable=event=>{
          if (closed || !event.data.size) return;
          size+=event.data.size;
          if (size>limit) return fail('large');
          parts.push(event.data);
          if (size>=limit-8388608) finish();
        };
        recorder.onstop=()=>{
          if (closed) return;
          if (!size) return fail('capture');
          cleanup();
          resolve(new Response(new Blob(parts,{type:'video/webm'}),{headers:{'Content-Length':String(size)}}));
        };
        const start=performance.now();
        recorder.start(1000);
        const pulse=()=>{
          if (closed || recorder.state==='inactive') return;
          if (!same()) return fail('changed');
          try {port.postMessage({elapsed:Math.floor((performance.now()-start)/1000),bytes:size});}
          catch {fail('cancel');}
        };
        timer=setInterval(pulse,500);
        pulse();
      } catch {fail('capture');}
    });
  }
  async function run() {
    const res=typeof src==='object'?await record(src):await fetch(src,{signal:controller.signal,credentials:'omit',cache:'no-store'});
    if (res.status!==200 || !res.body || /^(text\/|application\/(json|xml|.*mpegurl|dash\+xml))/i.test(res.headers.get('content-type')||'')) {
      await res.body?.cancel();
      if ([401,403,451].includes(res.status)) throw Error('denied');
      if (res.status===206) throw Error('partial');
      throw Error('response');
    }
    const size=Number(res.headers.get('content-length'))||0;
    if (size>limit) {await res.body.cancel();throw Error('large');}
    const reader=res.body.getReader();
    let total=0;
    let buffers=[],length=0;
    async function flush() {
      if (!length) return;
      const reader=new FileReader();
      const encoded=await new Promise((resolve,reject)=>{
        reader.onload=()=>resolve(String(reader.result).split(',')[1]);
        reader.onerror=()=>reject(Error('unavailable'));
        reader.readAsDataURL(new Blob(buffers));
      });
      await send({encoded,size});
      buffers=[];length=0;
    }
    for (;;) {
      const {value,done}=await reader.read();
      if (done) break;
      total+=value.length;
      if (total>limit) {await reader.cancel();throw Error('large');}
      for(let i=0;i<value.length;i+=262144) {
        const piece=value.subarray(i,i+262144);
        length+=piece.byteLength;buffers.push(piece);
        if (length>=262144) await flush();
      }
    }
    await flush();
    if (!total) throw Error('unavailable');
    port.postMessage({finished:total});
  }
  run().catch(e=>{
    if (!controller.signal.aborted) {
      try {port.postMessage({error:['large','capture','changed','denied','partial','response'].includes(e.message)?e.message:'unavailable'});} catch {}
    }
  });
}

function readInTab(clip, src, limit, signal, progress, recording) {
  return new Promise((resolve,reject)=>{
    const channel='dvh-'+crypto.randomUUID();
    const parts=[];
    let length=0,port,done=false,timer;
    function close(error) {
      if (done) return;
      done=true;
      clearTimeout(timer);
      chrome.runtime.onConnect.removeListener(connect);
      signal.removeEventListener('abort',cancel);
      port?.disconnect();
      if (error) reject(Error(error));
      else resolve(new Blob(parts));
    }
    const cancel=()=>close('cancel');
    const tick=()=>{clearTimeout(timer);timer=setTimeout(()=>close('timeout'),45000);};
    function connect(p) {
      if (port || p.name!==channel || p.sender?.tab?.id!==clip.tabId ||
          p.sender?.documentId!==clip.documentId || p.sender?.frameId!==0) return;
      port=p;
      port.onDisconnect.addListener(()=>close('unavailable'));
      port.onMessage.addListener(m=>{
        tick();
        if (m.error) return close(m.error);
        if (recording && Number.isFinite(m.elapsed)) {
          recording(m.elapsed,m.bytes,()=>{if(!done) port.postMessage('finish');});
          return;
        }
        if (m.finished) return close(m.finished===length ? '' : 'incomplete');
        if (!m.encoded || m.encoded.length>750000) return close('invalid');
        try {
          const str=atob(m.encoded), bytes=new Uint8Array(str.length);
          for (let i=0;i<str.length;i++) bytes[i]=str.charCodeAt(i);
          length+=bytes.length;
          if (length>limit) return close('large');
          parts.push(bytes);
          progress(length,m.size);
          port.postMessage('next');
        } catch {close('invalid');}
      });
    }
    if (signal.aborted) return cancel();
    signal.addEventListener('abort',cancel,{once:true});
    chrome.runtime.onConnect.addListener(connect);
    tick();
    chrome.scripting.executeScript({target:{tabId:clip.tabId,documentIds:[clip.documentId]},
      func:pageReader,args:[channel,src,limit]}).catch(()=>close('changed'));
  });
}

async function readTrack(clip, urls, limit, signal, progress) {
  let failure;
  for (const url of urls.slice(0,4)) {
    if (signal.aborted) throw Error('cancel');
    if (safeMediaUrl(url,clip.provider)!==url) throw Error('invalid');
    try {
      return await readInTab(clip,url,limit,signal,progress);
    } catch(e) {
      if (['cancel','large','changed'].includes(e.message)) throw e;
      failure=e;
    }
  }
  throw failure || Error('unavailable');
}

function processMedia(job,signal) {
  return new Promise((resolve,reject)=>{
    if (signal.aborted) return reject(Error('cancel'));
    const worker=new Worker('site-worker.mjs',{type:'module'});
    function finish(error,value) {
      worker.terminate();
      clearTimeout(timer);
      signal.removeEventListener('abort',cancel);
      if (error) reject(Error(error));
      else resolve(value);
    }
    const timer=setTimeout(()=>finish('timeout'),100000);
    const cancel=()=>finish('cancel');
    signal.addEventListener('abort',cancel,{once:true});
    worker.onmessage=({data})=>finish(data.error,data);
    worker.onerror=()=>finish('invalid');
    worker.postMessage(job);
  });
}

async function siteFile(item,audioOnly,signal,progress) {
  const current=await refreshChoice(item);
  const limit=256*1024*1024;
  const pair=current.mode==='pair';
  const main=await readTrack(current,audioOnly && pair?current.audioUrls:current.urls,limit,signal,
    (n,size)=>progress(audioOnly&&pair?'audio':'video',n,size));
  const audio=pair && !audioOnly ? await readTrack(current,current.audioUrls,limit-main.size,signal,
    (n,size)=>progress('audio',n,size)) : null;
  progress(pair && !audioOnly?'merge':'check');
  const file=await processMedia({main,audio,duration:current.duration,audioOnly,pair,
    requireAudio:current.provider==='YouTube'},signal);
  if (signal.aborted) throw Error('cancel');
  return file;
}

async function recordFile(selected,signal,onTime,processing) {
  const tab=await chrome.tabs.get(selected.tabId);
  if (tab.url!==selected.href || !tab.active) throw Error('changed');
  const {record}=await getPlatform(tab);
  if (!record || ['pageKey','documentId','href','index','src'].some(k=>record[k]!==selected[k])) throw Error('changed');
  const main=await readInTab(record,{href:record.href,index:record.index,src:record.src},
    256*1024*1024,signal,processing,onTime);
  return processMedia({main,recording:true},signal);
}
