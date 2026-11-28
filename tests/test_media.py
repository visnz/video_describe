from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from bili_describe.media import FrameUnavailableError, capture_tail, prepare, probe
from bili_describe.util import command,read_json,write_json
from test_core import temporary


class MediaBoundsTests(unittest.TestCase):
    def test_audio_padding_does_not_extend_video_analysis(self):
        data={'format':{'duration':'277.013628'},'streams':[
            {'codec_type':'video','duration':'276.899313','width':1920,'height':1080},
            {'codec_type':'audio','duration':'277.013628'}]}
        with patch('bili_describe.media.command',return_value=json.dumps(data)):
            result=probe(Path('synthetic.mp4'))
        self.assertEqual(result['duration'],276.899313)
        self.assertEqual(result['container_duration'],277.013628)

    def test_missing_stream_duration_uses_container_without_nan(self):
        data={'format':{'duration':'10'},'streams':[
            {'codec_type':'video','duration':'N/A','width':32,'height':32}]}
        with patch('bili_describe.media.command',return_value=json.dumps(data)):
            self.assertEqual(probe(Path('synthetic.mkv'))['duration'],10)

    def test_tail_fallback_records_real_alternate_time(self):
        with temporary() as folder:
            job=Path(folder)
            write_json(job/'manifest.json',{'duration':10,'frames':[]})
            frame={'id':'F0000009750','time':9.75,'path':'frames/F0000009750.jpg'}
            with patch('bili_describe.media.get_frame',side_effect=[FrameUnavailableError('EOF'),frame]):
                result=capture_tail(job,10)
            self.assertEqual(result['time'],9.75)
            manifest=read_json(job/'manifest.json')
            self.assertTrue(manifest['tail_frame']['used_fallback'])
            self.assertEqual(manifest['tail_frame']['requested_time'],9.9)
            self.assertTrue(manifest['media_warnings'])

    def test_tail_failure_keeps_existing_frames_without_faking_end(self):
        with temporary() as folder:
            job=Path(folder)
            frame={'id':'F0000008000','time':8,'path':'frames/F0000008000.jpg'}
            write_json(job/'manifest.json',{'duration':10,'frames':[frame]})
            with patch('bili_describe.media.get_frame',side_effect=FrameUnavailableError('EOF')):
                self.assertEqual(capture_tail(job,10),frame)
            self.assertIn('最终状态需核对',read_json(job/'manifest.json')['media_warnings'][0])

    def test_other_ffmpeg_errors_are_not_hidden_as_tail_fallback(self):
        with temporary() as folder:
            with patch('bili_describe.media.get_frame',side_effect=RuntimeError('decoder failure')):
                with self.assertRaisesRegex(RuntimeError,'decoder failure'):
                    capture_tail(Path(folder),10)

    def test_real_synthetic_video_with_longer_audio(self):
        with temporary() as folder:
            root=Path(folder)
            video=root/'audio-tail.mp4'
            command(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','lavfi','-i','color=c=blue:s=64x64:r=10:d=1',
                '-f','lavfi','-i','anullsrc=r=16000:cl=mono','-t','3','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',str(video)])
            info=probe(video)
            self.assertLessEqual(info['duration'],1.01)
            self.assertGreater(info['container_duration'],2.9)
            job=prepare(video,root/'output',interval=.5)
            manifest=read_json(job/'manifest.json')
            self.assertLess(manifest['tail_frame']['time'],1)
            self.assertTrue((job/next(f['path'] for f in manifest['frames'] if f['id']==manifest['tail_frame']['id'])).is_file())


if __name__=='__main__':unittest.main()
