# SSD에서 동작하는 Home MCP

Ubuntu 호스트에서 실행한다. 게이트웨이, 소유자 OAuth, 호스트 명령 브로커와 기본 작업장은 SSD에 있다. HDD가 분리되어도 호스트 조회, 파일 작업과 관리자 명령을 사용할 수 있다. 등록된 HDD 작업장은 대용량 파일을 위한 선택 경로다.

## SSD에 설치

서버의 SSH 터미널에서 실행한다.

```bash
sudo apt update
sudo apt install -y git python3-venv ca-certificates
sudo install -d -m 0755 /opt/home-mcp
sudo git clone --branch main --single-branch https://github.com/heymrkang/mcp-in-my-home-server.git /opt/home-mcp/src
sudo /opt/home-mcp/src/scripts/tunnel install
```

설치기는 커밋된 소스를 관리자 소유 실행 디렉터리에 배치하고 `home-mcp-tunnel.service`를 시작한다. 초기 연결에 필요한 자격증명 원본은 `/var/lib/home-mcp/setup-credentials.json`에 root 전용으로 생성한다. 설치 때 OAuth discovery, 미인증 요청의 HTTP 401, 로컬 브로커의 UID와 호스트 마운트 네임스페이스를 확인한다.

기존 설치를 업데이트할 때는 서버에서 아래를 실행한다.

```bash
sudo git -C /opt/home-mcp/src pull --ff-only origin main &&
sudo /opt/home-mcp/src/scripts/tunnel install &&
sudo /opt/home-mcp/src/scripts/tunnel verify --public
```

이전 터널 설치에서 처음 업데이트한 뒤에는 같은 OAuth 클라이언트 정보와 소유자 비밀번호로 다시 연결한다. 새로 승인한 세션에는 root 실행 권한이 부여되며 이후 세션은 SSD에 유지된다. 기존 HDD 작업 파일과 기존 HDD의 인증·작업 기록은 보존된다. 설치기가 이전 HDD 마운트 의존성을 제거한다.

## 기존 Cloudflare Tunnel에 경로 추가

기존 개발서버 터널에 published application route 한 개를 추가한다. 같은 호스트에 대한 포괄 규칙이나 와일드카드보다 먼저 두고 경로 재작성은 끈다.

| 설정 | 값 |
| --- | --- |
| Hostname | `mcp.12190529.xyz` |
| Path (정규식) | `^/(home-mcp(/.*)?\|[.]well-known/oauth-(protected-resource\|authorization-server)/home-mcp)$` |
| Service | `http://127.0.0.1:18790` |
| HTTP Host Header | 기본값 |

복사용 Path는 아래 한 줄이다.

```text
^/(home-mcp(/.*)?|[.]well-known/oauth-(protected-resource|authorization-server)/home-mcp)$
```

이 규칙으로 `/home-mcp`, `/home-mcp/oauth/…`, 상태 확인 경로와 OAuth discovery 두 개를 전달한다. 방화벽 인바운드 허용, 공유기 포트포워딩, Docker, Coolify가 필요 없는 배포다. MCP 인증은 Home MCP의 소유자 OAuth를 사용한다.

```bash
sudo /opt/home-mcp/src/scripts/tunnel verify --public
sudo cat /var/lib/home-mcp/setup-credentials.json
```

ChatGPT의 MCP 서버 URL은 `https://mcp.12190529.xyz/home-mcp`다. 끝에 슬래시를 붙이면 다른 경로다. 인증은 OAuth를 선택하고 로컬 파일의 `client_id`와 `client_secret`을 입력한다. 연결 시 브라우저가 요청하는 비밀번호는 `owner_password`다. ChatGPT 관리 화면에 표시된 리디렉션 URI가 초기 설정과 다르면 `/etc/home-mcp/config.json`의 `oauth_redirect_uris`에 표시된 주소를 정확히 등록하고 서비스를 재시작한다.

`host_status`는 가동 시간, RAM과 디스크 인벤토리를 조회한다. `workspace_status`는 기본 작업장과 SSD·HDD 상태를 반환한다. 파일 도구에서 상대 경로는 기본 작업장을 사용한다. HDD 접근은 등록 UUID와 실제 마운트가 일치할 때 동작한다. HDD를 기본 작업장으로 등록한 뒤 분리하면 상대 경로 작업은 오류를 반환한다. 이때도 `/var/lib/home-mcp/workspace`로 시작하는 절대 경로로 SSD 파일에 접근할 수 있다.

`host_run`은 소유자 OAuth로 인증된 세션에서 호스트 root 명령을 실행한다. 명령별 웹 승인이나 대상 등록은 필요 없다. 시스템 서비스, 디스크 및 설치된 Docker를 관리할 수 있다. 첫 동작 검증에는 `host_run(command="id -u")`를 사용한다. 명령 한도는 120초, stdout과 stderr는 각각 64KiB다. 연결이 끊겼을 때는 실제 결과를 확인한 뒤 다시 실행한다.

## WD HDD 작업장 등록

```bash
lsblk -o NAME,MODEL,TRAN,SIZE,FSTYPE,UUID,MOUNTPOINTS
```

WD 2TB의 **ext4 파일시스템 UUID**를 확인한다. 이 예시는 이미 ext4인 볼륨을 위한 것이다. 포맷과 파티션 생성은 수행하지 않는다. 기존 `/mnt/storage` 설정을 먼저 확인하고, 없다면 `sudoedit /etc/fstab`으로 아래 한 줄을 추가한다. `<WD-UUID>`를 실제 값으로 바꾼다.

```fstab
UUID=<WD-UUID> /mnt/storage ext4 defaults,nofail,nodev,nosuid,x-systemd.device-bound=yes,x-systemd.device-timeout=10s 0 2
```

```bash
sudo mkdir -p /mnt/storage
sudo systemctl daemon-reload
sudo systemctl start mnt-storage.mount
findmnt --mountpoint /mnt/storage -o TARGET,SOURCE,FSTYPE,UUID
```

출력의 UUID와 WD 파티션을 대조한 뒤 실행한다.

```bash
read -r -p 'WD ext4 UUID: ' wd_uuid
sudo /opt/home-mcp/src/scripts/tunnel enable-storage "$wd_uuid"
```

등록하면 서비스 계정 전용 `/mnt/storage/dev/workspace`가 준비된다. 등록 때 실제 마운트와 fstab이 일치해야 한다. 기존 작업 디렉터리가 다른 소유자에 속하면 설치기가 상태를 알린다. 게이트웨이는 계속 실행되고 현재 OAuth 연결을 사용할 수 있다.

새 HDD에서 `/mnt/storage/dev` 자체를 기본 작업장으로 쓰려면 위 명령에 `--primary`를 붙인다. 설치기는 서비스 계정 전용 디렉터리를 생성하며 기존 디렉터리의 소유권은 보존한다.

| 위치 | 용도 |
| --- | --- |
| SSD `/opt/home-mcp`, `/etc/home-mcp` | 소스, 실행본, Python 환경과 설정 |
| SSD `/var/lib/home-mcp/private` | 인증 상태, SQLite OAuth DB, 회전하는 파일 도구 로그 |
| SSD `/var/lib/home-mcp/workspace` | 기본 파일 작업장 또는 명시적으로 선택하는 SSD 작업장 |
| RAM `/run/home-mcp-tunnel-root` | 호스트 명령에 제공하는 임시 디렉터리 |
| HDD `/mnt/storage/dev` | `--primary` 등록 시 기본 작업장 |
| HDD `/mnt/storage/dev/workspace` | 일반 등록 시 선택 작업장 |
| HDD `/mnt/storage/mcp/maker-mcp` 및 `/mnt/storage/mcp/pixelfx-mcp` | 추후 두 서비스를 설치할 위치 |

파일 도구 로그에는 작업 이름과 성공 여부가 기록된다. Ubuntu 자체의 systemd 로그는 시스템 저널 설정을 따른다. 정상 분리할 때는 작업을 끝내고 SSH에서 `sudo systemctl stop mnt-storage.mount`로 파일시스템을 내린다. 지정한 UUID 장치가 다시 인식되면 udev가 마운트를 요청한다. 재연결은 `findmnt --mountpoint /mnt/storage`와 `workspace_status`의 `storage_ready`로 확인한다.

터널 설치판은 파일·호스트 도구와 등록한 Windows 장치의 조회 및 작업 도구를 제공한다. 호스트 초기 설치와 업데이트는 SSH에서 실행한다.

## Windows Agent 재연결

등록한 HDD가 연결된 상태에서 `dev`의 개인 SSH 터미널에서 기기별로 새 토큰을 발급한다.

```bash
sudo /opt/home-mcp/src/scripts/tunnel windows enroll home-desktop
sudo /opt/home-mcp/src/scripts/tunnel windows enroll home-notebook
sudo /opt/home-mcp/src/scripts/tunnel windows enroll office-desktop
```

이미 등록된 장치의 토큰을 교체하려면 먼저 같은 ID를 `windows revoke`로 폐기한다. 토큰은 해당 PC의 입력창에서 사용한다. 서버의 장치 등록과 작업 결과는 `/mnt/storage/.home-mcp-windows`에 저장된다. HDD가 분리되면 Windows 도구는 저장소 오류를 반환하고 Home MCP의 호스트 도구는 계속 사용할 수 있다.

기존 Windows Agent 폴더의 `Settings.bat`에서 OFF를 선택하고 수동 실행 창을 닫는다. 관리자 권한 Windows PowerShell에서 `scripts/reconnect-windows.ps1`을 실행한다. 경로가 기본 설치 위치와 다르면 `-InstallPath`로 지정한다. 장치 이름 및 새 토큰을 입력한 뒤 `Settings.bat`에서 ON을 선택한다.

Agent는 `/home-mcp/windows-agent/v1/poll`과 `/home-mcp/windows-agent/v1/result`로 아웃바운드 HTTPS 요청을 보낸다. 위의 기존 터널 경로 규칙을 사용한다. ChatGPT에서 Home MCP 도구 목록을 새로 고쳐 `windows_devices`와 `windows_info`를 확인한다. Godot GUI 도구에는 로그인하고 잠금을 해제한 세션이 필요하다.

향후 Maker와 PixelFX는 각각 별도 loopback 포트와 경로를 사용한다. 해당 앱이 실제 경로, 자체 인증과 discovery를 지원할 때 각 앱의 route를 추가한다. 이 설치는 두 앱을 설치하거나 포트를 배정하지 않는다.
