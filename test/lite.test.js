const assert = require('node:assert/strict');
const { test } = require('node:test');
const { scanPage, fileName } = require('../lite/media.js');
const manifest = require('../lite/manifest.json');

function media(path, playing=false, options={}) {
  return {currentSrc:'https://media.example/'+path, readyState:3, paused:!playing, duration:10,
    videoWidth:0, videoHeight:540, getAttribute:()=>null, querySelectorAll:()=>[],
    ownerDocument:{title:'Test'}, ...options};
}

function scan(videos,links=[]) {
  const old = global.document;
  try {
    global.document = {querySelectorAll: sel => sel==='video' ? videos : sel==='a[href]' ? links : []};
    return scanPage();
  } finally { global.document = old; }
}

test('uses only on-demand access, scripting and downloads', () => {
  assert.deepEqual(manifest.permissions, ['activeTab','scripting','downloads']);
  assert(!manifest.host_permissions && !manifest.content_scripts && !manifest.background && !manifest.key);
});
test('ranks active playback above the first player and rescans after switching', () => {
  const a = media('one.webm'), b = media('two.mp4?token=x#t=3',true);
  assert.equal(scan([a,b]).clips[0].name, 'two');
  b.paused=true; a.paused=false;
  assert.equal(scan([a,b]).clips[0].name, 'one');
});
test('deduplicates shared URLs while preserving their query and active metadata', () => {
  const a=media('My%20clip.MP4?signature=x%2Fy#t=1'),b=media('My%20clip.MP4?signature=x%2Fy',true);
  const {clips}=scan([a,b],[{href:b.currentSrc,getAttribute:()=>b.currentSrc}]);
  assert.equal(clips.length,1);
  assert.equal(clips[0].playing,true);
  assert.equal(clips[0].name,'My clip');
  assert.equal(clips[0].url,'https://media.example/My%20clip.MP4?signature=x%2Fy');
});
test('skips streams, blob, DRM, srcObject, unknown formats and URL credentials',()=>{
  const blocked = ['file:///test.mp4','blob:https://example.test/a.mp4','https://a:b@host/test.mp4',
    'https://example.test/playlist.m3u8?x=1.mp4','https://example.test/a.mpd','data:text/plain,a.mp4'];
  const result = scan([...blocked.map(currentSrc=>media('',false,{currentSrc})),
    media('x.mp4',true,{mediaKeys:{}}),media('x.webm',true,{srcObject:{}}),media('other.mov')]);
  assert.equal(result.clips.length,0);assert(result.unsupported);
});
test('recognizes explicit media sources and file links',()=>{
  const a=media('',false,{currentSrc:'',querySelectorAll:()=>[{src:'https://host/media?id=1',type:'video/mp4; codecs=avc1'}]});
  const link={href:'https://host/test.webm',getAttribute:()=> 'test.webm'};
  assert.deepEqual(scan([a],[link]).clips.map(c=>c.format),['mp4','webm']);
});
test('filenames stay inside Downloads and are safe on common desktop platforms',()=>{
  assert.equal(fileName('../../A:B?','mp4'),'A B.mp4');
  assert.equal(fileName('CON','webm'),'_CON.webm');
  assert.equal(fileName('海浪.mp4','mp4'),'海浪.mp4');
  assert.equal(fileName('..','webm'),'Video.webm');
  assert.throws(()=>fileName('xyz','exe'));
});

test('Studio guidance is scoped to YouTube pages',()=>{
  const {isYouTubePage}=require('../lite/media.js');
  for(const u of ['https://www.youtube.com/watch?v=test','https://youtu.be/test','https://studio.youtube.com/']) assert(isYouTubePage(u));
  for(const u of ['https://notyoutube.com','https://youtube.com.example.test','chrome://extensions','invalid']) assert(!isYouTubePage(u));
});
