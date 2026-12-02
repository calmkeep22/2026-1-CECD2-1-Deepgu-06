import { useCallback, useEffect, useMemo, useState } from "react";
import { getMediaToken } from "../api/camera";
import VideoPlayer from "./VideoPlayer";
import WebRTCPlayer from "./WebRTCPlayer";

interface Props {
  cameraId: string;
  hlsUrl: string;
  mediaServerUrl: string;
  webrtcBaseUrl?: string;
  diagnostics?: boolean;
}

type PlaybackMode = "connecting" | "webrtc" | "hls" | "error";

const getStreamName = (hlsUrl: string) => {
  const match = hlsUrl.match(/\/live\/([^/?#]+)(?:\/|$)/);
  return match?.[1] ?? null;
};

interface PlaybackProps extends Omit<Props, "cameraId" | "webrtcBaseUrl"> {
  whepUrl: string | null;
  mediaToken: string;
}

const Playback = ({ hlsUrl, mediaServerUrl, whepUrl, mediaToken, diagnostics }: PlaybackProps) => {
  const [mode, setMode] = useState<PlaybackMode>(whepUrl ? "connecting" : "hls");

  const handleWebRTCConnected = useCallback(() => setMode("webrtc"), []);
  const handleWebRTCError = useCallback(() => setMode("hls"), []);
  const handleHLSError = useCallback(() => setMode("error"), []);

  const statusLabel: Record<PlaybackMode, string> = {
    connecting: "WebRTC 연결 중",
    webrtc: "WebRTC",
    hls: whepUrl ? "HLS 전환" : "HLS",
    error: "재생 오류",
  };

  return (
    <div style={{ position: "relative", width: "100%", height: "100%", background: "#000" }}>
      {(mode === "connecting" || mode === "webrtc") && whepUrl ? (
        <WebRTCPlayer
          whepUrl={whepUrl}
          authToken={mediaToken}
          onConnected={handleWebRTCConnected}
          onError={handleWebRTCError}
          diagnostics={diagnostics}
        />
      ) : (
        <VideoPlayer
          hlsUrl={hlsUrl}
          mediaServerUrl={mediaServerUrl}
          authToken={mediaToken}
          onError={handleHLSError}
        />
      )}
      <span
        style={{
          position: "absolute",
          right: 8,
          top: diagnostics ? 8 : undefined,
          bottom: diagnostics ? undefined : 8,
          padding: "2px 6px",
          borderRadius: 3,
          background: "rgba(0,0,0,.55)",
          color: mode === "error" ? "#fca5a5" : "rgba(255,255,255,.8)",
          fontSize: 10,
          pointerEvents: "none",
        }}
      >
        {statusLabel[mode]}
      </span>
    </div>
  );
};

const LiveVideoPlayer = ({ cameraId, hlsUrl, mediaServerUrl, webrtcBaseUrl = "", diagnostics = false }: Props) => {
  const [mediaToken, setMediaToken] = useState<string | null>(null);
  const [tokenError, setTokenError] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let refreshTimer: number | null = null;

    const refresh = async () => {
      try {
        const issued = await getMediaToken(cameraId);
        if (cancelled) return;
        setMediaToken(issued.token);
        setTokenError(false);
        const expiresAt = new Date(issued.expires_at).getTime();
        const refreshIn = Math.max(30_000, expiresAt - Date.now() - 120_000);
        refreshTimer = window.setTimeout(refresh, refreshIn);
      } catch (error) {
        if (cancelled) return;
        console.error("media token issuance failed", error);
        setTokenError(true);
      }
    };

    setMediaToken(null);
    setTokenError(false);
    void refresh();
    return () => {
      cancelled = true;
      if (refreshTimer !== null) window.clearTimeout(refreshTimer);
    };
  }, [cameraId]);

  const whepUrl = useMemo(() => {
    const streamName = getStreamName(hlsUrl);
    if (!webrtcBaseUrl || !streamName) return null;
    return `${webrtcBaseUrl.replace(/\/$/, "")}/live/${encodeURIComponent(streamName)}/whep`;
  }, [hlsUrl, webrtcBaseUrl]);

  if (tokenError) {
    return <div style={{ color: "rgba(255,255,255,.7)" }}>영상 접근 권한을 확인할 수 없습니다.</div>;
  }
  if (!mediaToken) {
    return <div style={{ color: "rgba(255,255,255,.7)" }}>영상 접근 권한 확인 중...</div>;
  }

  return (
    <Playback
      key={`${hlsUrl}:${whepUrl ?? "hls"}`}
      hlsUrl={hlsUrl}
      mediaServerUrl={mediaServerUrl}
      whepUrl={whepUrl}
      mediaToken={mediaToken}
      diagnostics={diagnostics}
    />
  );
};

export default LiveVideoPlayer;
