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

  const audioTypes = new Map([
    ['audio/mpeg','mp3'], ['audio/mp3','mp3'], ['audio/x-mp3','mp3'],
    ['audio/mp4','m4a'], ['audio/m4a','m4a'], ['audio/x-m4a','m4a'],
    ['audio/aac','aac'], ['audio/aacp','aac'], ['audio/x-aac','aac'],
    ['audio/ogg','ogg'], ['audio/opus','opus'], ['audio/webm','webm'],
    ['audio/wave','wav'], ['audio/wav','wav'], ['audio/x-wav','wav'],
    ['audio/flac','flac'], ['audio/x-flac','flac']
  ]);
  const extPattern = /\.(mp4|webm|mp3|m4a|aac|ogg|oga|opus|wav|flac)$/i;
  const blocked = new Set();

  function add(raw, node, player, mime) {
    if (!raw) return;
    let url;
    try { url = new URL(raw, node.baseURI); } catch { return; }
    if (!/^https?:$/.test(url.protocol) || url.username || url.password) {
      if (player) unsupported = true;
      return;
    }
    url.hash = '';
    if (blocked.has(url.href)) return;
    const type = (mime || '').split(';')[0].trim().toLowerCase();
    const ext = extPattern.exec(url.pathname)?.[1]?.toLowerCase();
    const format = ext || audioTypes.get(type) || (/^video\/(mp4|webm)$/.exec(type) || [])[1];
    if (!format || /\.(m3u8?|mpd|m4s|ts|pls)$/i.test(url.pathname) || /mpegurl|dash\+xml/.test(type)) {
      if (player) unsupported = true;
      return;
    }
    const audio = node.localName === 'audio' || type.startsWith('audio/') ||
      !['mp4', 'webm'].includes(format);
    const playing = !!player && !player.paused && !player.ended && player.readyState >= 2;
    const audible = playing && !player.muted && player.volume !== 0;
    const prev = found.get(url.href);
    const rank = (audible ? 4 : 0) + (playing ? 2 : 0) + (player ? 1 : 0);
    if (prev && prev.rank >= rank) return;
    if (!prev && found.size >= 60 && !playing) { limited = true; return; }
    let leaf = url.pathname.split('/').pop() || '';
    try { leaf = decodeURIComponent(leaf); } catch {}
    const fallback = audio ? 'Audio' : 'Video';
    const name = node.getAttribute('aria-label') || node.getAttribute('title') ||
      (!player && node.getAttribute('download')) || leaf.replace(extPattern, '') ||
      node.ownerDocument.title || fallback;
    found.set(url.href, {
      url: url.href, format, name: name.trim().slice(0, 200) || fallback,
      playing, rank, audio, duration: Number.isFinite(player?.duration) ? player.duration : 0,
      height: audio ? 0 : player?.videoHeight || 0,
      preview: !audio && player && (playing || found.size < 15) ? thumbnail(player) : ''
    });
  }

  function inspect(player) {
    const sources = [...player.querySelectorAll('source[src]')];
    const raw = player.currentSrc || player.src;
    if (player.mediaKeys || player.srcObject) {
      unsupported = true;
      for (const candidate of [raw, ...sources.map(s => s.src)]) {
        if (!candidate) continue;
        try {
          const url = new URL(candidate, player.baseURI);
          url.hash = '';
          blocked.add(url.href);
          found.delete(url.href);
        } catch {}
      }
      return;
    }
    if (raw) add(raw, player, player, sources.find(s => s.src === raw)?.type || player.getAttribute('type'));
    else for (const src of sources) add(src.src, player, player, src.type);
  }

  function visit(root) {
    if (!root || visited.has(root) || visited.size >= 80) return;
    visited.add(root);
    for (const player of root.querySelectorAll('video, audio')) {
      if (++count > 1500) { limited = true; break; }
      inspect(player);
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
  const clips = [...found.values()].sort((a,b) => b.rank - a.rank);
  return { clips: clips.slice(0,60), unsupported, skippedFrames, limited: limited || clips.length > 60 };
}

function fileName(label, format) {
  if (!['mp4','webm','mp3','m4a','aac','ogg','oga','opus','wav','flac'].includes(format)) throw new Error('Invalid format');
  let name = label.normalize('NFC').replace(/\.(mp4|webm|mp3|m4a|aac|ogg|oga|opus|wav|flac)$/i,'')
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

// Chrome may normalize extensions using the response MIME type. Only accept
// related container aliases for direct audio, never arbitrary renamed files.
function savedFormat(item, expected, audio) {
  const ext = /\.([a-z0-9]+)$/i.exec(item.filename || '')?.[1]?.toLowerCase();
  const type = (item.mime || '').split(';')[0].toLowerCase();
  if (item.state !== 'complete' || item.fileSize === 0 || !ext ||
      /^(text\/|application\/(json|xml|xhtml|.*mpegurl|dash\+xml))/i.test(type)) return '';
  if (ext === expected) return ext;
  if (audio && /^(video\/mp4|audio\/(mp4|x-m4a|m4a))$/.test(type) &&
      [expected,ext].every(x => ['mp4','m4a'].includes(x))) return ext;
  if (audio && /^(audio\/(ogg|opus)|video\/ogg|application\/ogg)$/.test(type) &&
      [expected,ext].every(x => ['ogg','oga','opus'].includes(x))) return ext;
  return '';
}

if (typeof module !== 'undefined') module.exports = {scanPage, fileName, isYouTubePage, savedFormat};
