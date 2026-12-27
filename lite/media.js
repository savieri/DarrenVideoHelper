'use strict';

// Chrome serializes this function into the isolated world of the active tab.
// Keep it self-contained. No network requests, cookies or page script access.
function scanPage() {
  const found = new Map();
  const visited = new Set();
  let limited = false;
  let unsupported = false;
  let skippedFrames = false;
  let count = 0;

  function thumbnail(video) {
    if (video.readyState < 2 || !video.videoWidth) return '';
    try {
      const canvas = document.createElement('canvas');
      canvas.width = 240;
      canvas.height = Math.max(1, Math.min(420, Math.round(240 * video.videoHeight / video.videoWidth)));
      canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL('image/jpeg', 0.85);
    } catch { return ''; } // Cross-origin video may be readable only by its player.
  }

  function add(raw, node, video, mime) {
    if (!raw) return;
    let url;
    try { url = new URL(raw, node.baseURI); } catch { return; }
    if (!/^https?:$/.test(url.protocol) || url.username || url.password) {
      if (video) unsupported = true;
      return;
    }
    url.hash = '';
    const ext = /\.(mp4|webm)$/i.exec(url.pathname)?.[1]?.toLowerCase();
    const type = (mime || '').split(';')[0].trim().toLowerCase();
    const format = ext || (/^video\/(mp4|webm)$/.exec(type) || [])[1];
    if (!format || /\.(m3u8|mpd|m4s|ts)$/i.test(url.pathname) || /mpegurl|dash\+xml/.test(type)) {
      if (video) unsupported = true;
      return;
    }
    const playing = !!video && !video.paused && !video.ended && video.readyState >= 2;
    const prev = found.get(url.href);
    if (prev && (prev.playing || (!playing && (prev.video || !video)))) return;
    if (!prev && found.size >= 60 && !playing) { limited = true; return; }
    let leaf = url.pathname.split('/').pop() || '';
    try { leaf = decodeURIComponent(leaf); } catch {}
    const name = node.getAttribute('aria-label') || node.getAttribute('title') ||
      (!video && node.getAttribute('download')) || leaf.replace(/\.(webm|mp4)$/i, '') ||
      node.ownerDocument.title || 'Video';
    found.set(url.href, {
      url: url.href, format, name: name.trim().slice(0, 200) || 'Video',
      playing, video: !!video, duration: Number.isFinite(video?.duration) ? video.duration : 0,
      height: video?.videoHeight || 0, preview: video && (playing || found.size < 15) ? thumbnail(video) : ''
    });
  }

  function visit(root) {
    if (!root || visited.has(root) || visited.size >= 80) return;
    visited.add(root);
    for (const video of root.querySelectorAll('video')) {
      if (++count > 1500) { limited = true; break; }
      if (video.mediaKeys || video.srcObject) { unsupported = true; continue; }
      const sources = [...video.querySelectorAll('source[src]')];
      const raw = video.currentSrc || video.src;
      if (raw) add(raw, video, video, sources.find(s => s.src === raw)?.type);
      else for (const src of sources) add(src.src, video, video, src.type);
    }
    for (const frame of root.querySelectorAll('iframe,frame')) {
      try {
        if (frame.contentDocument) visit(frame.contentDocument);
        else skippedFrames = true;
      } catch { skippedFrames = true; }
    }
    for (const node of root.querySelectorAll('*')) {
      if (node.shadowRoot) visit(node.shadowRoot);
    }
    for (const a of root.querySelectorAll('a[href]')) {
      if (++count > 5000) { limited = true; break; }
      if (a.getAttribute('href')) add(a.href, a, null, a.type);
    }
  }
  visit(document);
  const clips = [...found.values()].sort((a,b) => Number(b.playing) - Number(a.playing) || Number(b.video) - Number(a.video));
  return { clips: clips.slice(0,60), unsupported, skippedFrames, limited: limited || clips.length > 60 };
}

function fileName(label, format) {
  if (!['mp4', 'webm'].includes(format)) throw new Error('Invalid format');
  let name = label.normalize('NFC').replace(/\.(mp4|webm)$/i,'')
    .replace(/[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g,' ')
    .replace(/\s+/g,' ').replace(/^[. ]+|[. ]+$/g,'');
  name = Array.from(name).slice(0,60).join('').replace(/[. ]+$/g,'') || 'Video';
  if (/^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name)) name = '_' + name;
  return name + '.' + format;
}

function isYouTubePage(raw) {
  try {
    const {protocol, hostname} = new URL(raw);
    return /^https?:$/.test(protocol) && /(^|\.)(youtube\.com|youtube-nocookie\.com|youtu\.be)$/i.test(hostname);
  } catch { return false; }
}

if (typeof module !== 'undefined') module.exports = {scanPage, fileName, isYouTubePage};
