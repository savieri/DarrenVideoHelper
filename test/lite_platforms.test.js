const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync,spawnSync } = require('node:child_process');
const { identifySite, safeMediaUrl, platformSnapshot, selectPlatform } = require('../lite/platforms.js');
const bili='https://www.bilibili.com/en/video/BV123abc/?p=2';
const yt='https://www.youtube.com/shorts/abcdef12345';
const dy='https://www.douyin.com/?modal_id=9876543210123456789';
const tt='https://www.tiktok.com/@sample/video/9876543210123456789';

function inspect(href,globals={},scripts={},videos=[]) {
  const names=['location','window','document','innerHeight','innerWidth'];
  const saved=names.map(k=>Object.getOwnPropertyDescriptor(globalThis,k));
  try {
    Object.assign(globalThis,{location:new URL(href),window:globals,innerHeight:600,innerWidth:800,
      document:{title:'Example',querySelector:()=>null,querySelectorAll:sel=>sel==='video'?videos:[],
        getElementById:id=>scripts[id]?{textContent:scripts[id]}:null}});
    const site=identifySite(href);
    return selectPlatform(site,platformSnapshot(site));
  } finally {
    names.forEach((k,i)=>saved[i]?Object.defineProperty(globalThis,k,saved[i]):delete globalThis[k]);
  }
}

test('exact site names, detail IDs, language prefixes and feed URLs',()=>{
  assert.deepEqual(identifySite(bili),{provider:'Bilibili',id:'BV123abc',part:2});
  assert.equal(identifySite('https://www.bilibili.com/?spm_id_from=333.788.selfDef.errorpage').id,'');
  assert.equal(identifySite('https://www.douyin.com/video/9876543210123456789').id,identifySite(dy).id);
  assert.equal(identifySite('https://youtu.be/abcdef12345').id,identifySite(yt).id);
  for (const u of ['https://tiktok.com.example.org/', 'https://youtube.com@example.com/', 'http://www.bilibili.com/video/BV123','https://example.com/douyin.com/']) assert.equal(identifySite(u),null);
  for(const u of ['https://tiktok.com.evil.test/movie.mp4','https://a@www.tiktok.com/clip','https://tiktok.com:8000/video','https://tiktok.com/video.m3u8','blob:https://www.tiktok.com/1']) assert.equal(safeMediaUrl(u,'TikTok'),'');
  assert.equal(safeMediaUrl('https://r.googlevideo.com/videoplayback?range=10-30','YouTube'),'');
  assert.equal(safeMediaUrl('https://a.bilivideo.com/2.m4s?x=%2F#t=1','Bilibili'),'https://a.bilivideo.com/2.m4s?x=%2F');
});

function biliPage() {
  const source=(height,id,codecs,rate)=>({height,baseUrl:'https://a.bilivideo.com/c/42-1-'+id+'.m4s',
    backupUrl:['https://backup.bilivideo.cn/c/42-1-'+id+'.m4s'],codecs,bandwidth:rate});
  return {__INITIAL_STATE__:{cid:42,videoData:{bvid:'BV123abc',title:'Demo',pages:[
    {page:1,cid:41},{page:2,cid:42,part:'Sea',duration:12}]}},
    __playinfo__:{data:{dash:{duration:12,video:[source(480,1,'avc1'),source(720,2,'av01'),source(720,3,'avc1')],
      audio:[source(0,4,'mp4a',96000),source(0,5,'mp4a',128000)]}}}};
}

test('Bilibili checks multipart IDs, ranks AVC within a quality and keeps backup URLs',()=>{
  const {clip}=inspect(bili,biliPage());
  assert.equal(clip.name,'Demo - P2 Sea');
  assert.deepEqual(clip.choices.map(c=>c.height),[720,480]);
  assert.equal(clip.mode,'pair');
  assert.match(clip.url,/42-1-3\.m4s$/);
  assert.match(clip.audioUrls[0],/42-1-5\.m4s$/);
  assert.equal(clip.urls.length,2);
  assert.equal(inspect('https://www.bilibili.com/').reason,'open');
  for(const mutate of [
    s=>s.__INITIAL_STATE__.cid=41,
    s=>s.__playinfo__.data.dash.duration=30,
    s=>s.__playinfo__.data.cid=41,
    s=>s.__INITIAL_STATE__.videoData.bvid='BVother',
    s=>s.__playinfo__.data.dash.audio.forEach(a=>a.baseUrl='https://a.bilivideo.com/c/41-1-5.m4s')
  ]) {
    const state=biliPage();mutate(state);
    assert.equal(inspect(bili,state).reason,'changed');
  }
  const state=biliPage();state.__playinfo__.data.is_preview=true;
  assert.equal(inspect(bili,state).reason,'restricted');
});

test('short video metadata matches the exact post and respects opt-outs',()=>{
  for (const href of [tt,dy]) {
    const url=href===tt?'https://v16.tiktok.com/download':'https://v.douyinvod.com/play';
    const post={id:identifySite(href).id,desc:'Current',video:{downloadAddr:url}};
    const script=()=>{
      const data=JSON.stringify([post,{...post,id:'9876543210123456788',desc:'Recommendation'}]);
      return href===tt?{__UNIVERSAL_DATA_FOR_REHYDRATION__:data}:{RENDER_DATA:encodeURIComponent(data)};
    };
    assert.equal(inspect(href,{},script()).clip.name,'Current');
    post.video={playAddr:url};
    assert.equal(inspect(href,{},script()).clip,undefined);
    post.video_control={allow_download:true};
    assert.equal(inspect(href,{},script()).clip.url,url);
    post.video.downloadAddr=url;
    post.video_control.allow_download=false;
    assert.equal(inspect(href,{},script()).reason,'restricted');
  }
  const globals={__pace_f:[[1,'2:'+JSON.stringify({awemeId:identifySite(dy).id,video:{download_addr:{url_list:['https://a.douyinvod.com/file']}}})]]};
  assert.equal(inspect(dy,globals).clip.url,'https://a.douyinvod.com/file');
});

test('YouTube requires a matching playable video and complete readable URLs',()=>{
  const response={videoDetails:{videoId:'abcdef12345',title:'Upload',lengthSeconds:'6'},playabilityStatus:{status:'OK'},
    streamingData:{adaptiveFormats:[{url:'https://r.googlevideo.com/videoplayback?f=1',mimeType:'video/mp4; codecs="avc1"'},
      {url:'https://r.googlevideo.com/videoplayback?f=2',mimeType:'audio/mp4; codecs="mp4a"'}]}};
  const check=()=>inspect(yt,{ytInitialPlayerResponse:response});
  assert.equal(check().clip.mode,'pair');
  response.streamingData.adaptiveFormats[0].signatureCipher='unsupported';
  assert.equal(check().reason,'studio');
  response.streamingData={serverAbrStreamingUrl:'https://r.googlevideo.com/videoplayback'};
  assert.equal(check().reason,'studio');
  response.streamingData.formats=[{url:'https://r.googlevideo.com/videoplayback?a=1',mimeType:'video/webm'}];
  assert.equal(check().clip.format,'webm');
  response.streamingData.drmFamilies=['protected'];
  assert.equal(check().reason,'restricted');
  response.videoDetails.videoId='12345678901';
  assert.equal(check().reason,'changed');
});

test('restricted players and navigation never offer playback recording',()=>{
  const v={paused:false,readyState:4,duration:6,videoWidth:320,videoHeight:180,currentSrc:'blob:https://www.youtube.com/demo',
    getBoundingClientRect:()=>({top:0,bottom:180,left:0,right:320}),captureStream:()=>{},controlsList:{contains:()=>false}};
  const ytData={ytInitialPlayerResponse:{videoDetails:{videoId:'abcdef12345'},playabilityStatus:{status:'OK'},streamingData:{}}};
  const scan=()=>inspect(yt,ytData,{},[v]);
  assert.equal(scan().record.index,0);
  v.mediaKeys={};assert.equal(scan().record,undefined);
  delete v.mediaKeys;v.controlsList.contains=()=>true;assert.equal(scan().record,undefined);
  assert.equal(selectPlatform(identifySite(bili),{href:bili.replace('p=2','p=1')}).reason,'changed');
});

test('local split MP4 and AAC merge and decode, malformed or mismatched files fail', {
  skip:spawnSync('ffmpeg',['-version']).status!==0
}, async()=>{
  const {prepare,validate}=await import('../lite/site-worker.mjs');
  const generate=(filter,codec)=>new Blob([execFileSync('ffmpeg',['-v','error','-f','lavfi','-i',filter,'-c',codec,
    '-movflags','+empty_moov+default_base_moof+frag_keyframe','-f','mp4','pipe:1'])]);
  const main=generate('color=blue:size=160x90:rate=24:duration=3','libx264');
  const audio=generate('sine=frequency=440:duration=3','aac');
  const file=await prepare({main,audio,pair:true,duration:3});
  assert.equal(await validate(file.blob,3,true),'mp4');
  execFileSync('ffmpeg',['-xerror','-v','error','-i','pipe:0','-map','0:v:0','-map','0:a:0','-f','null','-'],
    {input:Buffer.from(await file.blob.arrayBuffer())});
  assert.equal((await prepare({main:audio,pair:true,audioOnly:true,duration:3})).format,'m4a');
  await assert.rejects(prepare({main,audio,pair:true,duration:15}),/incomplete/);
  await assert.rejects(prepare({main,requireAudio:true}),/missingTrack/);
  await assert.rejects(prepare({main:new Blob(['<html>Login</html>'])}));
});
