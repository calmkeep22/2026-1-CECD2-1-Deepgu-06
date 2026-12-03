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

`Multi-stream WebRTC Benchmark`는 운영 DB를 변경하지 않고 미디어 컨테이너 안에서 `load-*` 합성 RTMP publisher를 만든다. publisher는 WebRTC-safe H.264 파일을 재인코딩하지 않고 복사하므로 MediaMTX 전달 비용과 FFmpeg 인코딩 비용이 섞이지 않는다. 각 브라우저는 독립된 단기 read 토큰을 사용하고, 테스트 종료 시 publisher를 자동 정리한다.

| 시나리오 | 스트림 | 총 시청자 | 확인 목적 |
|---|---:|---:|---|
| `fanout-10` | 1 | 10 | 단일 스트림 fan-out |
| `cameras-3` | 3 | 3 | 다중 RTMP ingest/path |
| `cameras-5` | 5 | 5 | 카메라 수 증가 |
| `combined-3x5` | 3 | 15 | 카메라당 시청자 5명 |
| `combined-5x5` | 5 | 25 | 복합 부하 |

다중 스트림 워크플로의 기본 조건은 시나리오당 120초·2회다. 최초 연결뿐 아니라 전체 측정 구간의 80% 이상 샘플이 있고 모든 샘플의 연결 상태가 `connected`인 시청자만 안정 연결로 판정한다.

GitHub-hosted runner의 네트워크를 사용하므로 절대적인 지연값보다 시청자 수 증가에 따른 변화와 서버 자원 증가를 비교한다. Glass-to-glass 지연은 별도의 시계 오버레이 촬영으로 측정한다.

## 해석 원칙

- TTFF는 재생 요청부터 첫 디코딩 프레임까지이며 glass-to-glass 지연이 아니다.
- 평균만 사용하지 않고 p50, p95, 최댓값을 함께 기록한다.
- 동일 입력 영상, 해상도, 비트레이트, EC2 유형, 리전에서 비교한다.
- 실패한 실행도 삭제하지 않고 원인과 함께 기록한다.

## 운영 측정 결과 (2026-12-03)

[GitHub Actions run #47062805966](https://github.com/calmkeep22/2026-1-CECD2-1-Deepgu-06/actions/runs/47062805966)에서 1280×720, 약 2Mbps 데모 스트림을 60초씩, 각 조건 3회 측정했다.

### 브라우저 지표

| 동시 시청자 | 성공 연결 | TTFF p50 평균 | 실행별 p95 최댓값 | RTT 평균 | 시청자당 평균 bitrate | 평균 손실률 | 최대 freeze |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 3/3 | 3,220ms | 3,443ms | 161.4ms | 2,023.0kbps | 0% | 0 |
| 3 | 9/9 | 2,765ms | 3,678ms | 179.6ms | 2,023.0kbps | 0% | 0 |
| 5 | 15/15 | 2,545ms | 3,572ms | 161.2ms | 2,022.4kbps | 0% | 0 |

### 미디어 서버 지표

| 동시 시청자 | MediaMTX 평균 CPU | 실행별 CPU p95 최댓값 | 평균 메모리 | 최대 WebRTC 세션 |
|---:|---:|---:|---:|---:|
| 1 | 1.73% | 3.00% | 40.4MiB | 1 |
| 3 | 3.86% | 5.88% | 50.6MiB | 3 |
| 5 | 5.48% | 8.13% | 59.4MiB | 5 |

5명까지 모든 연결이 성공했고 패킷 손실과 freeze가 관측되지 않았다. 시청자 증가에 따라 MediaMTX CPU는 약 1.7%에서 5.5%로, 메모리는 약 40MiB에서 59MiB로 증가했지만 현재 구간에서는 자원 병목이 나타나지 않았다. TTFF가 시청자 수에 따라 단조 증가하지 않았으므로, 과거 수동 측정의 `1명 1초 → 5명 4초`를 현재 시스템의 결론으로 사용하지 않는다.

이 값은 GitHub-hosted runner에서 측정한 재생 시작·전송 품질 지표이며 카메라 촬영부터 화면 표시까지의 glass-to-glass 지연은 아니다. 원본 CSV와 JSON artifact는 해당 Actions run에 30일간 보관된다.
