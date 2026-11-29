from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import shutil
import sys
import urllib.parse
from pathlib import Path

from . import __version__
from .media import VIDEO_EXTENSIONS, prepare, probe
from .pipeline import redact_error, run_video
from .render import render_document
from .util import load_env, natural_key, read_json, write_json, write_text


def parser() -> argparse.ArgumentParser:
    app = argparse.ArgumentParser(description='将本地软件教程视频转成有来源的复现资料。')
    app.add_argument('--version', action='version', version=__version__)
    app.add_argument('--env-file', type=Path, default=Path('.env'))
    sub = app.add_subparsers(dest='command', required=True)
    doctor = sub.add_parser('doctor', help='检查本地环境，不调用云端')
    doctor.add_argument('--json', action='store_true')
    sub.add_parser('models', help='查看本地模型与免费额度快照，不调用云端')
    web = sub.add_parser('serve', help='启动本地 Web API，不执行视频任务')
    web.add_argument('--host', default='127.0.0.1')
    web.add_argument('--port', type=int, default=8765)
    web.add_argument('--local',action='store_true',help='本机免登录模式，只能绑定loopback地址')
    worker = sub.add_parser('worker', help='独立执行全局单任务队列')
    worker.add_argument('--once', action='store_true')
    worker.add_argument('--local',action='store_true',help='配合serve --local，使用同一本地目录')
    sub.add_parser('hash-password', help='交互生成 Web 口令哈希，不保存明文')
    users=sub.add_parser('users',help='私有用户代码管理（不调用云端）')
    actions=users.add_subparsers(dest='users_action',required=True)
    generate=actions.add_parser('generate')
    generate.add_argument('--names',nargs='+',default=['安比','妮可','比利','猫又','可琳'])
    generate.add_argument('--daily-limit',type=int,default=2)
    generate.add_argument('--daily-limits',type=int,nargs='+',help='与角色前缀一一对应；0表示不限')
    generate.add_argument('--output',type=Path,required=True)
    generate.add_argument('--export',type=Path,required=True)
    load=actions.add_parser('import');load.add_argument('--file',type=Path,required=True)
    actions.add_parser('list')
    edit=actions.add_parser('set');edit.add_argument('id');edit.add_argument('--daily-limit',type=int)
    flags=edit.add_mutually_exclusive_group();flags.add_argument('--disable',action='store_true');flags.add_argument('--enable',action='store_true')
    plan = sub.add_parser('plan', help='只查看时长和粗略请求量，不收费')
    plan.add_argument('input', type=Path)
    pre = sub.add_parser('prepare', help='只在本地提取 MP3 和截图')
    pre.add_argument('video', type=Path)
    pre.add_argument('--output', type=Path, default=Path('runs'))
    pre.add_argument('--interval', type=float, default=30)
    for name, label in (('run', '处理单个视频'), ('course', '按自然顺序处理课程文件夹')):
        command = sub.add_parser(name, help=label)
        command.add_argument('input', type=Path)
        command.add_argument('--output', type=Path, default=Path('runs'))
        command.add_argument('--mode', choices=('rough', 'detailed', 'both'), default='rough')
        command.add_argument('--profile', choices=('tutorial', 'narrative'), default='tutorial',
                             help='内容类型：教程 / 叙事（案件、剧情）')
        command.add_argument('--asr', choices=('auto', 'captions', 'bailian', 'visual'), default='auto',
                             help='visual 仅看画面，跳过语音识别（适用于静音/配乐演示）')
        command.add_argument('--software', default='blender', help='软件上下文，如 blender、speedtree、generic；非 Blender 不套用其节点规则')
        command.add_argument('--no-ai', action='store_true', help='仅整理已有字幕与截图，不生成 AI 教程')
        command.add_argument('--window', type=float, default=90)
        command.add_argument('--frame-interval', type=float, help='抽帧间隔秒；visual 默认3秒，快速演示可设1–2秒，图像用量随之增加')
        command.add_argument('--max-calls', type=int, default=160, help='本次运行（整套课程共用）的云请求上限')
        command.add_argument('--billing-policy', choices=('warn', 'free-only'), help='非免费时提示继续 / 只允许登记有效免费额度的模型')
        command.add_argument('--refresh', action='store_true', help='强制重做云调用，会重新收费')
        command.add_argument('--context', type=Path, help='补充背景文字，不能作为视频证据')
        command.add_argument('--glossary', type=Path, help='自定义术语 JSON')
        command.add_argument('--ocr', action='store_true', help='额外运行可选的本地 OCR')
        command.add_argument('--no-refine', action='store_true', help='详细版省略第二次画面复核')
        if name == 'run':
            command.add_argument('--captions', type=Path)
            command.add_argument('--source-url', default='', help='原 B 站链接，用于时间跳转')
        else:
            command.add_argument('--limit', type=int)
    demo = sub.add_parser('demo', help='合成测试视频，零云调用生成两档示例')
    demo.add_argument('--output', type=Path, default=Path('runs'))
    render = sub.add_parser('render', help='从已分析 JSON 重新生成 Markdown，不调用云端')
    render.add_argument('job', type=Path)
    render.add_argument('--mode', choices=('rough', 'detailed'), default='detailed')
    render.add_argument('--profile', choices=('tutorial', 'narrative'), default='tutorial')
    render.add_argument('--reproduction-spec', type=Path, help='导入人工回查的复现规格 JSON；离线校验并更新默认入口')
    download = sub.add_parser('download', help='通过可选 yt-dlp 下载单个 B站视频')
    download.add_argument('url')
    download.add_argument('--output', type=Path, default=Path('inputs'))
    practice = sub.add_parser('practice', help='用固定脚本生成基础练习 .blend，独立后台运行')
    practice.add_argument('--spec', type=Path, default=Path('examples/practice.json'))
    practice.add_argument('--output', type=Path, default=Path('runs/practice/practice.blend'))
    return app


def videos(path: Path) -> list[Path]:
    if path.is_file():
        return [path.resolve()]
    if not path.is_dir():
        raise ValueError(f'找不到文件或目录：{path}')
    return sorted((p.resolve() for p in path.rglob('*') if p.suffix.lower() in VIDEO_EXTENSIONS), key=natural_key)


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    load_env(args.env_file)
    try:
        if args.command == 'users':
            from .web_users import command
            command(args)
            return 0
        if args.command == 'hash-password':
            import getpass
            from werkzeug.security import generate_password_hash
            value = getpass.getpass('Web password (12+ characters): ')
            if len(value) < 12 or value != getpass.getpass('Confirm password: '):
                raise ValueError('口令太短或两次不一致。')
            print(generate_password_hash(value))
            return 0
        if args.command == 'serve':
            from .web import serve
            serve(args.host,args.port,local_mode=args.local)
            return 0
        if args.command == 'worker':
            from .web_worker import main as worker_main
            worker_main(args.once,local_mode=args.local)
            return 0
        if args.command == 'models':
            from .billing import ModelPolicy
            policy = ModelPolicy(Path('runs'))
            for role, name in (('asr', os.environ.get('ASR_MODEL', 'qwen-audio-3.1-asr-flash')),
                               ('vision', os.environ.get('VISION_MODEL', 'qwen4-max')),
                               ('text', os.environ.get('WRITER_MODEL', 'qwen4-max'))):
                print(json.dumps({'role': role, 'primary': name, 'quota_snapshot': policy.state(name),
                    'expires_at': policy.models.get(name, {}).get('expires_at'),
                    'candidates': policy.candidates(role, name), 'note': '本地快照，不是实时余额；用完即停由控制台开启。'}, ensure_ascii=False))
            return 0
        elif args.command == 'doctor':
            result = {'python': sys.version.split()[0], 'ffmpeg': bool(shutil.which('ffmpeg')),
                      'ffprobe': bool(shutil.which('ffprobe')),
                      'pillow': importlib.util.find_spec('PIL') is not None,
                      'api_key_configured': bool(os.environ.get('DASHSCOPE_API_KEY')),
                      'rapidocr': importlib.util.find_spec('rapidocr') is not None,
                      'yt_dlp': importlib.util.find_spec('yt_dlp') is not None,
                      'blender_configured': bool(os.environ.get('BLENDER_EXE') or shutil.which('blender'))}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result['ffmpeg'] and result['ffprobe'] and result['pillow'] else 1
        if args.command == 'prepare':
            print(prepare(args.video, args.output, args.interval))
        elif args.command == 'plan':
            items = videos(args.input)
            for video in items:
                data = probe(video)
                print(json.dumps({'video': video.name, 'minutes': round(data['duration'] / 60, 1),
                    'asr_chunks_if_needed': math.ceil(data['duration'] / 180),
                    'rough_analysis_calls': math.ceil(data['duration'] / 90) + 1,
                    'detailed_analysis_min_calls': math.ceil(data['duration'] / 90) * 2 + 1,
                    'note': '不含重试；详细版步骤较多时复核会增加请求。实际费用取决于 token 和音频计费。'}, ensure_ascii=False))
        elif args.command == 'demo':
            from .demo import run_demo
            print(run_demo(args.output))
        elif args.command == 'render':
            prefix = 'narrative-' if args.profile == 'narrative' else ''
            document = read_json(args.job / f'{prefix}{args.mode}.json')
            if args.reproduction_spec:
                if args.profile != 'tutorial':
                    raise ValueError('复现规格仅用于教程。')
                from .reproduction import build_handoff, evidence_index
                spec = read_json(args.reproduction_spec)
                document['reproduction_observations'] = spec
                document['reproduction'] = build_handoff(spec, evidence_index(args.job), document.get('software', 'blender'))
                write_json(args.job / f'{prefix}{args.mode}.json', document)
            print(render_document(args.job, document, args.mode))
            if document.get('reproduction') and args.mode == 'detailed':
                print(render_document(args.job, document, 'rough'))
        elif args.command == 'download':
            from .util import command
            parsed = urllib.parse.urlsplit(args.url)
            if parsed.scheme != 'https' or parsed.hostname not in ('www.bilibili.com', 'bilibili.com', 'b23.tv'):
                raise ValueError('download 仅接受 HTTPS 的 B站视频链接。')
            if importlib.util.find_spec('yt_dlp') is None:
                raise ValueError('请先安装下载组件：python -m pip install -e ".[download]"')
            args.output.mkdir(parents=True, exist_ok=True)
            print(command([sys.executable, '-m', 'yt_dlp', '--no-playlist', '--write-subs',
                '--write-auto-subs', '--sub-langs', 'all', '--merge-output-format', 'mp4',
                '-o', str(args.output / '%(id)s' / '%(title).100B.%(ext)s'), args.url]))
        elif args.command == 'practice':
            from .practice import build_practice
            print(build_practice(args.spec, args.output))
        else:
            if args.billing_policy:
                os.environ['BILLING_POLICY'] = args.billing_policy
            if args.max_calls < 1:
                raise ValueError('--max-calls 必须大于0。')
            source_url = getattr(args, 'source_url', '')
            if source_url and urllib.parse.urlsplit(source_url).scheme not in ('https', 'http'):
                raise ValueError('--source-url 必须为网页 URL。')
            options = dict(output=args.output, mode=args.mode, provider=args.asr,
                no_ai=args.no_ai, window=args.window, max_calls=args.max_calls, refresh=args.refresh,
                context=args.context.read_text(encoding='utf-8-sig') if args.context else '',
                terms_path=args.glossary, ocr=args.ocr, do_refine=not args.no_refine, profile=args.profile,
                software=args.software, frame_interval=args.frame_interval)
            if args.command == 'run':
                run_video(args.input, captions=args.captions, source_url=source_url, **options)
            else:
                selected = videos(args.input)
                if args.limit is not None:
                    if args.limit < 1:
                        raise ValueError('--limit 必须大于0。')
                    selected = selected[:args.limit]
                if not selected:
                    raise ValueError('课程目录中未找到支持的视频文件。')
                results, budget = [], {'calls': 0, 'hits': 0}
                args.output.mkdir(parents=True, exist_ok=True)
                for i, video in enumerate(selected, 1):
                    print(f'课程 {i}/{len(selected)}：{video.name}', flush=True)
                    try:
                        job = run_video(video, budget=budget, **options)
                        results.append({'video': video.name, 'state': 'completed', 'job': job.name})
                    except Exception as exc:
                        results.append({'video': video.name, 'state': 'failed', 'error': redact_error(exc)})
                    write_json(args.output / 'course.json', {'lessons': results, 'budget': budget})
                    if budget['calls'] >= args.max_calls:
                        break
                lines = ['# 课程目录', '', '按文件名自然排序；跨课资产与依赖仍需核对。', '']
                filename = 'notes.md' if args.no_ai else ('summary.md' if args.mode == 'rough' else 'tutorial.md')
                if not args.no_ai and args.profile == 'narrative':
                    filename = 'narrative-summary.md' if args.mode == 'rough' else 'narrative.md'
                for row in results:
                    if row['state'] == 'completed':
                        link = urllib.parse.quote(f'{row["job"]}/{filename}')
                        lines.append(f'- [{row["video"]}]({link})')
                    else:
                        lines.append(f'- {row["video"]}：失败，{row["error"]}')
                if len(results) < len(selected):
                    lines += ['', f'达到请求上限，尚有 {len(selected) - len(results)} 课未处理。']
                write_text(args.output / 'index.md', '\n'.join(lines) + '\n')
                if any(r['state'] == 'failed' for r in results) or len(results) < len(selected):
                    return 1
        return 0
    except KeyboardInterrupt:
        print('已停止。完成的片段已缓存；确认进程退出后可重新运行。', file=sys.stderr)
        return 130
    except Exception as exc:
        print('错误：' + redact_error(exc), file=sys.stderr)
        return 1
