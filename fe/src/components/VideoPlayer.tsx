import { useEffect, useRef } from "react";
import Hls from "hls.js";

interface Props {
  hlsUrl: string;
  mediaServerUrl: string;
  authToken: string;
  onReady?: () => void;
  onError?: (error: Error) => void;
}

const VideoPlayer = ({ hlsUrl, mediaServerUrl, authToken, onReady, onError }: Props) => {
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !hlsUrl) return;

    const fullUrl = `${mediaServerUrl}${hlsUrl}`;
    let retryTimer: number | null = null;
    let retryCount = 0;
    let cancelled = false;

    const clearRetry = () => {
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    if (Hls.isSupported()) {
      const hls = new Hls({
        xhrSetup: (xhr) => {
          xhr.setRequestHeader("Authorization", `Bearer ${authToken}`);
        },
        lowLatencyMode: true,
        backBufferLength: 0,
        maxBufferLength: 4,
        maxMaxBufferLength: 8,
        liveSyncDurationCount: 2,
        liveMaxLatencyDurationCount: 4,
      });
      hls.loadSource(fullUrl);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        retryCount = 0;
        if (video.duration === Infinity || isNaN(video.duration)) {
          video.currentTime = 1e10;
        }
        video.play().then(() => onReady?.()).catch((error) => onError?.(error));
      });
      hls.on(Hls.Events.LEVEL_LOADED, (_, data) => {
        if (data.details.live) {
          const liveEdge = data.details.totalduration - 2;
          if (video.currentTime < liveEdge) video.currentTime = liveEdge;
        }
      });
      hls.on(Hls.Events.ERROR, (_, data) => {
        if (!data.fatal || cancelled) return;

        if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
          clearRetry();
          const delayMs = Math.min(10_000, 1_000 * 2 ** Math.min(retryCount, 3));
          retryCount += 1;
          retryTimer = window.setTimeout(() => {
            retryTimer = null;
            if (!cancelled) hls.startLoad();
          }, delayMs);
          return;
        }

        if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
          retryCount += 1;
          hls.recoverMediaError();
          return;
        }

        onError?.(new Error(`HLS ${data.type}: ${data.details}`));
      });
      return () => {
        cancelled = true;
        clearRetry();
        hls.destroy();
      };
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = fullUrl;
      const handleLoaded = () => {
        video.play().then(() => onReady?.()).catch((error) => onError?.(error));
      };
      const handleError = () => onError?.(new Error("Native HLS playback failed"));
      video.addEventListener("loadedmetadata", handleLoaded);
      video.addEventListener("error", handleError);
      return () => {
        cancelled = true;
        clearRetry();
        video.removeEventListener("loadedmetadata", handleLoaded);
        video.removeEventListener("error", handleError);
        video.removeAttribute("src");
        video.load();
      };
    }
  }, [authToken, hlsUrl, mediaServerUrl, onError, onReady]);

  return (
    <video
      ref={videoRef}
      style={{ width: "100%", height: "100%", objectFit: "contain", background: "#000" }}
      muted
      playsInline
    />
  );
};

export default VideoPlayer;
