'use strict';

// Scope every lookup to the current URL. Never pass page objects or arbitrary
// script text through to a network request.
function identifySite(raw) {
  let u;
  try { u = new URL(raw); } catch { return null; }
  if (u.protocol !== 'https:' || u.username || u.password || u.port) return null;
  const on = suffix => u.hostname === suffix || u.hostname.endsWith('.'+suffix);
  const path = u.pathname;
  let provider, id = '', part = 1;
  if (on('bilibili.com')) {
    provider = 'Bilibili';
    id = path.match(/^\/(?:[a-z]{2}(?:-[a-z]{2})?\/)?video\/(BV[0-9A-Za-z]+|av\d+)(?:\/|$)/i)?.[1] || '';
    part = Number(u.searchParams.get('p') || 1);
    if (!Number.isSafeInteger(part) || part < 1) part = 0;
  } else if (on('douyin.com')) {
    provider = 'Douyin';
    id = u.searchParams.get('modal_id') || path.match(/^\/video\/(\d+)(?:\/|$)/)?.[1] || '';
    if (!/^\d+$/.test(id)) id = '';
  } else if (on('tiktok.com')) {
    provider = 'TikTok';
    id = path.match(/\/(?:video|embed(?:\/v2)?)\/(\d+)(?:\/|$)/)?.[1] || '';
  } else if (on('youtube.com') || on('youtube-nocookie.com') || on('youtu.be')) {
    provider = 'YouTube';
    const key = on('youtu.be') ? path.slice(1).split('/')[0] :
      path === '/watch' ? u.searchParams.get('v') : path.match(/^\/(?:embed|shorts|live)\/([\w-]+)/)?.[1];
    if (/^[A-Za-z0-9_-]{11}$/.test(key || '')) id = key;
  } else return null;
  return {provider,id,part};
}

const mediaDomains = {
  Bilibili: ['bilivideo.com','bilivideo.cn','bilibili.com','biliapi.net','akamaized.net'],
  TikTok: ['tiktok.com','tiktokcdn.com','tiktokcdn-us.com','tiktokcdn-eu.com','tiktokv.com','tiktokv.us'],
  Douyin: ['douyin.com','douyinvod.com','douyinpic.com','douyinstatic.com','aweme.snssdk.com','bytevod.com','bytedance.com'],
  YouTube: ['googlevideo.com']
};

function safeMediaUrl(value, provider) {
  if (typeof value !== 'string' || !value || value.length > 16000) return '';
  try {
    const u = new URL(value.startsWith('//') ? 'https:'+value : value);
    if (u.protocol !== 'https:' || u.port || u.username || u.password || !mediaDomains[provider]?.some(
      d => u.hostname === d || u.hostname.endsWith('.'+d))) return '';
    if (/\.(?:m3u8?|mpd|ts|html?|json|js|jpg|png|webp|gif|svg|exe|zip)$/i.test(u.pathname)) return '';
    if (provider === 'YouTube' && (u.pathname !== '/videoplayback' || u.searchParams.has('range'))) return '';
    u.hash = '';
    return u.href;
  } catch { return ''; }
}

// Serialized by chrome.scripting. Read already-exposed player/creator metadata
// only on demand. No network calls, request interception, tokens from storage,
// evaluation of inline scripts or interactions with sign-in controls.
function platformSnapshot(site) {
  const provider = site.provider;
  const short = provider === 'Douyin' || provider === 'TikTok';
  const text = (x,n=240) => typeof x === 'string' ? x.slice(0,n) : '';
  const list = x => Array.isArray(x) ? x.slice(0,48) : [];
  const url = x => text(x,16000);
  const urls = x => (typeof x === 'string' ? [x] :
    list(x?.urlList || x?.url_list || x?.UrlList || x)).slice(0,4).map(url).filter(Boolean);
  const area = el => {
    const r = el.getBoundingClientRect();
    return Math.max(0,Math.min(innerHeight,r.bottom)-Math.max(0,r.top)) *
           Math.max(0,Math.min(innerWidth,r.right)-Math.max(0,r.left));
  };
  const players = [...document.querySelectorAll('video')].map((v,index) => ({
    v, index, area:area(v), playing:!v.paused && !v.ended && v.readyState >= 2
  })).filter(p=>p.area>0).sort((a,b)=>Number(b.playing)-Number(a.playing) || b.area-a.area);
  const first = players[0], v = first?.v;
  const result = {href:location.href, name:text(document.title), playing:!!first?.playing,
    duration:Number.isFinite(v?.duration)?v.duration:0, height:v?.videoHeight || 0};
  if (v?.mediaKeys || v?.srcObject || v?.controlsList?.contains('nodownload') ||
      document.querySelector('#movie_player.ad-showing')) return {...result,reason:'restricted'};
  const player = first?.playing && !players[1]?.playing && result.duration>0 &&
    typeof v.captureStream==='function' && v.currentSrc && v.videoWidth && v.videoHeight ?
    {index:first.index,src:url(v.currentSrc)} : null;
  let permalink='';
  const linkId = link => {
    try {
      const u = new URL(link, location.href);
      if (provider==='Bilibili' && /(^|\.)bilibili\.com$/.test(u.hostname))
        return u.pathname.match(/^\/(?:[a-z]{2}(?:-[a-z]{2})?\/)?video\/(BV[0-9a-z]+|av\d+)(?:\/|$)/i)?.[1] || '';
      if (short && u.hostname.split('.').slice(-2).join('.') === provider.toLowerCase()+'.com') {
        if (provider==='TikTok' && /^\/@[\w.-]+\/video\/\d+\/?$/.test(u.pathname)) permalink=u.pathname;
        return u.searchParams.get('modal_id') || u.pathname.match(/\/video\/(\d+)/)?.[1] || '';
      }
    } catch {}
    return '';
  };
  let localId = '', tile;
  if (document.querySelector('#captcha_container,#verify-bar-box,#captcha-verify-image,#challenge-form,[id^="captcha-verify-"]'))
    return {...result,reason:'verify'};
  if (short || (provider==='Bilibili' && !site.id)) {
    for (let el=v, depth=0;el && depth<7 && el!==document.body;el=el.parentElement,depth++) {
      if (el.querySelectorAll('video').length>1) break;
      if (short) tile=el;
      const raw = el.getAttribute('data-e2e-aweme-id') || el.getAttribute('data-aweme-id') || el.getAttribute('data-item-id') || el.getAttribute('data-video-id');
      if (short && /^\d{8,}$/.test(raw || '')) { localId=raw; break; }
      const keys = new Set([el.closest('a[href]')?.href,...[...el.querySelectorAll('a[href]')].slice(0,15).map(a=>a.href)]
        .filter(Boolean).map(linkId).filter(Boolean));
      if (keys.size===1) { localId = [...keys][0]; break; }
      if (keys.size>1) break;
    }
  }
  if (short && site.id && localId && site.id!==localId) return {...result,reason:'changed'};
  const key = site.id || (first?.playing && localId) || '';
  result.id = key;
  if (provider==='Bilibili') {
    if (!site.id) return {...result,reason:key?'detail':'open'};
    const init = window.__INITIAL_STATE__ || {}, meta = init.videoData || {};
    const bv = String(meta.bvid || init.bvid || ''), aid = String(meta.aid || init.aid || '');
    const part = list(meta.pages).find(row=>Number(row.page)===site.part) || meta.pages?.[site.part-1];
    const expected = String(part?.cid || init.cid || meta.cid || '');
    const raw = window.__playinfo__;
    const body = raw?.data || raw?.result || raw;
    if (!body) return {...result,reason:'missing'};
    if ((/^BV/i.test(key) ? bv!==key : 'av'+aid!==key) || !site.part ||
        (meta.pages?.length && !part) || (body.cid && expected && String(body.cid)!==expected) ||
        (body.bvid && body.bvid!==bv) || (part?.cid && init.cid && String(init.cid)!==String(part.cid)))
      return {...result,reason:'changed'};
    if (body.is_drm || body.drm_tech_type || body.drm || body.is_preview || body.need_pay ||
        body.has_paid===false && body.pay_type>0) return {...result,reason:'restricted'};
    const dash = body.dash || {}, tracks = entries => list(entries).filter(r=>!r.drm && !r.drm_info).map(r=>({
      urls:[...urls(r.baseUrl || r.base_url || r.url),...urls(r.backupUrl || r.backup_url)],
      height:Number(r.height)||0, rate:Number(r.bandwidth)||0, codec:text(r.codecs,80),
      mime:text(r.mimeType || r.mime_type,60)
    }));
    const duration = Number(dash.duration || body.timelength/1000 || result.duration) || 0;
    if (duration && result.duration && Math.abs(duration-result.duration)>Math.max(4,duration*.02)) return {...result,reason:'changed'};
    if (part?.duration && duration && Math.abs(duration-part.duration)>Math.max(4,duration*.02)) return {...result,reason:'changed'};
    const single = list(body.durl);
    return {...result, player, duration, cid:expected, bound:!!body.cid, name:text(meta.title || result.name)+
      (meta.pages?.length>1?' - P'+site.part+' '+text(part?.part,70):''),
      video:tracks(dash.video), audio:tracks(dash.audio), direct:single.length===1 ? tracks(single) : []};
  }
  if (provider==='YouTube') {
    if (!site.id || location.hostname==='studio.youtube.com') return {...result,reason:'studio'};
    const movie = document.querySelector('#movie_player');
    let live;
    try { live = movie?.getPlayerResponse?.(); } catch {}
    const response = live || window.ytInitialPlayerResponse;
    const info = response?.videoDetails, data = response?.streamingData;
    if (!info || !data) return {...result,reason:'studio'};
    if (info.videoId!==key) return {...result,reason:'changed'};
    if (response.playabilityStatus?.status!=='OK' || info.isLive || info.isLiveContent && !info.lengthSeconds ||
        data.drmFamilies?.length || data.licenseInfos?.length) return {...result,reason:'restricted'};
    const tracks = entries => list(entries).filter(f=>f.url && !f.signatureCipher && !f.cipher &&
      !f.drmFamilies?.length && !f.drmTrackType && !f.targetDurationSec).map(f=>({
      urls:urls(f.url), mime:text(f.mimeType,160), codec:text(f.mimeType,160), rate:Number(f.bitrate)||0,
      height:Number(f.height)||0, languageDefault:!!f.audioTrack?.audioIsDefault
    }));
    const split = tracks(data.adaptiveFormats);
    return {...result,player:movie && !movie.contains(v || null) ? null : player,name:text(info.title || result.name),duration:Number(info.lengthSeconds)||result.duration,
      direct:tracks(data.formats),video:split.filter(r=>r.mime.startsWith('video/mp4')),
      audio:split.filter(r=>r.mime.startsWith('audio/mp4'))};
  }
  if (!short) return {...result,reason:'open'};
  if (!key) return {...result,reason:'open'};
  // Match the selected post, never the first item of the feed.
  let post;
  const search = value => {
    const stack = [value];
    for(let count=0;count<6000 && stack.length;count++) {
      const entry = stack.pop();
      if (!entry || typeof entry!=='object') continue;
      const id = String(entry.aweme_id || entry.awemeId || entry.id || '');
      if (entry.video && id===key) return entry;
      for (const sub of Object.values(entry).slice(0,120))
        if (sub && typeof sub==='object' && stack.length<7000) stack.push(sub);
    }
  };
  for (const id of ['__UNIVERSAL_DATA_FOR_REHYDRATION__','SIGI_STATE','RENDER_DATA','__NEXT_DATA__']) {
    const json = document.getElementById(id)?.textContent;
    if (!json || json.length>6000000) continue;
    try { post=search(JSON.parse(json.trim().startsWith('%')?decodeURIComponent(json):json)); } catch {}
    if (post) break;
  }
  if (!post && provider==='Douyin') {
    for (const data of [window._ROUTER_DATA,window.__INITIAL_STATE__,window.__NEXT_DATA__]) {
      if (data && (post=search(data))) break;
    }
    // Some detail pages carry ordinary JSON records in streamed page data.
    // Parse JSON only. Never execute the scripts containing those records.
    if (!post && Array.isArray(window.__pace_f)) {
      for (const row of window.__pace_f.slice(0,160)) {
        const str=row?.[1];
        if (typeof str!=='string' || str.length>4000000 || !str.includes(key)) continue;
        for (const line of str.split('\n',150)) {
          if (!line.includes(key)) continue;
          try {post=search(JSON.parse(line.replace(/^[\da-f]+:/i,'')));} catch {}
          if (post) break;
        }
        if (post) break;
      }
    }
  }
  const control = post?.video_control || post?.videoControl || {}, video = post?.video || {};
  if (post?.privateItem || post?.secret || post?.is_delete || post?.downloadOff || post?.isAd || post?.is_ads || post?.isProhibited ||
      [post?.allowDownload,post?.allow_download,control.allow_download,control.allowDownload,video.allowDownload,video.allow_download,post?.videoControl?.allowDownload,post?.itemControl?.allowDownload]
        .some(x=>x===false || x===0 || x==='0' || x==='false') || video.drm || video.is_drm)
    return {...result,reason:'restricted'};
  const original = urls(video.downloadAddr || video.download_addr);
  const scoped = v?.closest('article,[data-aweme-id],[data-item-id],[data-e2e="feed-video"],[data-e2e="feed-active-video"]') || tile;
  const links = scoped?.querySelectorAll('a[download][href]') || [];
  const download = links.length===1 && scoped.querySelectorAll('video').length===1 ? links[0].href : '';
  const enabled = scoped?.querySelector('button[data-e2e="video-download"],button[data-e2e="download-video"],button[data-e2e="browse-download"],button[aria-label="下载视频"],button[aria-label="Download video"]');
  if (enabled?.disabled || enabled?.getAttribute('aria-disabled')==='true') return {...result,reason:'restricted'};
  const allowed = !!enabled || [control.allow_download,control.allowDownload,post?.allowDownload,post?.allow_download,video.allowDownload]
    .some(value=>value===true || value===1 || value==='1');
  const activeSrc = first?.playing && (localId===key || (site.id && !players[1]?.playing)) ? v?.currentSrc || v?.src : '';
  const candidates = [...original,...urls(download)];
  if (allowed) candidates.push(...urls(activeSrc),...urls(video.playAddr || video.play_addr));
  if (!candidates.length && !allowed) return {...result,permalink,reason:!site.id?'detail':'missing'};
  return {...result,player:allowed || original.length || download ? player : null,name:text(post?.desc || v?.getAttribute('aria-label') || result.name),
    height:Number(video.height)||result.height, direct:[{urls:candidates,height:Number(video.height)||result.height}]};
}

function selectPlatform(site, raw) {
  const here = identifySite(raw?.href);
  if (!here || here.provider!==site.provider || here.id!==site.id || here.part!==site.part) return {reason:'changed'};
  const provider = site.provider, id = String(raw.id || '');
  const result = {provider, reason:raw.reason || 'missing'};
  if (raw.reason) {
    if (raw.reason==='detail') {
      if (provider==='Bilibili' && /^(BV[a-z0-9]+|av\d+)$/i.test(id)) result.detail='https://www.bilibili.com/video/'+id+'/';
      if (provider==='TikTok' && /^\/@[\w.-]+\/video\/\d+\/?$/.test(raw.permalink) &&
          raw.permalink.split('/')[3]===id) result.detail='https://www.tiktok.com'+raw.permalink;
      if (provider==='Douyin' && /^\d+$/.test(id)) result.detail='https://www.douyin.com/video/'+id;
    }
    return result;
  }
  if (!id || (site.id ? site.id!==id : !/^\d{8,}$/.test(id))) return {provider,reason:'changed'};
  const clean = items => (Array.isArray(items)?items:[]).slice(0,48).map(r => {
    const urls = [...new Set((Array.isArray(r?.urls)?r.urls:[]).slice(0,6)
      .map(v=>safeMediaUrl(v,provider)).filter(Boolean))];
    return {urls, height:Number(r?.height)||0, rate:Number(r?.rate)||0, codec:String(r?.codec||''),
      mime:String(r?.mime||''), languageDefault:!!r?.languageDefault};
  }).filter(r=>r.urls.length && !/mpegurl|dash\+xml/i.test(r.mime));
  const order = (a,b)=>b.height-a.height || Number(/avc1/.test(b.codec))-Number(/avc1/.test(a.codec)) || b.rate-a.rate;
  const direct = clean(raw.direct).filter(r=>provider!=='YouTube' || /^video\/(mp4|webm)/.test(r.mime))
    .filter(r=>provider!=='Bilibili' || /\.mp4$/i.test(new URL(r.urls[0]).pathname)).sort(order);
  const cid = String(raw.cid || '');
  function boundToPart(r) {
    if (provider!=='Bilibili') return true;
    const partId = url=>new URL(url).pathname.match(/\/(\d+)-\d+(?:-[^/]*)?\.m4s$/);
    const match=partId(r.urls[0]);
    if (match && cid && match[1]!==cid) return false;
    r.urls=r.urls.filter(url=>!partId(url) || !cid || partId(url)[1]===cid);
    return !!(raw.bound || (match && cid && match[1]===cid) || site.part===1);
  }
  const audio = clean(raw.audio).filter(boundToPart).filter(a=>!a.codec || /mp4a|aac|opus/i.test(a.codec))
    .sort((a,b)=>Number(b.languageDefault)-Number(a.languageDefault) || b.rate-a.rate)[0];
  const video = clean(raw.video).filter(boundToPart).filter(v=>!v.codec || /avc|h26[45]|hev1|hvc1|av01|vp09/i.test(v.codec)).sort(order);
  const picks = direct.map(r=>({...r, audioUrls:[]}));
  if (video.length && audio) {
    for (const r of video) {
      if (!picks.some(p=>p.height===r.height)) picks.push({...r,audioUrls:audio.urls});
    }
  }
  const pageKey=[provider,id,site.part,cid].join(':');
  const name=typeof raw.name==='string' && raw.name.trim()?raw.name.trim().slice(0,200):provider+' '+id;
  if (raw.playing && raw.player && Number.isSafeInteger(raw.player.index) && raw.player.index>=0 &&
      typeof raw.player.src==='string' && /^(https:|blob:https:)/.test(raw.player.src) && raw.player.src.length<=16000) {
    result.record={pageKey,name,href:raw.href,index:raw.player.index,src:raw.player.src};
  }
  if (!picks.length) {
    if (provider==='YouTube') result.reason='studio';
    if (provider==='Bilibili' && raw.video?.length && raw.audio?.length && (!video.length || !audio)) return {provider,reason:'changed'};
    return result;
  }
  const choices = picks.sort(order).map(r=>({
    url:r.urls[0], urls:r.urls, audioUrls:r.audioUrls,
    height:r.height || Number(raw.height)||0,
    format:/video\/webm/i.test(r.mime) ? 'webm':'mp4',
    mode:r.audioUrls.length?'pair':'direct'
  }));
  return {provider,record:result.record,clip:{
    provider, pageKey, name, playing:!!raw.playing,
    duration:Math.max(0,Number(raw.duration)||0), choices, ...choices[0]
  }};
}

async function getPlatform(tab) {
  const site = identifySite(tab.url);
  const [probe] = await chrome.scripting.executeScript({
    target:{tabId:tab.id}, world:'MAIN', func:platformSnapshot, args:[site]
  });
  const current = await chrome.tabs.get(tab.id);
  if (current.url!==tab.url || probe?.result?.href!==tab.url) return {provider:site.provider,reason:'changed'};
  const result = selectPlatform(site,probe.result);
  if (result.record) Object.assign(result.record,{tabId:tab.id,documentId:probe.documentId});
  if (result.clip) {
    result.clip.tabId = tab.id;
    result.clip.documentId = probe.documentId;
  }
  return result;
}

async function refreshChoice(clip) {
  const tab = await chrome.tabs.get(clip.tabId);
  if (!identifySite(tab.url)) throw Error('changed');
  const current = (await getPlatform(tab)).clip;
  if (!current || current.pageKey!==clip.pageKey || current.documentId!==clip.documentId) throw Error('changed');
  const choice = current.choices.find(x=>x.height===clip.height && x.mode===clip.mode && x.format===clip.format);
  if (!choice) throw Error('changed');
  return {...current,...choice};
}

if (typeof module!=='undefined') module.exports={identifySite,safeMediaUrl,platformSnapshot,selectPlatform};
