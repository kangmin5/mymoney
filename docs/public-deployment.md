# MyMoney 공개 데모 운영

대상: `mk-home-server`, `/home/mk/Projects/mymoney-demo`, `https://www.utosoftware.com`.

사용자가 2026-12-11 순차 배포를 요청한 범위다. 기존 Caddy, mylife, mkmoney 서비스와 개인 DB는 수정하지 않는다.

## 구성

- `compose.public.yml`: 전용 `mymoney-demo` 프로젝트, 전용 `172.30.231.0/24` 네트워크.
- 앱은 Docker 내부 `app:8765`에서만 수신하며 호스트 포트를 게시하지 않는다.
- 공개 모드에서는 `/appdata/seed.sqlite3`에 서버에서 합성 생성한 자료만 사용한다.
- 방문자별 임시 DB는 `/visitors`의 128MB tmpfs에 생성한다. 최대 50개, 각 2시간 후 만료된다. 다른 요청이 사용 중인 DB는 정리하지 않는다.
- 분류·개별 지정·메모는 방문자의 복사본만 변경하며, 합성 원본 DB와 다른 방문자의 데이터는 바뀌지 않는다.
- 개인 DB·메일 인증·내보내기 암호·기존 서비스 볼륨을 마운트하지 않는다. 실제 수집·기기 API도 차단한다.
- 이미지 빌드에서는 소스·lockfile만 허용한다. `/data/`, `/secrets/`, `.env`, 개인 설정은 빌드에 포함하지 않는다.
- 공개 URL은 HTTPS로 강제하고 쿠키에는 Secure·HttpOnly·SameSite=Strict를 적용한다.
- 앱은 worker 1개로 실행한다. 외부 프록시 헤더는 전용 connector IP만 신뢰한다.
- Python·uv·cloudflared 이미지는 확인한 digest로 고정한다.

## 내부 앱 실행

서버의 프로젝트 폴더에서:

```bash
docker compose -f compose.public.yml build app
docker compose -f compose.public.yml up -d app
docker compose -f compose.public.yml ps
```

내부 healthcheck는 `/api/health`를 사용한다. 데이터 API는 먼저 페이지에 접속해 방문자 세션을 발급받아야 한다.

## Cloudflare 관리 인증

서버의 `/home/mk/.config/mymoney/cloudflare-api-token` 파일을 사용한다. 내용은 API 토큰 하나이며 소유자만 읽는 권한 600으로 저장한다. 토큰을 소스·채팅·명령 인수·로그에 넣지 않는다.

권한은 해당 계정의 Cloudflare Tunnel 편집, `utosoftware.com` Zone의 DNS 편집 및 Zone 읽기다. 기존 서비스의 connector 실행용 토큰은 새 Tunnel/DNS를 관리하는 API 토큰이 아니다.

## 연결 순서

```bash
python3 deploy/cloudflare_publish.py prepare
docker compose -f compose.public.yml --profile public up -d tunnel
python3 deploy/cloudflare_publish.py publish
```

`prepare`는 전용 Tunnel과 `www.utosoftware.com → http://app:8765` ingress를 준비하고, connector 토큰을 `secrets/tunnel-token`에 600 권한으로 저장한다. 기존 www DNS나 이름이 같은 다른 Tunnel이 있으면 덮어쓰지 않고 중단한다.

`publish`는 Tunnel이 healthy일 때만 www에 proxied CNAME을 생성한다. 루트 도메인과 다른 호스트명은 변경하지 않는다. 상태 파일은 `runtime/cloudflare-state.json`이며 토큰 값을 포함하지 않는다. Connector는 서버 사용자 UID/GID로 실행해 비밀 파일을 읽는다. 기본값은 1000:1000이다.

## 검증

- 외부 HTTPS 접속, 6개 메뉴 URL, JS/CSS 응답과 호스트·Origin 검사.
- 새 방문자 두 명의 분류·메모 변경이 서로 섞이지 않는지 확인.
- 가상 거래 1,354건, 마지막 순자산 15억 원, 최신 거래 5건.
- 원본 합성 DB가 변경되지 않고 실제 수집 API가 차단되는지 확인.
- HTTP 접속 시 HTTPS 리다이렉트 및 Secure 쿠키 확인.
- 시크릿 창 또는 다른 기기의 독립 세션 확인.

## 중지와 복구

```bash
docker compose -f compose.public.yml --profile public stop
```

이 명령은 MyMoney 컨테이너만 중지한다. 기존 서비스와 DB는 건드리지 않는다. 장애 복구 시 named volume을 삭제하지 말고 로그와 `runtime/cloudflare-state.json`을 먼저 확인한다. 공개 연결을 철회할 때도 상태 파일에 기록된 MyMoney의 www 레코드와 전용 Tunnel만 대상으로 한다.

앱 재시작 후 방문자 편집은 초기화될 수 있다. 이 공개판은 보존용 가계부가 아닌 가상 데이터 체험판이다.

## 현재 적용: 대시보드에서 만든 Tunnel + 서버 connector

사용자가 Cloudflare 대시보드에서 `mymoney-demo` Tunnel을 만들고 서버에 `cloudflared.service`로 연결했다. 이 서버 서비스가 연결하는 Tunnel은 `acf4e9c4-1d9c-410c-9351-a89c5bcad5da`이다. 앱은 기존 전용 Docker 구성으로 실행한다.

현재 관리용 API 토큰은 DNS 조회가 가능하지만 Tunnel 관리 요청은 403이다. 따라서 대시보드에서 직접 공개 경로를 추가하는 방식으로 진행한다. 위의 자동 `prepare`/`publish` 명령은 현재 연결 절차에는 사용하지 않는다. 기존 Tunnel 세 개는 수정하지 않는다.

- Cloudflare: Networking → Tunnels → mymoney-demo → Routes → Add route → Published application
- Hostname: `www.utosoftware.com`, Path 비움
- Service URL: `http://172.30.231.2:8765`
- 앱은 host connector에서 들어오는 전용 Docker gateway `172.30.231.1`의 프록시 헤더도 명시적으로 신뢰한다.
- 내부 origin에서 Host와 HTTPS 전달 헤더를 적용했을 때 HTTP 200, 가상 데이터 표시, Secure 쿠키를 확인했다.
- Docker용 추가 connector는 시작하지 않는다. 현재 연결에는 사용자 설치 `cloudflared.service`를 사용한다.

대시보드의 공개 경로 저장은 해당 호스트명의 DNS CNAME도 자동 생성한다. 실제 공개 완료는 외부 HTTPS 검증 후 판단한다. MyMoney 앱만 중지하려면 `docker compose -f compose.public.yml stop app`을 사용한다. 시스템 connector는 다른 용도로 재사용되었는지 확인하지 않고 중지하거나 제거하지 않는다.

## 공개 완료 검증 (2026-12-11)

공개 주소: https://www.utosoftware.com

대시보드에서 추가한 공개 경로와 proxied CNAME이 `acf4e9c4-1d9c-410c-9351-a89c5bcad5da.cfargotunnel.com`으로 연결된 것을 확인했다. 외부 HTTPS 인증서 검증을 유지한 상태로 다음을 검증했다.

- 6개 메뉴 및 JavaScript·CSS 응답 정상
- 가상 데이터 표시, 거래 1,354건, 마지막 순자산 15억 원, 최신 거래 5건
- 로그인 없는 두 개의 독립 쿠키 세션에서 분류·메모 편집 분리
- 실제 수집 API 차단, 다른 Origin의 수정 차단
- Secure·HttpOnly·SameSite 쿠키와 no-store 응답
- 서버에서 일반 DNS 조회를 통한 공개 URL healthcheck 정상

검증 초기 Mac의 시스템 DNS에는 이전 NXDOMAIN이 캐시되어 있었다. 권한 DNS와 공개 resolver에서는 정상 응답했으며, Mac 검증은 공개 DNS의 Cloudflare IP를 지정해 동일한 호스트명/SNI 및 정상 TLS 인증서 검증으로 수행했다. 서버에서는 별도 resolver 재정의 없이 공개 주소 접속에 성공했다.

실제 브라우저 화면·모바일 배치는 이 HTTP/API 검증과 구분한다.
