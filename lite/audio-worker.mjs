/* The browser loads this module only after an explicit Audio only click. */
import {
  Input, MP4, WEBM, BlobSource, EncodedPacketSink, EncodedAudioPacketSource,
  Output, BufferTarget, Mp4OutputFormat, OggOutputFormat
} from './vendor/mediabunny.min.mjs';

export const INPUT_LIMIT = 256 * 1024 * 1024;

export async function readVideo(url, progress) {
  const parsed = new URL(url);
  if (!/^https?:$/.test(parsed.protocol) || parsed.username || parsed.password) throw Error('unavailable');
  const response = await fetch(parsed, {
    credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'no-store'
  });
  const size = Number(response.headers.get('content-length')) || 0;
  const type = response.headers.get('content-type') || '';
  if (response.status !== 200 || !response.body || /^(text\/|application\/(?:json|.*mpegurl|dash\+xml))/i.test(type)) {
    await response.body?.cancel();
    throw Error('unavailable');
  }
  if (size > INPUT_LIMIT) {
    await response.body.cancel();
    throw Error('large');
  }
  const reader = response.body.getReader();
  const parts = [];
  let total = 0, last = 0;
  for (;;) {
    const {value, done} = await reader.read();
    if (done) break;
    total += value.length;
    if (total > INPUT_LIMIT) {
      await reader.cancel();
      throw Error('large');
    }
    parts.push(value);
    const now = performance.now();
    if (now - last > 175) {
      progress(total, size);
      last = now;
    }
  }
  if (!total) throw Error('unavailable');
  return new Blob(parts);
}

// Copy the original encoded audio packets, without decoding video or transcoding.
export async function extractTrack(blob) {
  const input = new Input({formats:[MP4, WEBM], source:new BlobSource(blob)});
  try {
    const track = await input.getPrimaryAudioTrack();
    if (!track) throw Error('silent');
    const codec = await track.getCodec();
    if (!['aac','opus','vorbis'].includes(codec)) throw Error('codec');
    const decoderConfig = await track.getDecoderConfig();
    if (!decoderConfig) throw Error('codec');
    const aac = codec === 'aac';
    const target = new BufferTarget();
    const output = new Output({format: aac ? new Mp4OutputFormat() : new OggOutputFormat(), target});
    const source = new EncodedAudioPacketSource(codec);
    output.addAudioTrack(source);
    await output.start();
    const sink = new EncodedPacketSink(track);
    let start;
    for await (const packet of sink.packets()) {
      const first = start === undefined;
      if (first) start = packet.timestamp;
      const normalized = packet.clone({timestamp: packet.timestamp - start});
      await source.add(normalized, first ? {decoderConfig} : undefined);
    }
    if (start === undefined) throw Error('silent');
    source.close();
    await output.finalize();
    if (!target.buffer?.byteLength) throw Error('codec');
    return {format: aac ? 'm4a' : 'ogg', data: target.buffer};
  } finally {
    input.dispose();
  }
}

if (typeof self !== 'undefined' && typeof self.postMessage === 'function') {
  self.onmessage = async ({data}) => {
    try {
      const video = await readVideo(data.url, (total,size) => self.postMessage({total,size}));
      self.postMessage({processing:true});
      const result = await extractTrack(video);
      self.postMessage(result, [result.data]);
    } catch (error) {
      const code = ['silent','codec','large','unavailable'].includes(error.message)
        ? error.message : 'unavailable';
      self.postMessage({error:code});
    }
  };
}
