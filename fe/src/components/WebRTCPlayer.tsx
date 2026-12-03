import { useEffect, useRef, useState } from "react";

interface Props {
  whepUrl: string;
  authToken: string;
  onConnected?: () => void;
  onError?: (error: Error) => void;
  playbackTimeoutMs?: number;
  diagnostics?: boolean;
}

interface StreamMetric {
  recordedAt: string;
  elapsedMs: number;
  ttffMs: number | null;
  connectionState: RTCPeerConnectionState;
  rttMs: number | null;
  bitrateKbps: number | null;
  packetLossPercent: number | null;
  jitterMs: number | null;
  fps: number | null;
  framesDropped: number | null;
  freezeCount: number | null;
  totalFreezeDurationMs: number | null;
  jitterBufferDelayMs: number | null;
  resolution: string;
}

interface PreviousCounters {
  timestamp: number;
  bytesReceived: number;
  packetsReceived: number;
  packetsLost: number;
}

const round = (value: number, digits = 1) => Number(value.toFixed(digits));

const WebRTCPlayer = ({
  whepUrl,
  authToken,
  onConnected,
  onError,
  playbackTimeoutMs = 15_000,
  diagnostics = false,
}: Props) => {
  const videoRef = useRef<HTMLVideoElement>(null);
  const pcRef = useRef<RTCPeerConnection | null>(null);
  const samplesRef = useRef<StreamMetric[]>([]);
  const [latest, setLatest] = useState<StreamMetric | null>(null);
  const [sampleCount, setSampleCount] = useState(0);
  const [diagnosticError, setDiagnosticError] = useState<string | null>(null);

  useEffect(() => {
    if (!whepUrl || !videoRef.current) return;

    const video = videoRef.current;
    const videoFrameApi = video as unknown as {
      requestVideoFrameCallback?: (callback: () => void) => number;
    };
    const pc = new RTCPeerConnection({ iceServers: [] });
    const abortController = new AbortController();
    const startedAt = performance.now();
    let ttffMs: number | null = null;
    let statsInterval: number | null = null;
    let previous: PreviousCounters | null = null;
    let cancelled = false;
    let failed = false;
    let sessionUrl: string | null = null;
    let disconnectTimer: ReturnType<typeof setTimeout> | null = null;
    pcRef.current = pc;
    samplesRef.current = [];
    setLatest(null);
    setSampleCount(0);
    setDiagnosticError(null);

    const markFirstFrame = () => {
      if (ttffMs === null) ttffMs = round(performance.now() - startedAt, 0);
    };

    const fail = (reason: unknown) => {
      if (cancelled || failed) return;
      failed = true;
      const error = reason instanceof Error ? reason : new Error(String(reason));
      console.error("[WebRTCPlayer] failed:", error);
      if (diagnostics) setDiagnosticError(error.message);
      onError?.(error);
    };

    pc.addTransceiver("video", { direction: "recvonly" });
    pc.addTransceiver("audio", { direction: "recvonly" });

    pc.ontrack = (event) => {
      video.srcObject = event.streams[0] ?? new MediaStream([event.track]);
      if (event.track.kind === "video" && videoFrameApi.requestVideoFrameCallback) {
        videoFrameApi.requestVideoFrameCallback.call(video, markFirstFrame);
      }
    };

    pc.onconnectionstatechange = () => {
      if (disconnectTimer) {
        clearTimeout(disconnectTimer);
        disconnectTimer = null;
      }

      if (pc.connectionState === "failed") {
        fail(new Error("WebRTC connection failed"));
      } else if (pc.connectionState === "disconnected") {
        disconnectTimer = setTimeout(() => {
          if (pc.connectionState === "disconnected") {
            fail(new Error("WebRTC connection remained disconnected"));
          }
        }, 5_000);
      }
    };

    const collectStats = async () => {
      if (!diagnostics || cancelled || pc.connectionState === "closed") return;

      try {
        const report = await pc.getStats();
        let inbound: RTCInboundRtpStreamStats | null = null;
        let candidatePair: RTCIceCandidatePairStats | null = null;

        report.forEach((stat) => {
          if (stat.type === "inbound-rtp" && !stat.isRemote && stat.kind === "video") {
            inbound = stat as RTCInboundRtpStreamStats;
          }
          if (stat.type === "candidate-pair" && stat.state === "succeeded" && stat.nominated) {
            candidatePair = stat as RTCIceCandidatePairStats;
          }
        });
        if (!inbound) return;

        const videoStats = inbound as RTCInboundRtpStreamStats & {
          framesPerSecond?: number;
          frameWidth?: number;
          frameHeight?: number;
          framesDropped?: number;
          freezeCount?: number;
          totalFreezesDuration?: number;
          jitterBufferDelay?: number;
          jitterBufferEmittedCount?: number;
        };
        const bytesReceived = videoStats.bytesReceived ?? 0;
        const packetsReceived = videoStats.packetsReceived ?? 0;
        const packetsLost = videoStats.packetsLost ?? 0;
        const elapsedSeconds = previous ? (videoStats.timestamp - previous.timestamp) / 1000 : 0;
        const receivedDelta = previous ? packetsReceived - previous.packetsReceived : 0;
        const lostDelta = previous ? Math.max(0, packetsLost - previous.packetsLost) : 0;
        const packetDelta = receivedDelta + lostDelta;
        const bitrateKbps = previous && elapsedSeconds > 0
          ? ((bytesReceived - previous.bytesReceived) * 8) / elapsedSeconds / 1000
          : null;
        const packetLossPercent = previous && packetDelta > 0
          ? (lostDelta / packetDelta) * 100
          : null;
        const jitterBufferDelayMs = videoStats.jitterBufferEmittedCount
          ? (videoStats.jitterBufferDelay ?? 0) / videoStats.jitterBufferEmittedCount * 1000
          : null;
        const pair = candidatePair as (RTCIceCandidatePairStats & { currentRoundTripTime?: number }) | null;

        previous = {
          timestamp: videoStats.timestamp,
          bytesReceived,
          packetsReceived,
          packetsLost,
        };

        const sample: StreamMetric = {
          recordedAt: new Date().toISOString(),
          elapsedMs: round(performance.now() - startedAt, 0),
          ttffMs,
          connectionState: pc.connectionState,
          rttMs: pair?.currentRoundTripTime != null ? round(pair.currentRoundTripTime * 1000) : null,
          bitrateKbps: bitrateKbps != null ? round(Math.max(0, bitrateKbps)) : null,
          packetLossPercent: packetLossPercent != null ? round(packetLossPercent, 2) : null,
          jitterMs: videoStats.jitter != null ? round(videoStats.jitter * 1000) : null,
          fps: videoStats.framesPerSecond != null ? round(videoStats.framesPerSecond) : null,
          framesDropped: videoStats.framesDropped ?? null,
          freezeCount: videoStats.freezeCount ?? null,
          totalFreezeDurationMs: videoStats.totalFreezesDuration != null
            ? round(videoStats.totalFreezesDuration * 1000)
            : null,
          jitterBufferDelayMs: jitterBufferDelayMs != null ? round(jitterBufferDelayMs) : null,
          resolution: videoStats.frameWidth && videoStats.frameHeight
            ? `${videoStats.frameWidth}x${videoStats.frameHeight}`
            : "-",
        };

        samplesRef.current = [...samplesRef.current.slice(-3599), sample];
        setLatest(sample);
        setSampleCount(samplesRef.current.length);
        window.dispatchEvent(new CustomEvent("deepgu:stream-metric", { detail: sample }));
      } catch (error) {
        if (!cancelled) {
          setDiagnosticError(error instanceof Error ? error.message : "통계 수집 실패");
        }
      }
    };

    const waitForIceGathering = () => new Promise<void>((resolve, reject) => {
      if (pc.iceGatheringState === "complete") {
        resolve();
        return;
      }

      const timeout = setTimeout(() => {
        pc.removeEventListener("icegatheringstatechange", handleChange);
        reject(new Error("ICE gathering timed out"));
      }, 5_000);
      const handleChange = () => {
        if (pc.iceGatheringState === "complete") {
          clearTimeout(timeout);
          pc.removeEventListener("icegatheringstatechange", handleChange);
          resolve();
        }
      };
      pc.addEventListener("icegatheringstatechange", handleChange);
    });

    const waitForPlayback = () => new Promise<void>((resolve, reject) => {
      if (!video.paused && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
        if (!videoFrameApi.requestVideoFrameCallback) markFirstFrame();
        resolve();
        return;
      }

      const timeout = setTimeout(() => {
        video.removeEventListener("playing", handlePlaying);
        reject(new Error("WebRTC playback timed out"));
      }, playbackTimeoutMs);
      const handlePlaying = () => {
        clearTimeout(timeout);
        video.removeEventListener("playing", handlePlaying);
        if (!videoFrameApi.requestVideoFrameCallback) markFirstFrame();
        resolve();
      };
      video.addEventListener("playing", handlePlaying);
    });

    (async () => {
      try {
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        await waitForIceGathering();

        const res = await fetch(whepUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/sdp",
            Accept: "application/sdp",
            Authorization: `Bearer ${authToken}`,
          },
          body: pc.localDescription?.sdp,
          signal: abortController.signal,
        });
        if (!res.ok) throw new Error(`WHEP ${res.status}`);
        const location = res.headers.get("Location");
        if (location) sessionUrl = new URL(location, whepUrl).toString();
        const sdp = await res.text();
        await pc.setRemoteDescription({ type: "answer", sdp });
        // Attach rejection handlers to both promises immediately. Otherwise a
        // playback timeout can be reported as an unhandled rejection while
        // play() is still waiting for the first decodable frame.
        await Promise.all([video.play(), waitForPlayback()]);
        if (!cancelled) {
          onConnected?.();
          if (diagnostics) {
            await collectStats();
            statsInterval = window.setInterval(collectStats, 1000);
          }
        }
      } catch (err) {
        if (!abortController.signal.aborted) fail(err);
      }
    })();

    return () => {
      cancelled = true;
      abortController.abort();
      if (disconnectTimer) clearTimeout(disconnectTimer);
      if (statsInterval !== null) window.clearInterval(statsInterval);
      const stream = video.srcObject;
      if (stream instanceof MediaStream) {
        stream.getTracks().forEach((track) => track.stop());
      }
      video.srcObject = null;
      pc.close();
      pcRef.current = null;
      if (sessionUrl) {
        fetch(sessionUrl, {
          method: "DELETE",
          headers: { Authorization: `Bearer ${authToken}` },
          keepalive: true,
        }).catch(() => {});
      }
    };
  }, [authToken, diagnostics, onConnected, onError, playbackTimeoutMs, whepUrl]);

  const downloadCsv = () => {
    if (samplesRef.current.length === 0) return;
    const columns: Array<keyof StreamMetric> = [
      "recordedAt", "elapsedMs", "ttffMs", "connectionState", "rttMs", "bitrateKbps",
      "packetLossPercent", "jitterMs", "fps", "framesDropped", "freezeCount",
      "totalFreezeDurationMs", "jitterBufferDelayMs", "resolution",
    ];
    const rows = samplesRef.current.map((sample) =>
      columns.map((column) => JSON.stringify(sample[column] ?? "")).join(",")
    );
    const blob = new Blob(["\uFEFF", columns.join(","), "\n", rows.join("\n")], {
      type: "text/csv;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `deepgu-webrtc-${new Date().toISOString().replace(/[:.]/g, "-")}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <>
      <video
        ref={videoRef}
        style={{ width: "100%", height: "100%", objectFit: "contain", background: "#000" }}
        autoPlay
        muted
        playsInline
      />
      {diagnostics && (
        <aside className="stream-diagnostics" aria-label="WebRTC 성능 측정">
          <div className="stream-diagnostics__header">
            <span>WebRTC 측정</span>
            <button type="button" onClick={downloadCsv} disabled={sampleCount === 0}>
              CSV ({sampleCount})
            </button>
          </div>
          {diagnosticError ? (
            <div className="stream-diagnostics__error">{diagnosticError}</div>
          ) : latest ? (
            <dl className="stream-diagnostics__grid mono">
              <div><dt>TTFF</dt><dd>{latest.ttffMs ?? "-"} ms</dd></div>
              <div><dt>RTT</dt><dd>{latest.rttMs ?? "-"} ms</dd></div>
              <div><dt>Bitrate</dt><dd>{latest.bitrateKbps ?? "-"} kbps</dd></div>
              <div><dt>Loss</dt><dd>{latest.packetLossPercent ?? "-"} %</dd></div>
              <div><dt>Jitter</dt><dd>{latest.jitterMs ?? "-"} ms</dd></div>
              <div><dt>FPS</dt><dd>{latest.fps ?? "-"}</dd></div>
              <div><dt>Dropped</dt><dd>{latest.framesDropped ?? "-"}</dd></div>
              <div><dt>Freezes</dt><dd>{latest.freezeCount ?? "-"}</dd></div>
              <div><dt>Buffer</dt><dd>{latest.jitterBufferDelayMs ?? "-"} ms</dd></div>
              <div><dt>Size</dt><dd>{latest.resolution}</dd></div>
            </dl>
          ) : (
            <div className="stream-diagnostics__waiting">첫 영상 패킷을 기다리는 중…</div>
          )}
        </aside>
      )}
    </>
  );
};

export default WebRTCPlayer;
