"""One public Bilibili video, using yt-dlp; no arbitrary URL downloader endpoint."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def validate_bilibili_url(url: str) -> str:
    if not isinstance(url,str) or len(url)>2048:
        raise ValueError('请提供单条 B站视频链接。')
    p=urllib.parse.urlsplit(url.strip())
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443) or p.fragment:
        raise ValueError('只接受 HTTPS 的 B站视频链接。')
    if p.hostname in ('www.bilibili.com','bilibili.com') and re.fullmatch(r'/video/(?:BV[A-Za-z0-9]+|av\d+)/?',p.path):
        q=urllib.parse.parse_qs(p.query)
        page=q.get('p',['1'])[0]
        if not page.isdigit() or not 1<=int(page)<=10000:
            raise ValueError('视频分P参数无效。')
        return f'https://www.bilibili.com{p.path.rstrip("/")}' + (f'?p={int(page)}' if int(page)!=1 else '')
    if p.hostname=='b23.tv' and re.fullmatch(r'/[A-Za-z0-9]+/?',p.path):
        return 'https://b23.tv'+p.path.rstrip('/')
    raise ValueError('只接受 bilibili.com/video/... 或 b23.tv 的单视频链接。')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def resolve_short_url(url):
    url=validate_bilibili_url(url)
    for _ in range(5):
        if urllib.parse.urlsplit(url).hostname!='b23.tv':
            return url
        opener=urllib.request.build_opener(NoRedirect())
        try:
            with opener.open(urllib.request.Request(url,method='HEAD'),timeout=15):
                raise ValueError('短链接未跳转到单条视频，请粘贴完整 B站视频地址。')
        except urllib.error.HTTPError as exc:
            if exc.code not in (301,302,303,307,308):
                raise ValueError('无法解析 B站短链接，请使用完整视频地址。') from None
            url=validate_bilibili_url(urllib.parse.urljoin(url,exc.headers.get('Location','')))
    raise ValueError('B站短链接跳转次数过多。')


def download_video(url: str, directory: Path, max_bytes: int, max_seconds: int, on_metadata=None) -> Path:
    try:
        import yt_dlp
    except ImportError:
        raise ValueError('请安装 Web 组件：pip install -e ".[web]"') from None
    import os
    url=resolve_short_url(url)
    directory.mkdir(parents=True,exist_ok=True)

    def progress(info):
        if sum(p.stat().st_size for p in directory.iterdir() if p.is_file()) > max_bytes:
            raise ValueError('下载文件超过服务器允许的大小。')

    class QuietLogger:
        def debug(self,*args): pass
        def warning(self,*args): pass
        def error(self,*args): pass

    options=dict(noplaylist=True, playlist_items='1', max_downloads=1, socket_timeout=20,
        retries=2, fragment_retries=2, concurrent_fragment_downloads=1,
        format='bestvideo[height<=1080]+bestaudio/best[height<=1080]',
        outtmpl=str(directory/'source.%(ext)s'), merge_output_format='mp4',
        writesubtitles=True, writeautomaticsub=True, subtitleslangs=['zh.*','en.*'],
        max_filesize=max_bytes, cachedir=False, quiet=True, logger=QuietLogger(),
        progress_hooks=[progress], allowed_extractors=['BiliBili.*'])
    if os.environ.get('BILI_COOKIES_FILE'):
        options['cookiefile']=os.environ['BILI_COOKIES_FILE']
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            metadata=downloader.extract_info(url,download=False)
            if not metadata or metadata.get('_type') in ('playlist','multi_video'):
                raise ValueError('请使用单条视频或指定分P链接；不下载整套合集。')
            if on_metadata:
                on_metadata(metadata)
            duration=metadata.get('duration')
            if duration and duration>max_seconds:
                raise ValueError('视频时长超过服务器限制。')
            downloader.process_ie_result(metadata,download=True)
    except yt_dlp.utils.MaxDownloadsReached:
        # yt-dlp raises this after successfully downloading the allowed single video.
        # Validate the actual final file below; .part files never count as completion.
        pass
    except ValueError:
        raise
    except Exception as exc:
        from .pipeline import redact_error
        from .util import write_json
        detail=re.sub(r'https?://\S+','[URL]',redact_error(exc))
        write_json(directory/'download-error.json',{'type':type(exc).__name__,'error':detail})
        code=re.search(r'HTTP (?:Error )?(\d{3})',detail,re.I)
        reason=f'HTTP {code[1]}' if code else ('网络超时或连接异常' if re.search('timeout|timed out|connection',detail,re.I) else '下载器错误')
        raise ValueError(f'B站下载失败（{reason}）；请由管理员检查平台访问权限和下载日志。') from None
    from .media import VIDEO_EXTENSIONS
    videos=[p for p in directory.iterdir() if p.suffix.lower() in VIDEO_EXTENSIONS and p.is_file()]
    if len(videos)!=1 or videos[0].stat().st_size>max_bytes:
        raise ValueError('未得到符合限制的单个视频文件。')
    return videos[0]
