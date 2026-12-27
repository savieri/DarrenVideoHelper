'use strict';
const $ = q => document.querySelector(q);
const zh = chrome.i18n.getUILanguage().toLowerCase().startsWith('zh');
const t = (en, cn) => zh ? cn : en;
document.documentElement.lang = zh ? 'zh-CN' : 'en';
$('#rights').textContent = t('Only save media you have rights to.', '仅保存你有权下载的内容。');
$('#kinds').textContent = t('Video + Audio', '视频 + 音频');
$('#refresh').title = t('Scan again', '重新扫描');
$('#refresh').setAttribute('aria-label', $('#refresh').title);
const pending = new Map();

// Allowlisted fields only. Nothing is persisted or transmitted.
const diagnostics = $('#diagnostics');
diagnostics.querySelector('summary').textContent=t('Test details','测试信息');
let testContext='';
function report(stage,reason) {
  if (!testContext) return;
  const codes=['open','detail','changed','verify','restricted','studio','missing','pair','direct',
    'invalid','incomplete','missingTrack','timeout','large','codec','cancel','capture','success','failed',
    'unavailable','denied','partial','response'];
  const code=codes.includes(reason)?reason:'failed';
  diagnostics.querySelector('code').textContent=testContext+' · '+stage+' / '+code;
}

function stamp(s) {
  return Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2,'0');
}

async function check(id) {
  const task = pending.get(id);
  if (!task) return;
  let item;
  try { [item] = await chrome.downloads.search({id}); } catch { return; }
  if (!item || item.state === 'in_progress') return;
  if (!pending.delete(id)) return;
  const {button, status, format, blobURL, audio} = task;
  if (blobURL) URL.revokeObjectURL(blobURL);
  const audioExport = blobURL && !task.videoOutput;
  const actual = savedFormat(item, format, audio);
  if (actual) {
    button.textContent = audioExport ? t('Audio saved','音频已保存') : t('Saved','已保存');
    if (blobURL || actual !== format) {
      status.hidden = false;
      status.textContent = (task.videoOutput ? t('Video saved as .','视频已保存为 .') : t('Audio saved as .', '音频已保存为 .')) + actual;
      status.className = 'status success';
    }
    button.classList.add('done');
  } else {
    button.disabled = false;
    button.textContent = audioExport ? t('Retry audio','重试音频') : t('Retry','重试');
    status.hidden = false;
    status.className = 'status';
    status.textContent = item.state === 'complete'
      ? t('Unexpected file type. Check Chrome Downloads before opening it.', '文件类型异常，请在 Chrome 下载记录中检查。')
      : t('Download interrupted. Play the media and scan again.', '下载中断，请播放后重新扫描。');
  }
  if (task.unlock) report(task.stage,actual?'success':'failed');
  task.unlock?.();
}
chrome.downloads.onChanged.addListener(({id}) => { if (pending.has(id)) check(id); });

// One export at a time keeps memory bounded. The popup owns the worker and URL.
let currentExport = null;

function exportAudio(clip, button, status) {
  if (currentExport) {
    if (currentExport.button === button) currentExport.cancel();
    return;
  }
  const otherButtons = document.querySelectorAll('button:not(:disabled)');
  for (const other of otherButtons) if (other !== button) other.disabled = true;
  const worker = new Worker('audio-worker.mjs', {type:'module'});
  button.textContent = t('Cancel','取消');
  status.hidden = false;
  status.className = 'status progress';
  const hint = t('Keep this popup open.', '请保持弹窗开启。');
  status.textContent = t('Reading video… ', '正在读取视频… ') + hint;
  let timer;
  function finish(reason) {
    clearTimeout(timer);
    worker.terminate();
    currentExport = null;
    for (const other of otherButtons) {
      if (other !== button && !other.classList.contains('done') &&
          ![...pending.values()].some(p => p.button === other)) other.disabled = false;
    }
    if (!reason) return;
    button.disabled = false;
    button.textContent = t('Audio only','仅音频');
    status.className = 'status';
    status.hidden = reason === 'cancel';
    status.textContent = ({
      silent:t('This file has no audio track.', '这个文件没有音轨。'),
      codec:t('Audio only supports AAC, Opus and Vorbis tracks.', '仅支持提取 AAC、Opus 和 Vorbis 音轨。'),
      large:t('Audio export requires a video of 256 MiB or less. You can still save the original.', '仅音频支持 256 MiB 以内的视频，仍可保存原文件。'),
      timeout:t('Audio export timed out. Try again.', '提取超时，请重试。')
    })[reason] || t('This file could not be read for audio export. Try saving the original.', '无法读取音轨。你仍可尝试保存原文件。');
  }
  currentExport = {button, cancel:() => finish('cancel')};
  const resetTimer = () => {
    clearTimeout(timer);
    timer = setTimeout(() => finish('timeout'), 90000);
  };
  resetTimer();
  worker.onerror = () => finish('unavailable');
  worker.onmessage = async ({data}) => {
    resetTimer();
    if (data.error) return finish(data.error);
    if (data.total) {
      const pct = data.size ? Math.min(100, Math.floor(100 * data.total / data.size))+'%' :
        (data.total / 1048576).toFixed(1)+' MiB';
      status.textContent = t('Reading ', '正在读取 ') + pct + ' · ' + hint;
      return;
    }
    if (data.processing) {
      status.textContent = t('Extracting audio… ', '正在提取音轨… ') + hint;
      return;
    }
    // Chrome can rewrite .m4a to .mp4 for audio/mp4 blobs. Preserve the explicit filename.
    const type = 'application/octet-stream';
    const blobURL = URL.createObjectURL(new Blob([data.data], {type}));
    const filename = fileName(clip.name, data.format);
    button.disabled = true;
    button.textContent = t('Saving…','保存中');
    clearTimeout(timer);
    worker.terminate();
    try {
      const id = await chrome.downloads.download({url:blobURL, filename, conflictAction:'uniquify'});
      pending.set(id,{button, status, format:data.format, blobURL});
      status.textContent = t('Saving audio… ', '正在保存音频… ') + hint;
      finish();
      await check(id);
    } catch {
      URL.revokeObjectURL(blobURL);
      finish('unavailable');
    }
  };
  worker.postMessage({url:clip.url});
}

function clipRow(clip) {
  const row = $('#row').content.firstElementChild.cloneNode(true);
  const get = s => row.querySelector(s);
  const button = get('.save');
  const status = get('.status');
  if (clip.playing) {
    row.classList.add('active');
    get('.playing').hidden = false;
    get('.playing span').textContent = t('Now playing', '正在播放');
  }
  get('h2').textContent = clip.name;
  get('h2').title = clip.name + ' · ' + new URL(clip.url).hostname;
  const meta = [clip.format.toUpperCase()];
  if (clip.height) meta.push(clip.height + 'p');
  if (clip.duration) meta.push(stamp(clip.duration));
  get('.meta').textContent = meta.join(' · ');
  if (clip.audio) {
    row.classList.add('audio');
    get('.preview').textContent = t('Audio','音频');
  } else {
    const extract = get('.extract');
    extract.hidden = false;
    extract.textContent = t('Audio only','仅音频');
    extract.title = t('Export an audio track from videos up to 256 MiB. Keep the popup open.', '从不超过 256 MiB 的视频中提取音轨，请保持弹窗开启。');
    extract.addEventListener('click', () => exportAudio(clip, extract, status));
  }
  if (clip.preview) {
    const img = new Image();
    img.src = clip.preview;
    img.alt = '';
    get('.preview').append(img);
  } else if (!clip.audio) get('.preview').textContent = clip.format.toUpperCase();
  button.textContent = clip.audio ? t('Save audio','保存音频') : t('Save','保存');
  button.title = fileName(clip.name,clip.format);
  button.addEventListener('click', async () => {
    button.disabled = true;
    status.hidden = true;
    status.className = 'status';
    button.textContent = t('Saving…','下载中');
    const filename = fileName(clip.name,clip.format);
    try {
      const id = await chrome.downloads.download({url:clip.url, filename, conflictAction:'uniquify'});
      pending.set(id,{button, status, format:clip.format, audio:clip.audio});
      await check(id);
    } catch {
      button.disabled = false;
      button.textContent = t('Retry','重试');
      status.textContent = t('Chrome could not start this download. Play the media and scan again.', '无法开始下载，请播放后重新扫描。');
      status.hidden = false;
    }
  });
  return row;
}

function siteRow(clip) {
  const row = $('#row').content.firstElementChild.cloneNode(true);
  const get = q => row.querySelector(q);
  row.classList.add('site');
  if (clip.playing) {
    row.classList.add('active');
    get('.playing').hidden = false;
    get('.playing span').textContent = t('Now playing','正在播放');
  }
  get('h2').textContent = get('h2').title = clip.name;
  const save = get('.save'), extract = get('.extract'), status = get('.status');
  const select = document.createElement('select');
  select.setAttribute('aria-label', t('Video quality','视频清晰度'));
  for (const choice of clip.choices) {
    const label = [choice.height ? choice.height+'p' : '', choice.format.toUpperCase()].filter(Boolean).join(' · ');
    select.add(new Option(label));
  }
  if (clip.choices.length>1) get('.label').append(select);
  extract.hidden = false;
  function update() {
    const choice = clip.choices[select.selectedIndex];
    get('.preview').textContent = choice.height ? choice.height+'p' : choice.format.toUpperCase();
    get('.meta').textContent = [choice.mode==='pair' ? t('Merge to MP4','合并为 MP4') : choice.format.toUpperCase(),
      clip.duration ? stamp(clip.duration) : ''].filter(Boolean).join(' · ');
    save.textContent = t('Save','保存');
    extract.textContent = t('Audio only','仅音频');
    save.title = fileName(clip.name,choice.format);
    for (const b of [save,extract]) { b.disabled = false; b.classList.remove('done'); }
    status.hidden = true;
  }
  update();
  select.addEventListener('change',update);
  async function download(button,audioOnly) {
    if (currentExport) {
      if (currentExport.button===button) currentExport.cancel();
      return;
    }
    const signalController = new AbortController();
    currentExport = {button,cancel:()=>signalController.abort()};
    const controls = [select,$('#refresh'),audioOnly?save:extract,...document.querySelectorAll('#record button, #record input')].filter(el=>!el.disabled);
    for (const el of controls) el.disabled=true;
    button.textContent = t('Cancel','取消');
    status.hidden = false;
    status.className = 'status progress';
    const progress = (stage,n,size) => {
      const label = {start:t('Checking current video','核对当前视频'),video:t('Reading video','读取视频'),
        audio:t('Reading audio','读取音频'),merge:t('Merging tracks','合并音视频'),
        check:t('Checking file','校验文件'),save:t('Saving','保存中')}[stage];
      const count = !n ? '' : size ? ' '+Math.min(100,Math.floor(100*n/size))+'%' : ' '+(n/1048576).toFixed(1)+' MiB';
      status.textContent = label + count + t(' · Keep this popup open.',' · 请保持弹窗开启。');
    };
    progress('start');
    let blobURL;
    try {
      const selection = {...clip,...clip.choices[select.selectedIndex]};
      const file = await siteFile(selection,audioOnly,signalController.signal,progress);
      progress('save');
      button.disabled=true;
      button.textContent=t('Saving…','保存中');
      blobURL = URL.createObjectURL(new Blob([file.blob],{type:'application/octet-stream'}));
      const id = await chrome.downloads.download({url:blobURL,filename:fileName(clip.name,file.format),conflictAction:'uniquify'});
      pending.set(id,{button,status,format:file.format,blobURL,stage:audioOnly?'audio':'video',videoOutput:!audioOnly,unlock:()=> {
        currentExport=null;
        for (const el of controls) el.disabled=false;
      }});
      await check(id);
    } catch (e) {
      report(audioOnly?'audio':'video',e.message);
      if (blobURL) URL.revokeObjectURL(blobURL);
      for (const el of controls) el.disabled=false;
      currentExport=null;
      button.disabled=false;
      button.textContent=audioOnly?t('Audio only','仅音频'):t('Save','保存');
      status.className='status';
      status.hidden=e.message==='cancel';
      status.textContent=({
        changed:t('This video or quality changed. Scan again.', '视频或清晰度已切换，请重新扫描。'),
        large:t('Over 256 MiB. Try a lower quality or audio only.', '超过 256 MiB，请选较低清晰度或仅音频。'),
        incomplete:t('Track lengths do not match. Nothing saved.', '音视频时长不匹配或内容不完整，未保存。'),
        missingTrack:t('A required track is missing. Nothing saved.', '缺少所需音轨或视频轨，未保存。'),
        denied:t('The media host denied this request. Check availability on the original page.', '媒体服务器拒绝了请求，请在原网页确认是否允许下载。'),
        partial:t('The server only returned part of the file. Nothing saved.', '服务器仅返回部分文件，未保存。'),
        response:t('The site did not return a readable video or audio file.', '网站返回了网页或其他内容，未保存。'),
        invalid:t('The response is not a readable video or audio file.', '网站返回的内容无法读取为音视频文件。'),
        codec:t('Unsupported codec. Try another quality.', '不支持此编码，请尝试其他清晰度。'),
        timeout:t('Timed out. Play the video and scan again.', '读取超时，请播放视频并重新扫描。')
      })[e.message] || t('The site did not return a readable file. Play the video and scan again or use the site’s download option.', '网站未提供可读取的文件。请播放后重新扫描，或使用网站自带的下载功能。');
    }
  }
  save.addEventListener('click',()=>download(save,false));
  extract.addEventListener('click',()=>download(extract,true));
  return row;
}

function recordControls(record) {
  const section=$('#record');
  section.hidden=false;
  section.replaceChildren();
  const hint=document.createElement('p');
  hint.textContent=t('Record from now to pause, seek or end. WebM with sound, up to 248 MiB. Keep this popup open.',
    '从当前位置实时录制，到暂停、跳转或播放结束时保存。带声音的 WebM，约 248 MiB 上限。请保持弹窗开启。');
  const label=document.createElement('label');
  const consent=document.createElement('input');
  consent.type='checkbox';
  label.append(consent,t('I have permission to record this video.','我有权录制此视频。'));
  const controls=document.createElement('div');
  const button=document.createElement('button'),cancel=document.createElement('button');
  const start=t('Record playback','录制当前播放');
  button.textContent=start;
  button.disabled=true;
  button.className='start';
  cancel.textContent=t('Discard','放弃');
  cancel.hidden=true;
  const status=document.createElement('p');
  status.setAttribute('role','status');
  status.hidden=true;
  controls.append(button,cancel);
  section.append(hint,label,controls,status);
  consent.onchange=()=>{button.disabled=!consent.checked;};
  let stop;
  button.onclick=async()=>{
    if (stop) {stop();stop=null;button.disabled=true;return;}
    if (currentExport || !consent.checked) return;
    const controller=new AbortController();
    const others=[...document.querySelectorAll('button:enabled,select:enabled,input:enabled')].filter(el=>el!==cancel);
    for (const el of others) el.disabled=true;
    const unlock=()=>{
      currentExport=null;
      cancel.hidden=true;
      stop=null;
      for (const el of others) el.disabled=false;
      if(button.classList.contains('done'))button.disabled=true;
      else button.textContent=start;
    };
    currentExport={button,cancel:()=>controller.abort()};
    cancel.onclick=currentExport.cancel;
    cancel.hidden=false;
    status.className='status progress';
    status.hidden=false;
    status.textContent=t('Checking player…','正在核对播放器…');
    let blobURL;
    try {
      const file=await recordFile(record,controller.signal,(elapsed,n,finish)=>{
        stop=finish;
        button.textContent=t('Stop & save','停止并保存');
        button.disabled=elapsed<1;
        status.textContent=t('Recording ','录制中 ')+stamp(elapsed)+' · '+(n/1048576).toFixed(1)+' MiB';
      },()=>{
        button.disabled=true;
        stop=null;
        status.textContent=t('Checking recording…','正在校验录制文件…');
      });
      cancel.hidden=true;
      blobURL=URL.createObjectURL(new Blob([file.blob],{type:'application/octet-stream'}));
      const filename=fileName(Array.from(record.name).slice(0,48).join('')+' - recording',file.format);
      const id=await chrome.downloads.download({url:blobURL,filename,conflictAction:'uniquify'});
      pending.set(id,{button,status,format:file.format,blobURL,stage:'record',videoOutput:true,unlock});
      await check(id);
    } catch (e) {
      if (blobURL) URL.revokeObjectURL(blobURL);
      report('record',e.message);
      unlock();
      status.hidden=e.message==='cancel';
      status.className='status';
      status.textContent=e.message==='changed'?t('Player changed. Play and scan again.','播放器已变化。请播放并重新扫描。'):
        t('Chrome could not record both video and audio here. No file saved.', 'Chrome 无法在此完整录制画面和声音，未保存文件。');
    }
  };
}

function showSite(result) {
  const {provider,clip,reason,detail}=result;
  diagnostics.hidden=false;
  testContext='Lite '+chrome.runtime.getManifest().version_name+' · '+provider+' · '+(clip?.choices.length||0)+
    ' formats · rec '+(result.record?'yes':'no');
  report('scan',clip?.mode||reason);
  if (result.record) recordControls(result.record);
  $('#title').textContent=({Douyin:t('Douyin','抖音'),Bilibili:t('Bilibili','哔哩哔哩')})[provider] || provider;
  const note=$('#note');
  note.hidden=false;
  if (clip) {
    $('main').append(siteRow(clip));
    note.textContent=t('Up to 256 MiB per task. Keep this popup open until saved.', '每次最多读取 256 MiB。保存完成前请保持弹窗开启。');
    return;
  }
  note.textContent=({
    verify:t('Complete the site’s verification yourself and scan again.', '请先在网站完成验证，再重新扫描。'),
    changed:t('The player and page do not match. Play the current video, then scan again.', '页面和播放器信息不一致。请播放当前视频后重新扫描。'),
    restricted:t('This player is restricted or showing an ad. Use the site’s own download options.', '当前为受限播放器或广告，请使用网站提供的下载选项。'),
    open:t('Open a specific video and play it. Lite won’t guess which recommendation to save.', '请打开具体视频并播放，避免误存首页推荐。'),
    detail:t('Open the current video and click the extension there.', '请进入当前视频详情页，再点击插件。'),
    studio:t('No readable file link was found for this page.', '本页没有可直接读取的完整文件地址。')
  })[reason] || t('No supported download found. Check that the video plays and that downloads are enabled.', '未找到可保存的媒体。请确认视频可以播放，且已允许下载。');
  if (detail) {
    $('#detail').href=detail;
    $('#detail').textContent=t('Open current video ↗','打开当前视频 ↗');
    $('#detail').hidden=false;
  }
}

async function scan() {
  const note = $('#note');
  const title = $('#title');
  $('#refresh').disabled = true;
  title.textContent = t('Looking for media…','正在查找音视频…');
  $('main').replaceChildren();

  note.hidden = true;
  $('#youtube').hidden = true;
  $('#detail').hidden = true;
  $('#record').hidden = true;
  diagnostics.hidden=true;
  diagnostics.open=false;
  testContext='';
  try {
    const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
    if (!tab?.id || !/^https?:\/\//.test(tab.url || '')) throw new Error('Unavailable page');
    const site = identifySite(tab.url);
    if (site) {
      const result = await getPlatform(tab);
      showSite(result);
      if (site.provider!=='YouTube' || result.clip) return;
    }
    if (isYouTubePage(tab.url)) {
      title.textContent = 'YouTube';
      $('#studioTitle').textContent = t('Download your own uploads for free', '免费下载自己上传的视频');
      $('#studioText').textContent = t('In YouTube Studio, open Content. Find your video and choose ⋮ → Download. Availability depends on your video and account.', '在 YouTube 工作室中打开“内容”，找到你的视频，点击 ⋮ → 下载。能否下载取决于视频及账号状态。');
      $('#studio').textContent = t('Open YouTube Studio ↗', '打开 YouTube 工作室 ↗');
      $('#fullText').textContent = t('The separate Mac edition can try authorized YouTube downloads. Sign-in may be required and some videos will not work.', '独立 Mac 完整版可尝试下载获得授权的 YouTube 视频，可能需要登录，部分视频无法下载。');
      $('#full').textContent = t('Free Mac edition · Apple Silicon, macOS 26+ ↗', '免费 Mac 完整版 · Apple Silicon，macOS 26+ ↗');
      $('#youtube').hidden = false;
      return;
    }
    const [{result}] = await chrome.scripting.executeScript({target:{tabId:tab.id},func:scanPage});
    const {clips,unsupported,skippedFrames,limited} = result;
    const n = clips.length;
    const audioCount = clips.filter(clip => clip.audio).length;
    const videoCount = n - audioCount;
    const counts = [];
    if (videoCount) counts.push(t(videoCount + (videoCount === 1 ? ' video' : ' videos'), videoCount + ' 个视频'));
    if (audioCount) counts.push(t(audioCount + (audioCount === 1 ? ' audio file' : ' audio files'), audioCount + ' 个音频'));
    title.textContent = n ? counts.join(' · ') : t('No direct media found','未找到音视频直链');
    for (const clip of clips) $('main').append(clipRow(clip));
    const notes = [];
    if (!n) notes.push(t('Play a video or audio file and scan again. Lite needs a direct media link.', '请播放音频或视频后重新扫描。Lite 需要可用的文件直链。'));
    if (unsupported) notes.push(t('Some players use streams or protected media. Lite skips these.', '已跳过流媒体、受保护或无法识别的视频。'));
    if (!n && skippedFrames) notes.push(t('For an embedded player, try its original page.', '若为嵌入播放器，请尝试打开视频原页面。'));
    if (limited) notes.push(t('Showing a limited selection on this page.', '此页仅显示部分结果。'));
    note.textContent = notes.join(' ');
    note.hidden = !notes.length;
  } catch {
    title.textContent = t('Cannot scan this page','无法扫描此页面');
    note.textContent = t('Open an ordinary HTTP or HTTPS page, then click the extension icon again.', '请打开普通 HTTP 或 HTTPS 网页，再次点击扩展图标。');
    note.hidden = false;
  } finally { $('#refresh').disabled = false; }
}
$('#refresh').addEventListener('click', scan);
scan();
