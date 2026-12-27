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
  const actual = savedFormat(item, format, audio);
  if (actual) {
    button.textContent = blobURL ? t('Audio saved','音频已保存') : t('Saved','已保存');
    if (blobURL || actual !== format) {
      status.hidden = false;
      status.textContent = t('Audio saved as .', '音频已保存为 .') + actual;
      status.className = 'status success';
    }
    button.classList.add('done');
  } else {
    button.disabled = false;
    button.textContent = blobURL ? t('Retry audio','重试音频') : t('Retry','重试');
    status.hidden = false;
    status.className = 'status';
    status.textContent = item.state === 'complete'
      ? t('Unexpected file type. Check Chrome Downloads before opening it.', '文件类型异常，请在 Chrome 下载记录中检查。')
      : t('Download interrupted. Play the media and scan again.', '下载中断，请播放后重新扫描。');
  }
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

async function scan() {
  const note = $('#note');
  const title = $('#title');
  $('#refresh').disabled = true;
  title.textContent = t('Looking for media…','正在查找音视频…');
  $('main').replaceChildren();

  note.hidden = true;
  $('#youtube').hidden = true;
  try {
    const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
    if (!tab?.id || !/^https?:\/\//.test(tab.url || '')) throw new Error('Unavailable page');
    if (isYouTubePage(tab.url)) {
      title.textContent = 'YouTube';
      $('#studioTitle').textContent = t('Download your own uploads for free', '免费下载自己上传的视频');
      $('#studioText').textContent = t('In YouTube Studio, open Content. Find your video and choose ⋮ → Download. Availability depends on your video and account.', '在 YouTube 工作室中打开“内容”，找到你的视频，点击 ⋮ → 下载。能否下载取决于视频及账号状态。');
      $('#studio').textContent = t('Open YouTube Studio ↗', '打开 YouTube 工作室 ↗');
      $('#fullText').textContent = t('Lite links to Studio. The separate Mac edition can try authorized YouTube downloads. Sign-in may be required and some videos will not work.', 'Lite 提供工作室入口。独立 Mac 完整版可尝试下载获得授权的 YouTube 视频，可能需要登录，部分视频无法下载。');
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
