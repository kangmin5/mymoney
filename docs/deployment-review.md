# mk-home-server / www.utosoftware.com 배포 검토

검토일: 2026-12-11 (Asia/Seoul). 서버·DNS 조회와 코드 검토만 수행했다. 배포, DNS·방화벽·Cloudflare 설정 변경, 기존 서비스 재시작은 하지 않았다.

## 결론

가상 데이터 전용 MyMoney를 `https://www.utosoftware.com`으로 공개하는 구성이 적합하다. 기존 서버의 Docker를 사용하고 MyMoney 전용 Cloudflare Tunnel로 연결하는 안을 추천한다. 기존 Caddy, mkmoney, mylife, labmanager 및 데이터베이스는 변경하지 않는다.

## 확인한 현황

| 항목 | 확인 결과 |
|---|---|
| SSH | `mk-home-server` 접속 가능 |
| OS / Python | Ubuntu 24.04.5 LTS / Python 3.12.3. 현재 프로젝트의 Python 범위에 포함 |
| 실행 환경 | Docker 및 Caddy 설치·실행 중 |
| 기존 프록시 | 호스트 Caddy의 80 포트는 labmanager에 사용. 별도 mkmoney 프록시가 일부 주소의 443 포트를 사용 |
| 기존 터널 | mylife의 Cloudflare Tunnel 컨테이너 실행 중. 호스트 바이너리 설치 여부와 별개 |
| 프로젝트 경로 | `/home/mk/Projects/mymoney` 및 제안 경로 `/home/mk/Projects/mymoney-demo`는 없음 |
| 디스크 | 홈 파일시스템 여유 약 1.5TB |
| 도메인 | `utosoftware.com`의 네임서버는 Cloudflare |
| www DNS | 공개 DNS 조회에서 `www.utosoftware.com`은 NXDOMAIN |
| 루트 DNS | `utosoftware.com`의 A 레코드 조회에는 응답 주소가 없음. 다른 레코드·계정 소유권까지 확인한 것은 아님 |
| 앱 | Host 허용 목록이 localhost로 제한되어 있어 공개 도메인 추가 필요 |
| 공개 편집 | 현재 브라우저 세션 검사는 사용자 로그인·권한 관리가 아님. 공개하면 방문자가 공통 DB를 편집하게 됨 |

서버에서 80·443을 사용한다는 사실은 인터넷에서 그 포트에 접근할 수 있다는 뜻이 아니다. 공유기·외부 방화벽·공인 IP의 인바운드 연결은 확인하지 않았다.

## 권장 구성

```text
방문자 → https://www.utosoftware.com
       → Cloudflare HTTPS / 전용 Tunnel
       → MyMoney 전용 cloudflared 컨테이너
       → 전용 Docker 네트워크의 MyMoney 앱
       → 가상 데이터 DB만 마운트
```

- 위치: `/home/mk/Projects/mymoney-demo`.
- 앱과 커넥터는 전용 Compose 프로젝트와 네트워크를 사용한다.
- 앱 포트는 호스트·인터넷에 게시하지 않고 컨테이너 네트워크 안에서만 연결한다.
- Docker 안의 앱은 내부 인터페이스에서 수신하도록 실행 설정을 준비한다. 현재 CLI의 `127.0.0.1` 고정 바인딩을 그대로 사용하면 별도 컨테이너의 커넥터가 연결할 수 없다.
- 가상 데이터는 서버에서 합성 생성한다. Mac의 `data/`, 개인 DB, OAuth 파일, ZIP 암호와 기존 비밀 디렉터리는 전송하거나 마운트하지 않는다.
- 기존 Caddy 및 mylife Tunnel을 변경하지 않는다. 전용 커넥터·Tunnel 자격증명을 별도로 준비한다.
- `www` 호스트명만 해당 Tunnel로 연결하고, 루트 도메인 리다이렉트와 다른 DNS 레코드 변경은 별도 요청이 없으면 하지 않는다.
- Docker의 재시작 정책, healthcheck, 로그 용량 제한을 둔다.

Cloudflare Tunnel은 서버가 바깥으로 연결하므로 이 구성에 새 인바운드 포트 포워딩이 필요하지 않다. 계정의 해당 DNS zone 및 Tunnel 관리 권한은 아직 확인하지 않았다.

## 공개 전에 필요한 앱 변경

1. 공개 실행 시 합성 데이터 표시가 있는 DB만 허용한다. 개인 DB로 실행되면 시작에 실패하도록 한다.
2. `www.utosoftware.com`만 명시적으로 Host 허용 목록에 추가한다. Origin 검사도 실제 HTTPS 주소를 기준으로 검증한다.
3. HTTPS용 Secure 쿠키와 프록시 헤더 신뢰 범위를 설정한다. 현재의 프로세스별 브라우저 토큰은 로그인 인증 수단으로 취급하지 않는다.
4. 공개 방문자의 수정 범위를 결정한다.
   - 체험판 권장: 방문자별 임시 가상 DB를 분리하고, 세션 만료·정리와 생성 수 제한을 둔다. 다른 방문자의 규칙·메모가 바뀌면 안 된다.
   - 간단한 대안: 공개는 조회 전용으로 두고 변경 API를 차단한다. 발표 중 편집 시연은 로컬 판 또는 별도 인증된 관리 화면으로 진행한다.
5. 실제 메일 수집·기기 갱신·비밀 설정 차단을 유지한다.
6. Docker build context에 개인 데이터가 들어가지 않도록 `.dockerignore`를 작성한다. `.gitignore`만으로 Docker 이미지 포함을 막을 수는 없다.
7. SQLite 파일과 프로세스별 토큰을 고려해 초기에는 앱 worker 1개로 운영한다.

## 대안 비교

| 방식 | 장점 | 이번 환경의 고려 사항 |
|---|---|---|
| 전용 Docker + 전용 Cloudflare Tunnel | 기존 프록시와 포트 충돌 방지, 새 공유기 포트 개방 불필요 | 도메인·Tunnel 권한과 커넥터 설정 필요 |
| 기존 Caddy에 호스트 추가 | 프록시를 재사용할 수 있음 | 이미 운영 중인 서비스에 영향을 줄 수 있고 외부 인바운드 경로 확인 필요 |

기존 서버와 도메인을 재사용하므로 별도 VPS는 필수가 아니다. 전기·회선·도메인 비용은 기존 운영 비용이며, Cloudflare의 실제 계정 요금제와 선택한 부가 기능 비용은 별도 확인한다.

## 적용·검증 순서

1. 공개 편집 방식 결정 및 코드 변경, 로컬 격리 테스트.
2. 개인 자료를 제외한 소스 배포 파일과 Compose 설정 검토. 현재 변경 중인 소스가 있어 단순히 원격 저장소를 clone하는 것만으로 최신 판이 전달된다고 가정하지 않는다.
3. 별도 디렉터리에 앱 준비 및 서버에서 가상 DB 생성. 이 단계에서도 공용 DNS는 연결하지 않는다.
4. 서버 내부에서 건강 상태, 가상 데이터 표시, 1,354건, 마지막 순자산 15억 원, 분류·메모의 격리 또는 차단을 확인한다.
5. 변경 대상과 공개 범위를 확인한 뒤 실제 배포·Tunnel·DNS 연결 승인.
6. 공개 URL을 시크릿 창과 휴대폰 외부망에서 확인한다. 계정 로그인이나 Tailscale 가입을 요구하지 않는지도 확인한다.
7. 실패 시 새 Tunnel의 www 라우트를 해제하고 새 MyMoney Compose 프로젝트만 중지한다. 기존 서비스와 개인 DB는 유지한다.

## 확인이 남은 결정

- Cloudflare에서 `utosoftware.com` zone과 새 Tunnel을 관리할 수 있는 계정 연결.
- 공개 방문자별 편집 가능한 체험판 또는 공개 조회 전용 중 선택.
- 실제 배포와 공개 접근 설정 변경에 대한 승인.

## 공식 문서

- Cloudflare Tunnel: https://developers.cloudflare.com/tunnel/
- Caddy reverse proxy: https://caddyserver.com/docs/caddyfile/directives/reverse_proxy
