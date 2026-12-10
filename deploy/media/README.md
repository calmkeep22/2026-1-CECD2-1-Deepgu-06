# DeepGu 영상 성능 측정

## 1. 테스트 조건 고정

- 입력 영상: 1920x1080, 30 FPS, 2 Mbps, 밀리초 시계 또는 프레임 번호 오버레이
- 동시 시청자: 1명, 3명, 5명, 10명
- 시나리오당 10분, 각 시나리오 3회 반복
- 입력 장치, 클라이언트 장치, 브라우저 버전, 네트워크 환경 고정

## 2. 브라우저 지표

운영 스트리밍 페이지 URL 끝에 `?diagnostics=1`을 붙인다. 카메라를 선택하고 스트림을 시작하면 1초 간격으로 지표를 기록한다.

각 실험이 끝나면 **CSV** 버튼으로 TTFF, RTT, 수신 비트레이트, 구간 패킷 손실률, 지터, FPS, 드롭 프레임, 프리즈, 지터 버퍼 지연, 해상도를 내려받는다.

## 3. 미디어 서버 지표

미디어 EC2의 `deploy/media` 디렉터리에서 실행한다.

```bash
chmod +x collect-performance-stats.sh
sudo ./collect-performance-stats.sh 600 1 ./performance-results/viewers-1-run-1
```

9998 포트는 EC2의 loopback 주소에만 바인딩된다. 보안 그룹 인바운드에는 추가하지 않는다.
미디어 제어 API 9000 포트는 `MEDIA_API_BIND_ADDRESS`에 지정한 EC2 사설 IP에만 바인딩하고,
보안 그룹에서는 백엔드 EC2 보안 그룹만 소스로 허용한다. 모든 제어 요청은 HMAC 서명을 추가로 검증한다.
서명에 포함된 nonce는 `REDIS_URL`의 Redis에 TTL과 함께 원자적으로 기록한다. 운영에서는
모든 Media API 인스턴스가 같은 Redis를 사용해야 재전송 방지 상태가 공유된다.
스트림 등록 정보, 마지막 operation version, Backend 콜백 재시도 상태도 같은 Redis에 저장한다.
카메라별 분산 잠금과 TTL이 있는 callback claim으로 여러 Media API 인스턴스가 동일 상태 콜백을
동시에 전송하지 않게 한다. 동일한 MediaMTX를 제어하는 Media API 복제본은 반드시 같은 Redis를
사용해야 한다. MediaMTX 자체를 여러 호스트로 분산하는 경우에는 공용 Redis뿐 아니라 스트림 소유
호스트로 제어 요청을 라우팅하는 별도 구성이 필요하다.

- `docker-stats-*.csv`: 컨테이너별 CPU, 메모리, 네트워크/블록 I/O, 프로세스 수
- `mediamtx-metrics-*.prom`: 활성 경로·리더·바이트 카운터 등을 포함한 MediaMTX 지표
- `server-summary.json`: 컨테이너 CPU·메모리 평균/p95/최대, WebRTC 세션·리더 최댓값, 전송량·폐기 프레임 요약

브라우저 동시 접속 자동화와 GitHub Actions 실행 방법은 [`performance/README.md`](../../performance/README.md)를 참고한다. 수동 워크플로는 1·3·5명 시나리오를 각각 3회 순차 실행하고 결과를 artifact로 보관한다.

## 4. Glass-to-glass 지연

입력 영상의 시계와 브라우저 재생 화면이 한 프레임에 함께 나오도록 촬영한다. 실험당 30개 이상의 짝지은 표본으로 p50, p95, 최댓값을 구한다. 브라우저 TTFF는 재생 시작 지연이며 glass-to-glass 지연을 대신하지 않는다.
