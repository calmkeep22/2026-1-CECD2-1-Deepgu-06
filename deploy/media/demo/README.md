# Portfolio demo video

Place the portfolio sample at `demo.mp4` on the media EC2 instance. The file is
mounted read-only into the media API container and is published only while a
portfolio visitor is active.

For copy-mode publishing, encode it as H.264 Baseline video without B-frames,
with optional AAC audio. WebRTC does not support H.264 streams that contain
B-frames:

```bash
ffmpeg -i input.mp4 -c:v libx264 -preset medium -tune zerolatency \
  -profile:v baseline -level 3.1 -bf 0 -pix_fmt yuv420p \
  -g 60 -keyint_min 60 -sc_threshold 0 -c:a aac -movflags +faststart demo.mp4
```

The demo publisher verifies the first video track with `ffprobe`. When copy
mode is enabled but the file is not H.264 or contains B-frames, it automatically
falls back to the WebRTC-safe transcoding settings above.

Do not commit footage containing identifiable people or sensitive data.
