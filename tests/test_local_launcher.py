from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from bili_describe.util import write_json
from bili_describe.web_queue import TaskQueue
from test_core import temporary
from scripts import restart_local


@unittest.skipUnless(os.name=='nt','Windows-only desktop launcher')
class LocalLauncherTests(unittest.TestCase):
    def prepare(self, root):
        (root/'.venv/Scripts').mkdir(parents=True)
        (root/'.venv/Scripts/python.exe').write_bytes(b'synthetic executable placeholder')
        write_json(root/'web-data/local-auth.json',{'admin_hash':'synthetic hash'})
        write_json(root/'web-data/local-processes.json',{'web':1234567})
        return TaskQueue(root/'web-data')

    def test_foreign_pid_is_never_stopped(self):
        original=Path.cwd();search=list(sys.path)
        try:
            with temporary() as folder:
                root=Path(folder);self.prepare(root)
                with patch.object(restart_local,'ROOT',root), \
                     patch.object(restart_local,'executable',return_value=root/'unrelated/python.exe'), \
                     patch('subprocess.run') as stop,patch('subprocess.Popen') as start:
                    with self.assertRaisesRegex(RuntimeError,'does not belong'):restart_local.main()
                    stop.assert_not_called();start.assert_not_called()
                os.chdir(original)
        finally:os.chdir(original);sys.path[:]=search

    def test_running_video_blocks_restart(self):
        original=Path.cwd();search=list(sys.path)
        try:
            with temporary() as folder:
                root=Path(folder);q=self.prepare(root);q.reserve('synthetic','video',{});q.claim()
                with patch.object(restart_local,'ROOT',root),patch('subprocess.run') as stop,patch('subprocess.Popen') as start:
                    with self.assertRaisesRegex(RuntimeError,'video is running'):restart_local.main()
                    stop.assert_not_called();start.assert_not_called()
                os.chdir(original)
        finally:os.chdir(original);sys.path[:]=search
