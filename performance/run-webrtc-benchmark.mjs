import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright";

const frontendUrl = (process.env.FRONTEND_URL ?? "https://2026-1-cecd-2-1-deepgu-06.vercel.app").replace(/\/$/, "");
const apiUrl = (process.env.API_URL ?? "https://api.deepgu.cloud").replace(/\/$/, "");
const viewers = positiveInteger("VIEWERS", 1);
const durationSeconds = positiveInteger("DURATION_SECONDS", 60);
const runLabel = process.env.RUN_LABEL ?? `viewers-${viewers}-${new Date().toISOString().replace(/[:.]/g, "-")}`;
const outputDir = path.resolve(process.env.OUTPUT_DIR ?? path.join("results", runLabel));

function positiveInteger(name, fallback) {
  const value = Number(process.env[name] ?? fallback);
  if (!Number.isInteger(value) || value < 1) throw new Error(`${name} must be a positive integer`);
  return value;
}

async function requestJson(route, { method = "GET", token } = {}) {
  const response = await fetch(`${apiUrl}${route}`, {
    method,
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(method !== "GET" ? { "Content-Type": "application/json" } : {}),
    },
    ...(method !== "GET" ? { body: "{}" } : {}),
  });
  if (!response.ok) throw new Error(`${method} ${route} failed: ${response.status}`);
  return response.json();
}

function percentile(values, ratio) {
  const sorted = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (sorted.length === 0) return null;
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * ratio) - 1);
  return Number(sorted[index].toFixed(2));
}

function average(values) {
  const valid = values.filter(Number.isFinite);
  if (valid.length === 0) return null;
  return Number((valid.reduce((sum, value) => sum + value, 0) / valid.length).toFixed(2));
}

function csvEscape(value) {
  return JSON.stringify(value ?? "");
}

function toCsv(samples) {
  const columns = [
    "viewer", "recordedAt", "elapsedMs", "ttffMs", "connectionState", "rttMs",
    "bitrateKbps", "packetLossPercent", "jitterMs", "fps", "framesDropped",
    "freezeCount", "totalFreezeDurationMs", "jitterBufferDelayMs", "resolution",
  ];
  return [
    columns.join(","),
    ...samples.map((sample) => columns.map((column) => csvEscape(sample[column])).join(",")),
  ].join("\n");
}

await mkdir(outputDir, { recursive: true });

const sessions = [];
for (let viewer = 1; viewer <= viewers; viewer += 1) {
  const login = await requestJson("/api/auth/demo", { method: "POST" });
  sessions.push({ viewer, token: login.data.access_token });
}

const cameraList = await requestJson("/api/cameras", { token: sessions[0].token });
const cameraId = cameraList.data?.[0]?.cameraId;
if (!cameraId) throw new Error("The demo account has no assigned camera");

await requestJson(`/api/cameras/${encodeURIComponent(cameraId)}/stream/start`, {
  method: "POST",
  token: sessions[0].token,
});

const readyDeadline = Date.now() + 60_000;
let streamReady = false;
while (Date.now() < readyDeadline) {
  const status = await requestJson(`/api/cameras/${encodeURIComponent(cameraId)}/stream`, {
    token: sessions[0].token,
  });
  if (status.data.camera_status === "RUNNING") {
    streamReady = true;
    break;
  }
  await new Promise((resolve) => setTimeout(resolve, 2_000));
}
if (!streamReady) throw new Error("Demo stream did not become RUNNING within 60 seconds");

const browser = await chromium.launch({
  headless: true,
  args: ["--autoplay-policy=no-user-gesture-required"],
});

const pages = [];
try {
  for (const session of sessions) {
    const context = await browser.newContext();
    await context.addInitScript((token) => {
      localStorage.setItem("token", token);
      window.__DEEPGU_BENCHMARK_METRICS__ = [];
      window.addEventListener("deepgu:stream-metric", (event) => {
        window.__DEEPGU_BENCHMARK_METRICS__.push(event.detail);
      });
    }, session.token);

    const page = await context.newPage();
    await page.goto(`${frontendUrl}/stream?diagnostics=1`, { waitUntil: "domcontentloaded" });
    pages.push({ viewer: session.viewer, context, page });
  }

  const connectionResults = await Promise.allSettled(
    pages.map(({ page }) => page.waitForFunction(
      () => window.__DEEPGU_BENCHMARK_METRICS__?.length > 0,
      undefined,
      { timeout: 45_000 },
    )),
  );

  await new Promise((resolve) => setTimeout(resolve, durationSeconds * 1_000));

  const allSamples = [];
  for (const entry of pages) {
    const samples = await entry.page.evaluate(() => window.__DEEPGU_BENCHMARK_METRICS__ ?? []);
    const tagged = samples.map((sample) => ({ viewer: entry.viewer, ...sample }));
    allSamples.push(...tagged);
    await writeFile(path.join(outputDir, `viewer-${entry.viewer}.csv`), `${toCsv(tagged)}\n`, "utf8");
  }

  const connectedViewers = connectionResults.filter((result) => result.status === "fulfilled").length;
  const firstSamples = pages
    .map(({ viewer }) => allSamples.find(
      (sample) => sample.viewer === viewer && Number.isFinite(sample.ttffMs),
    ))
    .filter(Boolean);
  const summary = {
    runLabel,
    recordedAt: new Date().toISOString(),
    frontendUrl,
    cameraId,
    requestedViewers: viewers,
    connectedViewers,
    connectionSuccessPercent: Number(((connectedViewers / viewers) * 100).toFixed(2)),
    durationSeconds,
    sampleCount: allSamples.length,
    ttffMs: {
      p50: percentile(firstSamples.map((sample) => sample.ttffMs), 0.5),
      p95: percentile(firstSamples.map((sample) => sample.ttffMs), 0.95),
      max: percentile(firstSamples.map((sample) => sample.ttffMs), 1),
    },
    rttMs: {
      average: average(allSamples.map((sample) => sample.rttMs)),
      p95: percentile(allSamples.map((sample) => sample.rttMs), 0.95),
    },
    bitrateKbps: { average: average(allSamples.map((sample) => sample.bitrateKbps)) },
    packetLossPercent: {
      average: average(allSamples.map((sample) => sample.packetLossPercent)),
      p95: percentile(allSamples.map((sample) => sample.packetLossPercent), 0.95),
    },
    jitterMs: { average: average(allSamples.map((sample) => sample.jitterMs)) },
    fps: { average: average(allSamples.map((sample) => sample.fps)) },
    freezeCountMax: percentile(allSamples.map((sample) => sample.freezeCount), 1),
    framesDroppedMax: percentile(allSamples.map((sample) => sample.framesDropped), 1),
  };

  const markdown = `# ${runLabel}\n\n` +
    `- 측정 시각(UTC): ${summary.recordedAt}\n` +
    `- 요청/연결 시청자: ${viewers}/${connectedViewers}\n` +
    `- 측정 시간: ${durationSeconds}초\n` +
    `- TTFF p50/p95/max: ${summary.ttffMs.p50}/${summary.ttffMs.p95}/${summary.ttffMs.max} ms\n` +
    `- RTT 평균/p95: ${summary.rttMs.average}/${summary.rttMs.p95} ms\n` +
    `- 평균 비트레이트: ${summary.bitrateKbps.average} kbps\n` +
    `- 패킷 손실 평균/p95: ${summary.packetLossPercent.average}/${summary.packetLossPercent.p95} %\n` +
    `- 평균 지터/FPS: ${summary.jitterMs.average} ms / ${summary.fps.average}\n` +
    `- 최대 프리즈/드롭 프레임: ${summary.freezeCountMax}/${summary.framesDroppedMax}\n`;

  await writeFile(path.join(outputDir, "browser-summary.json"), `${JSON.stringify(summary, null, 2)}\n`, "utf8");
  await writeFile(path.join(outputDir, "browser-summary.md"), markdown, "utf8");
  console.log(markdown);

  if (connectedViewers !== viewers) process.exitCode = 1;
} finally {
  await Promise.all(pages.map(({ context }) => context.close()));
  await browser.close();
}
