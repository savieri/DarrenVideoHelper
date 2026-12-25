"""Real self-created long and >2GiB media, no sparse files or size padding."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'native'))
from reliability import PostProcessor
FFMPEG=ROOT/'native/bin/ffmpeg';FFPROBE=ROOT/'native/bin/ffprobe'

def run(args):subprocess.run([str(FFMPEG),'-hide_banner','-loglevel','error','-y',*args],capture_output=True,check=True)

def main():
    results=[]
    with tempfile.TemporaryDirectory(prefix='darren-v122-large-') as directory:
        root=Path(directory);state={};events=[]
        def read(job):return state.get(job,{})
        def write(job,patch):state.setdefault(job,{}).update(patch)
        def check(name,source,expected):
            start=time.monotonic()
            processor=PostProcessor(FFMPEG,FFPROBE,'darren-v1.2.4-cache.1',read,write,
                lambda event,**fields:events.append({'event':event,**fields}),lock_dir=root/'locks')
            final,probe=processor.process(name,[{'path':str(source),'role':'media'}],root/(name+'-final.mp4'),expected_duration=expected)
            results.append({'case':name,'passed':True,'inputBytes':source.stat().st_size,'outputBytes':final.stat().st_size,
                            'durationSeconds':probe['duration'],'decodedFrames':probe.get('decodedFrames'),
                            'fullDecode':True,'processingSeconds':round(time.monotonic()-start,3),
                            'stageExitCodes':state[name]['stageExitCodes']})
            print(json.dumps(results[-1]),flush=True)
        long=root/'long.mp4'
        run(['-f','lavfi','-i','color=c=blue:size=64x36:rate=2','-t','7200','-c:v','libx264','-preset','ultrafast',str(long)])
        check('two-hour-video',long,7200)
        seed=root/'seed.mp4'
        # Lossless, intra-only texture produces real media bytes quickly. Looping
        # repeats complete encoded frames with new timestamps in a valid MP4.
        run(['-f','lavfi','-i','testsrc2=size=640x360:rate=30','-t','8','-c:v','libx264',
             '-preset','ultrafast','-qp','0','-g','1',str(seed)])
        loops=(int(2.05*1024**3)//seed.stat().st_size)+1
        large=root/'large.mp4'
        run(['-stream_loop',str(loops),'-i',str(seed),'-map','0:v:0','-c','copy',str(large)])
        assert large.stat().st_size>2*1024**3, large.stat().st_size
        check('over-two-gibibytes',large,8*(loops+1))
        summary={'fixtureSource':'self-created FFmpeg lavfi; no external media', 'cases':results,
                 'notes':['Actual full valid MP4 bytes; no sparse/padded-size simulation.',
                          'Long and large fixtures are generated separately; not a single two-hour >2GiB recording.',
                          'Temporary test media deleted after successful report.']}
        (ROOT/'validation/large-media-tests.json').write_text(json.dumps(summary,indent=2))

if __name__=='__main__':main()
