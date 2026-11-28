from __future__ import annotations

import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from bili_describe.download_cache import DownloadCache
from bili_describe.web_queue import TaskQueue
from test_core import temporary


class DownloadCacheTests(unittest.TestCase):
    url='https://www.bilibili.com/video/BV1synthetic'

    def downloader(self):
        calls=[]
        def download(url,folder,max_bytes,max_seconds,on_metadata=None):
            calls.append(url)
            path=folder/'source.mp4'
            path.write_bytes(('synthetic-video-'+str(len(calls))).encode())
            (folder/'source.zh.srt').write_text('synthetic captions')
            if on_metadata:on_metadata({'title':'synthetic title'})
            return path
        return calls,download

    def test_repeat_share_link_uses_one_download_and_fixed_expiry(self):
        with temporary() as folder, patch('bili_describe.download_cache.probe',return_value={'duration':12}):
            now=[1000];cache=DownloadCache(Path(folder),clock=lambda:now[0]);calls,download=self.downloader()
            with cache.acquire(self.url,1024,60,downloader=download) as first:
                path=first
            now[0]+=20*3600
            titles=[]
            with cache.acquire(self.url+'/?share_source=copy_link&p=01',1024,60,downloader=download,on_metadata=titles.append) as second:
                self.assertEqual(second,path)
            self.assertEqual(len(calls),1)
            self.assertEqual(titles[0]['title'],'synthetic title')
            now[0]=1000+24*3600
            cache.cleanup()
            self.assertFalse(path.exists())  # Cache hits do not slide the lifetime forward.

    def test_expired_entry_downloads_again_and_parts_do_not_collide(self):
        with temporary() as folder, patch('bili_describe.download_cache.probe',return_value={'duration':12}):
            now=[1000];cache=DownloadCache(Path(folder),clock=lambda:now[0]);calls,download=self.downloader()
            with cache.acquire(self.url,1024,60,downloader=download):pass
            with cache.acquire(self.url+'?p=2',1024,60,downloader=download):pass
            self.assertEqual(len(calls),2)
            now[0]+=86401
            with cache.acquire(self.url,1024,60,downloader=download):pass
            self.assertEqual(len(calls),3)

    def test_active_cache_not_deleted_until_reader_finishes(self):
        with temporary() as folder:
            now=[1000];cache=DownloadCache(Path(folder),clock=lambda:now[0]);calls,download=self.downloader()
            with cache.acquire(self.url,1024,60,downloader=download) as path:
                now[0]+=86401
                cache.cleanup()
                self.assertTrue(path.exists())
            self.assertFalse(path.exists())

    def test_corrupted_cached_video_is_not_silently_reused(self):
        with temporary() as folder:
            cache=DownloadCache(Path(folder));calls,download=self.downloader()
            with cache.acquire(self.url,1024,60,downloader=download) as path:pass
            path.write_bytes(b'corrupted video!!')
            with cache.acquire(self.url,1024,60,downloader=download):pass
            self.assertEqual(len(calls),2)

    def test_adopts_existing_task_video_without_redownload(self):
        with temporary() as folder, patch('bili_describe.download_cache.probe',return_value={'duration':12}):
            root=Path(folder);queue=TaskQueue(root)
            id=queue.reserve('a','existing title',{'kind':'url','url':self.url})
            queue.update(id,state='failed')
            source=queue.task_dir(id)/'input';source.mkdir()
            (source/'source.mp4').write_bytes(b'synthetic complete video')
            (source/'source.zh.srt').write_text('original subtitle')
            cache=DownloadCache(root)
            def forbidden(*args,**kwargs):raise AssertionError('must not download')
            with cache.acquire(self.url,1024,60,queue=queue,downloader=forbidden) as path:
                self.assertEqual(path.read_bytes(),b'synthetic complete video')
                self.assertEqual((path.parent/'source.zh.srt').read_text(),'original subtitle')
            self.assertFalse((source/'source.mp4').exists())

    def test_short_link_alias_is_cached(self):
        with temporary() as folder, patch('bili_describe.download_cache.resolve_short_url',return_value=self.url) as resolve:
            cache=DownloadCache(Path(folder))
            self.assertEqual(cache.canonical('https://b23.tv/example'),self.url)
            self.assertEqual(cache.canonical('https://b23.tv/example'),self.url)
            self.assertEqual(resolve.call_count,1)

    def test_old_task_sources_expire_without_deleting_reports(self):
        with temporary() as folder:
            root=Path(folder);queue=TaskQueue(root)
            id=queue.reserve('a','old',{'kind':'url','url':self.url})
            queue.update(id,state='failed')
            source=queue.task_dir(id)/'input';source.mkdir();(source/'source.mp4').write_bytes(b'old video')
            report=queue.task_dir(id)/'result';report.mkdir();(report/'summary.md').write_text('preserve report')
            now=time.time()+86401
            DownloadCache(root,clock=lambda:now).cleanup(queue)
            self.assertFalse(source.exists())
            self.assertTrue((report/'summary.md').exists())


if __name__=='__main__':unittest.main()
