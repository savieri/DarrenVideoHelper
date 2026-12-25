"""Self-created media only; all network traffic stays on localhost."""
import contextlib
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'native'))
import host
from legacy_cache import import_checkpoint


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='darren-v122-')
        cls.root = Path(cls.temp.name)
        cls.media = cls.root / 'media'; cls.media.mkdir()
        cls.ffmpeg = str(ROOT/'native/bin/ffmpeg')
        cls.runff('-f','lavfi','-i','testsrc2=size=160x90:rate=10','-f','lavfi','-i','sine=frequency=440',
                  '-t','4','-c:v','libx264','-preset','ultrafast','-g','10','-c:a','aac',str(cls.media/'normal.mp4'))
        cls.runff('-i',str(cls.media/'normal.mp4'),'-c','copy','-hls_time','1','-hls_list_size','0',str(cls.media/'test.m3u8'))
        cls.runff('-i',str(cls.media/'normal.mp4'),'-map','0:v','-c','copy',str(cls.media/'video.mp4'))
        cls.runff('-i',str(cls.media/'normal.mp4'),'-map','0:a','-c','copy',str(cls.media/'audio.m4a'))
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def __init__(self,*a,**kw):super().__init__(*a,directory=str(cls.media),**kw)
            def log_message(self,*a):pass
        cls.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Quiet)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.base=f'http://127.0.0.1:{cls.server.server_port}/'

    @classmethod
    def runff(cls,*args):
        subprocess.run([cls.ffmpeg,'-hide_banner','-loglevel','error','-y',*args],check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.temp.cleanup()

    def setUp(self):
        self.work=self.root/self._testMethodName;self.work.mkdir()
        host.STATE_DIR=self.work/'states'
        host.TERMINAL_JOB_TYPES.clear();host.JOB_CONTEXT.clear()
        self.events=[]
        self.sender=patch.object(host,'send_message',self.events.append);self.sender.start()

    def tearDown(self):self.sender.stop()

    def download(self,name,kind='mp4',**extra):
        payload={'jobId':'job:'+self._testMethodName,'action':'download','attemptId':'attempt-1','extensionBuildId':host.BUILD_ID,
                 'url':self.base+name,'kind':kind,'sourceTitle':'Self created fixture',
                 'settings':{'outputDir':str(self.work/'out'),'autoCookies':False},**extra}
        if self._testMethodName in ('test_cleanup_preserves_final_and_unrelated_cache', 'test_cleanup_refuses_changed_final', 'test_completed_receipt_recovers_without_network'):
            with patch('cache_policy.collect', return_value=0):
                self.assertTrue(host.handle_message(payload))
        else:
            self.assertTrue(host.handle_message(payload))
            self.assertTrue(host.read_state(payload['jobId']).get('cacheCleanedAt'))
        saved=host.read_state(payload['jobId'])
        self.assertEqual(saved.get('status'),'completed',msg=str(self.events[-1:]))
        self.assertTrue(Path(saved['outputPath']).is_file())
        self.assertTrue(saved['postprocess']['published'])
        self.assertIn('validation_decode',saved['stageExitCodes'])
        return payload,saved

    def test_mp4_download_postprocess(self):self.download('normal.mp4')
    def test_hls_native_download_postprocess(self):self.download('test.m3u8','hls_media',exactSelection=True)
    def test_hls_variant_with_embedded_audio(self):
        self.download('test.m3u8','hls_media',exactSelection=True,renditionUrl=self.base+'test.m3u8',renditionAudioUrl='')
    def test_cleanup_preserves_final_and_unrelated_cache(self):
        payload,saved=self.download('normal.mp4')
        outsider=self.work/'unrelated-cache';outsider.write_bytes(b'keep')
        # An unexpected reference cannot authorize deletion outside task cache.
        saved['downloadInputs'].append({'path':str(outsider),'role':'media'})
        host.write_state(payload['jobId'],{'downloadInputs':saved['downloadInputs']})
        host.cleanup_completed_job(payload['jobId'])
        self.assertTrue(outsider.is_file());self.assertTrue(Path(saved['outputPath']).is_file())
        self.assertFalse(host.read_state(payload['jobId'])['downloadComplete'])
    def test_cleanup_refuses_changed_final(self):
        payload,saved=self.download('normal.mp4')
        inputs=list(saved['downloadInputs'])
        Path(saved['outputPath']).write_bytes(b'changed')
        with self.assertRaises(RuntimeError):host.cleanup_completed_job(payload['jobId'])
        self.assertTrue(all(Path(x['path']).exists() for x in inputs))
    def test_bilibili_generic_separate_tracks(self):
        self.download('video.mp4','bilibili_dash',directMedia={'videoUrl':self.base+'video.mp4','audioUrl':self.base+'audio.m4a'})
    def test_completed_receipt_recovers_without_network(self):
        payload,saved=self.download('normal.mp4')
        Path(saved['outputPath']).unlink()
        # Simulate an interrupted validation stage with the final path absent.
        ledger=host.state_path(payload['jobId']);data=json.loads(ledger.read_text());data['status']='incomplete';data['postprocess']['published']=False
        ledger.write_text(json.dumps(data));host.TERMINAL_JOB_TYPES.clear()
        with patch.object(host,'build_ytdlp_command',side_effect=AssertionError('network downloader must not run')):
            host.run_download({**payload,'url':'expired'})
        self.assertEqual(host.read_state(payload['jobId'])['status'],'completed')
    def test_legacy_migration_plain_ts(self):
        source=self.work/'old';source.mkdir();segments=[];records={}
        for index,path in enumerate(sorted(self.media.glob('test*.ts'))):
            dest=source/f'segment-0-{index}.bin';dest.write_bytes(path.read_bytes())
            segments.append({'duration':1,'sequence':100+index,'discontinuity':0})
            records[f'0:{index}']={'bytes':dest.stat().st_size,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()}
        data={'schema':1,'jobId':'legacy-test','muxReady':True,'tracks':[{'segments':segments}], 'completed':records}
        checkpoint=source/'checkpoint.json';checkpoint.write_text(json.dumps(data));before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
        receipt=import_checkpoint('legacy-test',source,self.work/'imported')
        with host.job_log('legacy-test') as record:
            final,probe=host.local_processor('legacy-test',record).process('legacy-test',receipt['inputs'],self.work/'legacy.mp4',expected_duration=4)
        self.assertTrue(final.is_file());self.assertTrue(probe['hasAudio'])
        after={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()};self.assertEqual(before,after)
        # Missing/hash-changed source must be rejected, never guessed from aliases.
        (source/'segment-0-0.bin').write_bytes(b'corrupt')
        with self.assertRaises(RuntimeError):import_checkpoint('legacy-test',source,self.work/'another')
    def test_legacy_failed_download_cannot_be_accepted_by_filename(self):
        target=self.work/'retained.mp4';target.write_bytes((self.media/'normal.mp4').read_bytes())
        host.write_state('legacy-failed',{'outputPath':str(target),'status':'failed','exitCode':1,'unverifiedOutput':True})
        with self.assertRaises(host.OutputValidationError):host.run_download({'jobId':'legacy-failed','_localOnly':True})
        self.assertTrue(target.is_file());self.assertEqual(host.read_state('legacy-failed')['status'],'failed')
    def test_missing_fragment_aborts_without_success_receipt(self):
        playlist=self.media/'missing.m3u8'
        playlist.write_text('#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\ntest0.ts\n#EXTINF:1,\nmissing-segment.ts\n#EXT-X-ENDLIST\n')
        job='job:missing-fragment'
        payload={'jobId':job,'action':'download','extensionBuildId':host.BUILD_ID,'attemptId':'attempt-1',
                 'url':self.base+'missing.m3u8','kind':'page','sourceTitle':'missing',
                 'settings':{'outputDir':str(self.work/'out'),'autoCookies':False}}
        build=host.build_ytdlp_command
        def no_retry(*args,**kwargs):
            command=build(*args,**kwargs)
            command[command.index('--fragment-retries')+1]='0'
            command[command.index('--retries')+1]='0'
            return command
        with patch.object(host,'build_ytdlp_command',side_effect=no_retry):host.handle_message(payload)
        saved=host.read_state(job)
        self.assertNotEqual(saved.get('status'),'completed');self.assertFalse(saved.get('downloadComplete',False))
        self.assertFalse(Path(saved['outputPath']).is_file())
    def test_build_ping_and_readonly_status(self):
        host.handle_message({'action':'ping','jobId':'ping'})
        self.assertEqual(self.events[-1]['buildId'],host.BUILD_ID)
        host.write_state('query',{'status':'failed','outputPath':str(self.work/'none.mp4')})
        before=host.state_path('query').read_bytes()
        host.handle_message({'action':'status','jobId':'query'})
        self.assertEqual(before,host.state_path('query').read_bytes())

if __name__=='__main__':unittest.main(verbosity=2)
