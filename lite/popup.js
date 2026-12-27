'use strict';
const $ = q => document.querySelector(q);
const zh = chrome.i18n.getUILanguage().toLowerCase().startsWith('zh');
const t = (en, cn) => zh ? cn : en;
document.documentElement.lang = zh ? 'zh-CN' : 'en';
$('#rights').textContent = t('Only save videos you have rights to.', '仅保存你有权下载的视频。');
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
  const {button, status, format} = task;
  if (item.state === 'complete' && !/^(text\/|application\/(json|xml|xhtml|.*mpegurl|dash\+xml))/i.test(item.mime) &&
      item.fileSize !== 0 && item.filename.toLowerCase().endsWith('.'+format)) {
    button.textContent = t('Saved','已保存');
    button.classList.add('done');
  } else {
    button.disabled = false;
    button.textContent = t('Retry','重试');
    status.hidden = false;
    status.textContent = item.state === 'complete'
      ? t('Unexpected file type. Check Chrome Downloads before opening it.', '文件类型异常，请在 Chrome 下载记录中检查。')
      : t('Download interrupted. Play the clip and scan again.', '下载中断，请播放视频后重新扫描。');
  }
}
chrome.downloads.onChanged.addListener(({id}) => { if (pending.has(id)) check(id); });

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
  if (clip.preview) {
    const img = new Image();
    img.src = clip.preview;
    img.alt = '';
    get('.preview').append(img);
  } else get('.preview').textContent = clip.format.toUpperCase();
  button.textContent = t('Save','保存');
  button.title = fileName(clip.name,clip.format);
  button.addEventListener('click', async () => {
    button.disabled = true;
    status.hidden = true;
    button.textContent = t('Saving…','下载中');
    try {
      const id = await chrome.downloads.download({
        url: clip.url, filename: fileName(clip.name,clip.format), conflictAction:'uniquify'
      });
      pending.set(id,{button, status, format:clip.format});
      await check(id);
    } catch {
      button.disabled = false;
      button.textContent = t('Retry','重试');
      status.textContent = t('Chrome could not start this download. Play the clip and scan again.', '无法开始下载，请播放视频后重新扫描。');
      status.hidden = false;
    }
  });
  return row;
}

async function scan() {
  const note = $('#note');
  const title = $('#title');
  $('#refresh').disabled = true;
  title.textContent = t('Looking for clips…','正在查找视频…');
  $('main').replaceChildren();
  pending.clear();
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
    title.textContent = n ? t(n + (n === 1 ? ' clip found' : ' clips found'), '找到 ' + n + ' 个视频') : t('No direct video found','未找到视频直链');
    for (const clip of clips) $('main').append(clipRow(clip));
    const notes = [];
    if (!n) notes.push(t('Play a video, then scan again. Lite saves direct MP4 and WebM files only.', '请播放视频后重新扫描。Lite 仅保存 MP4 和 WebM 直链。'));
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
