import {
  Input, MP4, WEBM, BlobSource, EncodedPacketSink, EncodedVideoPacketSource,
  EncodedAudioPacketSource, Output, BufferTarget, Mp4OutputFormat, WebMOutputFormat
} from './vendor/mediabunny.min.mjs';
import {extractTrack,INPUT_LIMIT} from './audio-worker.mjs';

function open(blob) {
  return new Input({formats:[MP4,WEBM], source:new BlobSource(blob)});
}

async function trackInfo(track) {
  if (!track) throw Error('missingTrack');
  const [codec,config,start,length] = await Promise.all([
    track.getCodec(),track.getDecoderConfig(),track.getFirstTimestampOrNull(),track.computeDurationOrNull()
  ]);
  if (!codec || !config || !Number.isFinite(start) || !Number.isFinite(length) || length<=start) throw Error('invalid');
  // A fast-start MP4 can advertise its full duration even if the tail is missing.
  const tail=await new EncodedPacketSink(track).getPacket(length);
  if (!tail?.data?.byteLength || tail.data.byteLength!==tail.byteLength ||
      tail.timestamp+tail.duration<length-0.25) throw Error('incomplete');
  return {codec,config,start,duration:length-start,track};
}

function verifyLength(duration, expected) {
  if (expected>0 && Math.abs(duration-expected)>Math.max(1.5,expected*0.015)) throw Error('incomplete');
}

async function copyTrack(info, dest) {
  let count=0;
  for await (const packet of new EncodedPacketSink(info.track).packets()) {
    const relative = packet.clone({timestamp:packet.timestamp-info.start});
    await dest.add(relative, count++ ? undefined : {decoderConfig:info.config});
  }
  if (!count) throw Error('missingTrack');
  dest.close();
}

async function mux(vi,ai,webm) {
  const target=new BufferTarget();
  const output=new Output({format:webm ? new WebMOutputFormat() : new Mp4OutputFormat(),target});
  const vs=new EncodedVideoPacketSource(vi.codec), as=new EncodedAudioPacketSource(ai.codec);
  output.addVideoTrack(vs);
  output.addAudioTrack(as);
  await output.start();
  try {
    await Promise.all([copyTrack(vi,vs),copyTrack(ai,as)]);
    await output.finalize();
  } catch (error) {
    await output.cancel().catch(()=>{});
    throw error;
  }
  if (!target.buffer?.byteLength) throw Error('invalid');
  const result = new Blob([target.buffer],{type:webm?'video/webm':'video/mp4'});
  await validate(result,vi.duration,true);
  return result;
}

// MediaRecorder produces a live WebM with no final duration or seek index.
// Copy packets into a finalized file so the recording can be scrubbed.
export async function finalizeRecording(blob) {
  if (!blob?.size || blob.size>INPUT_LIMIT) throw Error('large');
  const input=open(blob);
  try {
    const vi=await trackInfo(await input.getPrimaryVideoTrack());
    const ai=await trackInfo(await input.getPrimaryAudioTrack());
    if (vi.codec!=='vp8' || ai.codec!=='opus') throw Error('codec');
    verifyLength(vi.duration,ai.duration);
    return await mux(vi,ai,true);
  } finally {input.dispose();}
}

export async function mergeMP4(video, audio, duration) {
  if (video.size+audio.size>INPUT_LIMIT) throw Error('large');
  const a=open(audio), v=open(video);
  try {
    const vi=await trackInfo(await v.getPrimaryVideoTrack());
    const ai=await trackInfo(await a.getPrimaryAudioTrack());
    verifyLength(vi.duration,ai.duration);
    verifyLength(vi.duration,duration);
    if (!['avc','hevc','av1','vp9'].includes(vi.codec) || !['aac','opus'].includes(ai.codec)) throw Error('codec');
    return await mux(vi,ai,false);
  } finally {v.dispose();a.dispose();}
}

export async function validate(blob,duration,requireAudio=false,audioOnly=false) {
  if (!blob?.size || blob.size>INPUT_LIMIT) throw Error('invalid');
  const input=open(blob);
  try {
    const t=await trackInfo(await (audioOnly?input.getPrimaryAudioTrack():input.getPrimaryVideoTrack()));
    verifyLength(t.duration,duration);
    if (requireAudio) verifyLength((await trackInfo(await input.getPrimaryAudioTrack())).duration,t.duration);
    return (await input.getFormat())===WEBM ? 'webm' : 'mp4';
  } finally {input.dispose();}
}

export async function prepare({main,audio,duration,audioOnly,pair,requireAudio,recording}) {
  if (recording) return {blob:await finalizeRecording(main),format:'webm'};
  if (audioOnly) {
    await validate(main,duration,false,true);
    const file=await extractTrack(main);
    return {blob:new Blob([file.data]),format:file.format};
  }
  if (pair) return {blob:await mergeMP4(main,audio,duration),format:'mp4'};
  return {blob:main,format:await validate(main,duration,requireAudio)};
}

if (typeof self!=='undefined') self.onmessage = async ({data}) => {
  try { self.postMessage(await prepare(data)); }
  catch (e) {
    self.postMessage({error:['silent','codec','missingTrack','incomplete','large'].includes(e.message)?e.message:'invalid'});
  }
};
