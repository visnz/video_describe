# Project guidance

- This is a standalone Python video-to-tutorial project. Read README.md and docs/DESIGN.md first.
- The user's preferred cloud provider is Alibaba Model Studio; use one locally configured key.
- Never print, commit, copy into an archive, or upload `.env`, API keys, private course videos, or `runs/` caches.
- Keep original transcripts unchanged. Domain knowledge cannot be substituted for source evidence.
- Preserve every analyzed window and step; a final overview must not replace the full tutorial.
- `observed` means supported by source material, not verified in Blender.
- Use synthetic data and mocked transports in automated tests. Cloud tests need user authorization.
- Run `python -m unittest discover -s tests -v` for logic changes; use `demo` to test FFmpeg and Markdown.
- Background Blender generation must use the fixed script and validated declarative data; do not execute model-generated Python automatically.
