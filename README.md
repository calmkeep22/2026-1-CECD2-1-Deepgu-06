# Deepgu — VLM 기반 이상행동 분석 플랫폼
2026-1 종합설계2 딥지팀 — 영상 이상행동 감지 시스템

> **"CCTV 영상에서 이상행동을 실시간으로 감지합니다."**
> RTMP로 수집한 영상을 WebRTC로 저지연 전달하고, TSM과 InternVL2-8B(VLM)로
> 이상행동을 탐지·분류하여 관제 시스템에 제공하는 영상 분석 플랫폼입니다.

[포트폴리오 체험](https://2026-1-cecd-2-1-deepgu-06.vercel.app) · [운영 API 상태](https://api.deepgu.cloud/ready) · [배포 가이드](deploy/README.md) · [성능 측정 가이드](performance/README.md)

체험 버튼은 별도 회원가입이나 관리자 계정 공개 없이 제한된 데모 사용자와 샘플 카메라만 제공한다. 데모 publisher는 요청 시 시작되고 브라우저 heartbeat가 끊기면 자동 종료된다.

## 핵심 기술적 결과

| 문제 | 적용한 해결 | 확인 방법 |
|------|-------------|-----------|
| HLS 기반 재생의 약 8초 지연 | WebRTC 우선 재생, 장애 시 HLS fallback | 브라우저 TTFF·RTT·loss·jitter CSV |
| H.264 B-frame으로 WebRTC 세션 종료 | FFprobe 사전 검사 후 Baseline, `bf=0` 자동 변환 | 미디어 단위 테스트 및 MediaMTX 세션 로그 |
| DB 저장과 미디어 요청 사이의 유실·역전 | 버전이 있는 transactional outbox + 멱등 명령 + 훅/폴링 보정 | outbox·callback·상태 전이 테스트 |
| 익명 publish/read 허용 | 카메라별 publish 토큰과 사용자별 단기 read 토큰 분리 | 익명 HLS 401, 인증 HLS 200 스모크 테스트 |
| JWT URL 노출과 재연결 이벤트 유실 | Redis 일회용 SSE ticket + Redis Streams cursor replay | ticket 재사용·이벤트 replay 테스트 |
| 내부 API 위조·재전송 | 본문·경로를 포함한 HMAC 서명 + timestamp + 일회용 nonce | 서명 변조·replay 검사 |
| 수동 배포와 런타임 설정 노출 | GitHub OIDC → ECR → SSM 배포, 비밀값은 EC2에만 저장 | main 배포 워크플로와 운영 `/ready` 검사 |


## 전체 모델 파이프라인

```
실시간 영상
  → clip_generator.py     : 영상을 고정 길이 클립(16 frame, stride 8)으로 분할
  → TSM.predict()         : 클립별 이상행동 확률 산출 (ResNet + Temporal Shift Module)
  → scorer.py / filter.py : 확률 → 점수 변환 및 threshold 필터링
  → sampler.py            : 클립에서 keyframe 선택 (아래 참고)
  → InternVL2.predict()   : 선택된 keyframe으로 VLM 최종 이상행동 판정
  → results.json          : 결과 저장
```

## Keyframe 추출

이상행동 판정 전 클립에서 대표 frame을 선택하는 단계.
세 가지 방식을 구현하고 성능을 비교한다.

| 방식 | 클래스 | 설명 | 학습 필요 |
|------|--------|------|-----------|
| Phase 1 | `KeyframeSampler(model_path=None)` | K-means 시간 구간 + Motion proxy | 불필요 |
| Phase 2 | `KeyframeSampler(model_path=...)` | BiGRU FrameScorer (pseudo-label 학습) | 필요 |
| PGL-SUM | `PGLSumSampler(model_path=...)` | PGL-SUM + Anomaly Proxy (UCF-Crime scratch 학습) | 필요 |

### Phase 1 — Temporal Clustering + Motion
K-means로 clip을 N구간으로 나눠 시간적 커버리지를 확보하고, 각 구간에서 velocity·acceleration을 결합한 motion score가 높은 frame을 선택한다.

### Phase 2 — BiGRU FrameScorer (메인 선택기)
Phase 1 + InternVL2로 생성한 pseudo-label로 BiGRU 기반 FrameScorer를 학습한다. VLM이 잘 이해하는 frame을 직접 예측하도록 학습된다.

### PGL-SUM 
PGL-SUM (Global + Local Attention for Video Summarization) 구조에 Anomaly Proxy supervision을 결합해 UCF-Crime 데이터셋 2,150개 영상으로 scratch 학습한다.

```
학습 데이터 : UCF-Crime ResNet-50 2048-dim feature (h5)
Supervision : motion proxy gtscore (frame-level annotation 대용)
체크포인트  : PGL-SUM/Summaries/UCF/models/split0/best_model.pth
```

## 모듈 구성

| 디렉토리 | 역할 |
|----------|------|
| `AI/ai_pipeline/` | TSM + VLM 기반 이상행동 탐지 파이프라인 |
| `PGL-SUM/` | PGL-SUM 비디오 요약 모델 (keyframe selector 백본) |
| `BE/` | 인증·권한·카메라·이벤트·스트림 상태를 담당하는 FastAPI 서버 |
| `MEDIA/` | MediaMTX 제어, 상태 보정, 데모 publisher를 담당하는 FastAPI 서버 |
| `fe/` | WebRTC 우선/HLS fallback 관제 UI와 브라우저 성능 진단 |
| `deploy/` | 백엔드·미디어 2-EC2 Docker 배포 및 운영 스크립트 |
| `performance/` | Playwright 기반 동시 시청자 성능 벤치마크 |


<p>
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Python%203.11-009688?style=flat&logo=fastapi&logoColor=white">
  <img alt="VLM" src="https://img.shields.io/badge/VLM-InternVL2--8B-FF69B4?style=flat">
  <img alt="MySQL" src="https://img.shields.io/badge/MySQL-8.0-4479A1?style=flat&logo=mysql&logoColor=white">
  <img alt="AWS" src="https://img.shields.io/badge/AWS-EC2-FF9900?style=flat&logo=amazonaws&logoColor=white">
  <img alt="Vercel" src="https://img.shields.io/badge/Frontend-Vercel-000000?style=flat&logo=vercel&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-배포-2496ED?style=flat&logo=docker&logoColor=white">
</p>

---

## 👀 주요 기능

| 기능 | 설명 |
|------|------|
| **카메라 관리** | CCTV 카메라 등록·수정·삭제 및 상태 관리 |
| **저지연 스트리밍** | WebRTC 우선 재생, 연결 실패 시 HLS 자동 전환 |
| **미디어 접근 제어** | 카메라별 송출 토큰, 사용자·경로별 단기 시청 토큰 |
| **스트림 명령 신뢰성** | transactional outbox, 지수 backoff, dead 상태 격리, operation version으로 늦은 응답 차단 |
| **스트림 상태 보정** | MediaMTX 훅·콜백 재시도·폴링을 결합한 최종 상태 일치 및 세션 이력 |
| **이벤트 재연결 복구** | Redis Streams 이벤트 ID를 이용해 SSE 재연결 시 누락 구간 replay |
| **이상행동 탐지** | TSM 기반 1차 필터링 → VLM(InternVL2-8B) 정밀 분석 |
| **운영 자동화** | GitHub OIDC 기반 배포와 배포 후 실제 사용자 흐름 검증 |

---

## 🏗️ 시스템 아키텍처

```mermaid
flowchart LR
    Viewer[관제 사용자] -->|HTTPS| FE[Vercel React]
    FE -->|로그인 JWT / REST| BE[Backend EC2<br/>Caddy + FastAPI]
    BE --> DB[(MySQL)]
    BE -->|사설 IP · HMAC · outbox command| MA[Media API]

    Camera[OBS / CCTV] -->|RTMP + path-scoped publish token| MTX[Media EC2<br/>MediaMTX]
    FE -->|WHEP signaling + read token| MTX
    MTX -->|WebRTC SRTP / UDP 8189| Viewer
    MTX -. WebRTC 실패 시 HLS .-> FE
    MTX -->|HTTP auth action/path/token| MA
    MTX -->|online/offline hook| MA
    MA -->|서명된 callback| BE

    GH[GitHub Actions OIDC] --> ECR[AWS ECR]
    GH -->|SSM Run Command| BE
    GH -->|SSM Run Command| MTX
    ECR --> BE
    ECR --> MTX
```

### 인증 경계

- access JWT는 브라우저 메모리에만 보관하고, 회전형 refresh token은 HttpOnly·Secure 쿠키로 제한한다.
- 로그인 JWT와 미디어 토큰의 서명 키·용도를 분리한다.
- read 토큰은 15분 동안 지정된 `live/<stream-key>`의 `read`만 허용한다.
- publish 토큰은 지정된 카메라 경로의 `publish`만 허용하며 기본 30일 후 만료된다.
- MediaMTX API·metrics 포트는 Docker/호스트 내부에만 노출한다.
- Backend↔Media와 AI/Media→Backend 내부 요청은 body hash·method·path·timestamp·nonce를 HMAC으로 서명하고 재전송을 거부한다.
- DB·JWT·callback 비밀값은 GitHub가 아니라 각 EC2의 `.env.production`에 보관한다.

### 기술 스택

**Frontend**
- React 19, TypeScript, Vite, hls.js
- WebRTC `getStats()` 진단과 Vercel 배포

**Backend**
- FastAPI (Python 3.11, port 8000)
- SQLAlchemy, Alembic, MySQL, Redis
- 카메라 접근 정책, 미디어 토큰 발급, 스트림 상태·세션 관리

**Media**
- MediaMTX (RTMP ingest, WHEP/WebRTC, HLS fallback)
- FastAPI media control plane, FFmpeg/FFprobe
- online/offline hook + 3초 폴링 상태 보정

**AI Pipeline**
- TSM (Temporal Segment Networks) — 1차 이상행동 스코어링
- InternVL2-8B — VLM 기반 정밀 분류 (CUDA GPU 필요)
- 슬라이딩 윈도우: 16프레임, stride 8
- 이상행동 임계값: 0.4
- 대표 프레임 추출: 클립당 4프레임

**Infra**
- AWS EC2 2대(Backend / Media), ECR, SSM, S3
- Docker Compose, Caddy 자동 TLS, GitHub Actions OIDC
- UDP 8189 WebRTC ICE, RTMP 1935 ingest

---

## 📁 프로젝트 구조

```
├── BE/
│   ├── app/
│   │   ├── main.py              # 앱 진입점, 라우터 등록
│   │   ├── api/
│   │   │   ├── camera.py        # 카메라 CRUD
│   │   │   └── stream.py        # 스트림 시작/중지/상태
│   │   ├── services/
│   │   │   ├── camera_service.py
│   │   │   └── stream_service.py
│   │   ├── models/              # SQLAlchemy ORM
│   │   ├── schemas/             # Pydantic DTO
│   │   ├── clients/
│   │   │   └── media_server_client.py  # HLS 서버 연동
│   │   └── core/
│   │       ├── config.py        # 환경변수 (pydantic-settings)
│   │       ├── database.py
│   │       ├── enums.py         # 상태 머신 enum
│   │       └── exceptions.py
│   ├── requirements.txt
│   └── Dockerfile
│
├── MEDIA/                    # 미디어 제어 API, FFmpeg 데모 publisher
├── fe/                       # React 관제 UI, WebRTC/HLS player
├── deploy/                   # 2-EC2 운영 Compose·배포·측정 스크립트
├── performance/              # 동시 시청자 Playwright 벤치마크
└── AI/
    └── ai_pipeline/
        ├── pipeline/
        │   ├── main_pipeline.py   # 파이프라인 오케스트레이터
        │   ├── clip_generator.py  # 슬라이딩 윈도우 분절
        │   ├── scorer.py          # 이상행동 스코어링
        │   ├── filter.py          # 임계값 필터링
        │   └── sampler.py         # 대표 프레임 추출
        ├── models/
        │   ├── tsm/inference.py   # TSM 추론
        │   └── vlm/inference.py   # InternVL2-8B 추론
        └── scripts/               # 테스트 스크립트
```

---

## 🚀 실행 방법

### 사전 요구사항

- Python 3.11+
- Docker
- CUDA GPU (AI 파이프라인 VLM 추론용)
- MySQL 서버
- MediaMTX 및 미디어 API

### 백엔드

```bash
cd BE

# 환경변수 설정
cp .env.example .env
# .env 파일에 DB, Media Server 주소 설정

# 로컬 실행
pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --reload

# Docker 실행
docker build -t deepgu-be .
docker run --rm --env-file .env deepgu-be alembic upgrade head
docker run -p 8000:8000 --env-file .env deepgu-be
```

#### DB 마이그레이션

DB 스키마는 애플리케이션 시작 시 자동 생성하지 않고 Alembic으로 관리합니다. 명령은 `BE` 디렉토리에서 실행합니다.

신규 DB는 빈 데이터베이스를 만든 뒤 baseline부터 최신 revision까지 적용합니다.

```bash
cd BE
alembic upgrade head
alembic current
```

이미 운영 중인 기존 DB는 먼저 백업하고, 실제 테이블·컬럼·인덱스·제약조건이 baseline과 동일한지 확인한 경우에만 baseline revision을 등록합니다.

```bash
cd BE
alembic stamp 20261026_0001
alembic current
alembic upgrade head
```

`stamp`는 SQL을 실행하지 않습니다. 실제 스키마가 baseline과 다른 상태에서 실행하면 Alembic 기록과 DB가 불일치하므로 `stamp head`를 임의로 사용하지 마세요.

향후 ORM 모델 변경은 다음 순서로 반영합니다.

```bash
alembic revision --autogenerate -m "describe schema change"
# 생성된 versions/*.py의 upgrade/downgrade를 직접 검토
alembic upgrade head
alembic check
```

컬럼명 변경이 `DROP COLUMN` + `ADD COLUMN`으로 생성되거나, 기존 데이터가 있는 테이블에 `NOT NULL` 컬럼이 바로 추가될 수 있으므로 autogenerate 결과를 그대로 적용하면 안 됩니다. 데이터 삭제가 포함된 downgrade는 백업 없이 운영 DB에서 실행하지 마세요.

#### 로컬 테스트 환경

AWS 없이 MySQL, Redis, MediaMTX, 미디어 서버와 백엔드를 격리된 환경에서 실행할 수 있습니다. 통합 테스트는 이 환경에 RTMP 영상을 실제로 송출해 시작·정지 흐름을 처음부터 끝까지 확인하며, 백엔드나 미디어 서버를 바꾸는 PR마다 CI에서 실행됩니다. 송출 영상은 FFmpeg가 만들기 때문에 영상 파일이 필요 없습니다.

```bash
pip install -r tests/integration/requirements-test.txt
docker compose -f compose.test.yml up --build --wait
RUN_INTEGRATION_TESTS=1 python -m pytest tests/integration -v -s
```

Windows에서 로컬 MP4로 실행하려면 다음 스크립트를 사용합니다.

```powershell
.\scripts\run-stream-integration.ps1 -VideoPath "C:\videos\sample.mp4"
```

스크립트는 테스트 스택 기동, readiness 대기, FFmpeg publisher 실행, 백엔드-미디어 callback과 DB 상태 검증, HLS playlist 확인 및 환경 정리까지 수행합니다. 시작 API, Media·Backend의 `RUNNING` 전환, HLS 준비, 중지 API 지연시간도 함께 출력합니다. 실패한 컨테이너를 직접 확인하려면 `-KeepStack` 옵션을 사용합니다.

```powershell
.\scripts\run-stream-integration.ps1 `
  -VideoPath "C:\videos\sample.mp4" `
  -KeepStack
```

스택만 수동으로 실행하려면 다음 명령을 사용합니다.

```bash
docker compose -f compose.test.yml up --build -d
docker compose -f compose.test.yml ps
```

로컬 포트는 운영·개발 환경과 충돌하지 않도록 별도로 사용합니다.

- 백엔드: `http://localhost:18000`
- 미디어 서버: `http://localhost:19000`
- MySQL: `localhost:3307`
- MediaMTX RTMP: `localhost:11935`
- MediaMTX HLS: `http://localhost:18888`
- MediaMTX API: `http://localhost:19997`

컴포넌트별 테스트 의존성과 pytest 설정은 `BE/requirements-test.txt`, `MEDIA/requirements-test.txt`에 분리되어 있습니다. 테스트 파일은 각 컴포넌트의 `tests` 디렉토리에서 로컬과 CI가 자동 수집합니다.

```bash
cd BE
python -m venv venv
./venv/Scripts/python -m pip install -r requirements-test.txt
./venv/Scripts/python -m pytest

cd ../MEDIA
python -m venv venv
./venv/Scripts/python -m pip install -r requirements-test.txt
./venv/Scripts/python -m pytest
```

macOS와 Linux에서는 `venv/Scripts/python` 대신 `venv/bin/python`을 사용합니다.

테스트 스택 종료 시 임시 MySQL 데이터도 함께 제거합니다.

```bash
docker compose -f compose.test.yml --profile streaming down -v
```

### AI 파이프라인

```bash
cd AI/ai_pipeline

pip install -r requirements.txt

# 전체 파이프라인 실행
python pipeline/main_pipeline.py

# 개별 테스트
python scripts/test_clip_generator.py
python scripts/test_pipeline.py
```

---

## ⚙️ 환경변수

`BE/.env`에 아래 값을 설정하세요.

```env
APP_NAME=deepgu
APP_ENV=production
APP_HOST=0.0.0.0
APP_PORT=8000

DB_HOST=<DB_HOST>
DB_PORT=3306
DB_NAME=<DB_NAME>
DB_USER=<DB_USER>
DB_PASSWORD=<DB_PASSWORD>

MEDIA_SERVER_BASE_URL=http://localhost:9000
MEDIA_TOKEN_SECRET=<BACKEND_AND_MEDIA_SHARED_SECRET>
MEDIA_RTMP_BASE_URL=rtmp://localhost:1935
```

---

## 📡 API

| Method | Path | 설명 |
|--------|------|------|
| POST | `/api/cameras` | 카메라 등록 |
| GET | `/api/cameras` | 카메라 목록 조회 |
| GET | `/api/cameras/{cameraId}` | 카메라 단건 조회 |
| PATCH | `/api/cameras/{cameraId}` | 카메라 수정 |
| DELETE | `/api/cameras/{cameraId}` | 카메라 삭제 |
| POST | `/api/cameras/{camera_id}/stream/start` | 스트림 시작 |
| POST | `/api/cameras/{camera_id}/stream/stop` | 스트림 중지 |
| GET | `/api/cameras/{camera_id}/stream` | 스트림 상태 조회 |
| GET | `/api/cameras/{camera_id}/stream/sessions` | 세션 이력 (페이지네이션) |
| POST | `/api/cameras/{camera_id}/media-token` | 사용자 권한 기반 단기 시청 토큰 발급 |
| POST | `/api/cameras/{camera_id}/publish-token` | 관리자용 카메라 송출 토큰 발급 |
| POST | `/api/auth/demo` | 제한된 포트폴리오 체험 세션 발급 |
| POST | `/api/auth/refresh` | HttpOnly refresh token 회전 및 access token 재발급 |
| POST | `/api/auth/logout` | access/refresh 세션 폐기 |
| GET | `/api/audit-logs` | 관리자용 감사 로그 조회 |
| GET | `/api/ops/summary` | 관리자용 outbox 실패·로그인 실패 요약 |
| GET | `/health` | 생존 확인 |
| GET | `/ready` | 준비 확인 (DB 연결 체크) |

---

## 🔄 설계 패턴

- **서비스 레이어**: 모든 비즈니스 로직은 `*_service.py`에 위치, API 핸들러는 파싱·위임만 담당
- **의존성 주입**: DB 세션은 FastAPI `Depends(get_db)`로 주입
- **상태 머신**: `CameraStatus` / `StreamSessionStatus` enum으로 상태 전이 제어
- **Transactional outbox**: 원하는 상태와 미디어 명령을 같은 DB 트랜잭션으로 저장하고 별도 워커가 최소 한 번 전달
- **명령 멱등성·순서 보장**: operation ID/version으로 중복 실행과 늦게 도착한 start가 최신 stop을 덮는 문제 방지
- **실패 격리**: 제한된 지수 backoff 이후 `DEAD`로 격리하고 관리자 운영 요약에서 확인
- **상태 reconciliation**: MediaMTX 훅으로 즉시 반영하고 콜백 재시도·느린 폴링으로 누락 상태 보정
- **Append-only 감사 기록**: 인증·권한·카메라·스트림·이벤트 변경을 요청 ID와 함께 기록하고 애플리케이션에서 수정·삭제 차단
- **최소 권한 미디어 토큰**: action·path·만료 시간을 검증해 read와 publish 권한 분리
- **배포 검증**: 컨테이너 health check 이후 데모 로그인부터 인증 HLS까지 E2E smoke 수행

---

## 📊 성능 및 운영 검증

- 브라우저: TTFF, RTT, bitrate, packet loss, jitter, FPS, dropped frames, freeze, jitter buffer
- MediaMTX: WebRTC session/readers, outbound bytes, discarded frames
- EC2: 컨테이너 CPU·메모리·네트워크·프로세스 수
- 조건: 1·3·5명 동시 시청, 각 3회 반복, p50·p95·최댓값 기록

수동 측정은 [`deploy/media/README.md`](deploy/media/README.md), 자동 반복 실험은 [`performance/README.md`](performance/README.md)를 참고한다. GitHub Actions의 `WebRTC Performance Benchmark`는 브라우저와 미디어 EC2 지표를 같은 run label로 저장한다.

배포 워크플로는 운영 반영 후 다음 경로를 자동 확인한다.

```text
demo login → assigned camera → stream RUNNING → read token
→ anonymous HLS 401 → authenticated HLS 200
```

---

## 🤝 기여 방법

1. 이 레포를 Fork 합니다.
2. 새 브랜치를 생성합니다. (`git checkout -b feature/기능명`)
3. 변경사항을 커밋합니다. (`git commit -m "feat: 기능 설명"`)
4. 브랜치에 Push합니다. (`git push origin feature/기능명`)
5. Pull Request를 생성합니다.

---

## 📄 라이센스

This project is licensed under the MIT License.
