from __future__ import annotations

import json
import math
from pathlib import Path

from .util import command, file_hash, job_lock, read_json, slug, write_json

VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.mov', '.webm', '.avi', '.m4v', '.flv'}


class FrameUnavailableError(RuntimeError):
    """FFmpeg exited normally but there is no video frame at the requested time."""


def probe(path: Path) -> dict:
    data = json.loads(command(['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)]))
    videos = [s for s in data['streams'] if s['codec_type'] == 'video']
    if not videos:
        raise ValueError('文件中没有视频流。')
    def seconds(value):
        try:
            result = float(value)
            return result if math.isfinite(result) and result > 0 else 0
        except (TypeError, ValueError):
            return 0
    container_duration = seconds(data.get('format', {}).get('duration'))
    video_duration = seconds(videos[0].get('duration'))
    # Audio padding can outlast the last video frame. Never seek using the audio tail.
    duration = video_duration or container_duration
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('无法读取有效的视频时长。')
    return {'duration': duration, 'container_duration': container_duration,
            'video_duration': video_duration or None,
            'width': videos[0]['width'], 'height': videos[0]['height'],
            'has_audio': any(s['codec_type'] == 'audio' for s in data['streams'])}


def snapshot(video: Path, seconds: float, target: Path, width: int = 0) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.stem + '.tmp.jpg')
    temporary.unlink(missing_ok=True)
    args = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', str(seconds),
            '-i', str(video), '-frames:v', '1']
    if width:
        args += ['-vf', f'scale=min({width}\\,iw):-2']
    command(args + ['-q:v', '2', str(temporary)])
    if not temporary.exists() or temporary.stat().st_size == 0:
        raise FrameUnavailableError(f'截帧失败：{seconds:.2f}s')
    temporary.replace(target)


def get_frame(job: Path, seconds: float) -> dict:
    manifest = read_json(job / 'manifest.json')
    t = round(min(max(float(seconds), 0), max(0, manifest['duration'] - .1)), 3)
    frame_id = f'F{round(t * 1000):010d}'
    frame = {'id': frame_id, 'time': t, 'path': f'frames/{frame_id}.jpg'}
    if not (job / frame['path']).exists():
        snapshot(Path(manifest['source_path']), t, job / frame['path'])
    if not any(x['id'] == frame_id for x in manifest['frames']):
        manifest['frames'].append(frame)
        manifest['frames'].sort(key=lambda f: f['time'])
        write_json(job / 'manifest.json', manifest)
    return frame


def prepare(video: Path, output: Path, interval: float = 30, max_frames: int = 500) -> Path:
    video = video.resolve(strict=True)
    if interval <= 0 or max_frames < 1:
        raise ValueError('interval 必须大于 0，max_frames 必须至少为 1。')
    info = probe(video)
    fingerprint = file_hash(video)
    job = output.resolve() / f'{slug(video.stem)}-{fingerprint[:12]}'
    job.mkdir(parents=True, exist_ok=True)
    with job_lock(job):
        manifest_path = job / 'manifest.json'
        if manifest_path.exists():
            manifest = read_json(manifest_path)
            if manifest.get('format_version') != 2:
                raise ValueError('旧草稿任务格式不兼容，请使用新的 --output 目录。')
        else:
            manifest = {**info, 'source_name': video.name, 'source_path': str(video),
                        'sha256': fingerprint, 'frames': [], 'format_version': 2}
        # Refresh media bounds for jobs prepared by older versions using container duration.
        manifest.update(info)
        manifest['source_path'] = str(video)
        write_json(manifest_path, manifest)
        if info['has_audio'] and not (job / 'audio.mp3').exists():
            temporary = job / 'audio.tmp.mp3'
            command(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(video),
                     '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'libmp3lame', '-b:a', '64k', str(temporary)])
            temporary.replace(job / 'audio.mp3')
        effective = max(interval, info['duration'] / max_frames)
        for i in range(max(1, math.ceil(info['duration'] / effective))):
            get_frame(job, i * effective)
        capture_tail(job, info['duration'])
        manifest = read_json(manifest_path)
        manifest['effective_interval'] = effective
        write_json(manifest_path, manifest)
    return job


def capture_tail(job: Path, duration: float) -> dict:
    requested = max(0, duration - .1)
    # Bounded end-only fallback for imprecise duration metadata / variable frame rate.
    # Each successful image keeps its own seek time and ID, never the failed timestamp.
    attempted = set()
    for margin in (.1, .25, .5, 1, 2):
        t = round(max(0, duration - margin), 3)
        if t in attempted:
            continue
        attempted.add(t)
        try:
            frame = get_frame(job, t)
        except FrameUnavailableError:
            continue
        manifest = read_json(job / 'manifest.json')
        manifest['tail_frame'] = {'id': frame['id'], 'requested_time': round(requested, 3),
                                  'time': frame['time'], 'used_fallback': t != round(requested, 3)}
        if manifest['tail_frame']['used_fallback']:
            warning = f'末尾 {requested:.3f}s 无可解码帧，末态参考改取 {frame["time"]:.3f}s；不是原请求时间的画面。'
            warnings = manifest.setdefault('media_warnings', [])
            if warning not in warnings:
                warnings.append(warning)
            print(warning, flush=True)
        write_json(job / 'manifest.json', manifest)
        return frame
    # This optional end reference must not discard already captured evidence.
    manifest = read_json(job / 'manifest.json')
    frames = [f for f in manifest['frames'] if f['time'] <= duration]
    if not frames:
        raise FrameUnavailableError('视频未能提取有效画面。')
    frame = max(frames, key=lambda f: f['time'])
    warning = f'无法补取末尾画面；最后可用截图为 {frame["time"]:.3f}s，最终状态需核对。'
    warnings = manifest.setdefault('media_warnings', [])
    if warning not in warnings:
        warnings.append(warning)
    manifest['tail_frame'] = {'id': frame['id'], 'requested_time': round(requested, 3),
                              'time': frame['time'], 'used_fallback': True}
    write_json(job / 'manifest.json', manifest)
    return frame


def audio_chunk(job: Path, start: float, duration: float) -> Path:
    chunk = job / 'audio_chunks' / f'{start:012.3f}-{duration:.3f}.wav'
    chunk.parent.mkdir(parents=True, exist_ok=True)
    if not chunk.exists():
        temporary = chunk.with_name(chunk.stem + '.tmp.wav')
        video = read_json(job / 'manifest.json')['source_path']
        command(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', str(start),
                 '-i', video, '-t', str(duration), '-vn', '-ac', '1', '-ar', '16000',
                 '-c:a', 'pcm_s16le', str(temporary)])
        temporary.replace(chunk)
    return chunk
