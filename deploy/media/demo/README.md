# Portfolio demo video

Place the portfolio sample at `demo.mp4` on the media EC2 instance. The file is
mounted read-only into the media API container and is published only while a
portfolio visitor is active.

For copy-mode publishing, encode it as H.264 video with optional AAC audio:

```bash
ffmpeg -i input.mp4 -c:v libx264 -preset medium -pix_fmt yuv420p \
  -g 60 -keyint_min 60 -sc_threshold 0 -c:a aac -movflags +faststart demo.mp4
```

Do not commit footage containing identifiable people or sensitive data.
