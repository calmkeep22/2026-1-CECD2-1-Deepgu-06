# DeepGu WebRTC 자동 성능 벤치마크

Playwright로 독립 브라우저 컨텍스트를 열어 동시 시청자를 만들고, 실제 운영 데모의 WebRTC `getStats()` 결과를 CSV와 JSON으로 저장한다.

## 로컬 실행

```bash
cd performance
npm ci
npx playwright install chromium

VIEWERS=3 \
DURATION_SECONDS=60 \
RUN_LABEL=viewers-3-run-1 \
OUTPUT_DIR=results/viewers-3-run-1 \
npm run benchmark
```

기본 대상은 운영 Vercel 프론트와 `https://api.deepgu.cloud`이다. 다른 환경은 `FRONTEND_URL`, `API_URL`로 지정한다.

## GitHub Actions 실행

`WebRTC Performance Benchmark` 워크플로를 수동 실행하면 1명, 3명, 5명 시나리오를 각각 3회 순차 실행한다. 브라우저 CSV·요약과 미디어 EC2의 Docker/MediaMTX 요약을 artifact로 내려받을 수 있다.

GitHub-hosted runner의 네트워크를 사용하므로 절대적인 지연값보다 시청자 수 증가에 따른 변화와 서버 자원 증가를 비교한다. Glass-to-glass 지연은 별도의 시계 오버레이 촬영으로 측정한다.

## 해석 원칙

- TTFF는 재생 요청부터 첫 디코딩 프레임까지이며 glass-to-glass 지연이 아니다.
- 평균만 사용하지 않고 p50, p95, 최댓값을 함께 기록한다.
- 동일 입력 영상, 해상도, 비트레이트, EC2 유형, 리전에서 비교한다.
- 실패한 실행도 삭제하지 않고 원인과 함께 기록한다.
