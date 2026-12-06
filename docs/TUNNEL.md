# SSD에 설치하는 Home MCP와 HDD 작업장

Ubuntu 호스트에서 실행한다. 부트스트랩 상태에서 호스트 메모리, 가동 시간, 디스크 모델·용량·파티션을 확인할 수 있다. 파일 작업은 관리자가 등록한 ext4 디스크에서 시작한다. 한 개의 서비스가 기존 cloudflared를 통해 인증된 MCP를 제공한다.

## SSD에 설치

서버의 SSH 터미널에서 실행한다.

```bash
sudo apt update
sudo apt install -y git python3-venv ca-certificates
sudo install -d -m 0755 /opt/home-mcp
sudo git clone --branch main --single-branch https://github.com/heymrkang/mcp-in-my-home-server.git /opt/home-mcp/src
sudo /opt/home-mcp/src/scripts/tunnel install
```

설치기는 커밋된 소스를 관리자 소유 실행 디렉터리에 배치하고 `home-mcp-tunnel.service`를 시작한다. 초기 연결에 필요한 자격증명 원본은 `/var/lib/home-mcp/setup-credentials.json`에 root 전용으로 생성한다. 업데이트할 때는 `sudo git -C /opt/home-mcp/src pull --ff-only origin main` 후 같은 `scripts/tunnel install`을 실행한다. 설치 때 로컬 상태, OAuth 메타데이터, 미인증 요청의 401을 확인한다.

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

`host_status`는 부팅 시간 경과, RAM과 디스크 인벤토리를 조회한다. `workspace_status`는 현재 파일 작업 가능 여부를 반환한다. 부트스트랩에서 OAuth 세션은 RAM에서만 유지되어 서비스를 재시작하면 다시 인증해야 한다.

## WD HDD 활성화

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

이 단계에서 서비스가 한 번 재시작되고 새 OAuth DB가 HDD에 생긴다. ChatGPT에서 한 번 다시 인증한다. 작업장은 `/mnt/storage/dev/workspace`, 비공개 런타임은 `/mnt/storage/dev/.home-mcp`에 둔다. 이 디렉터리는 서비스 계정 전용이다. 등록 때 마운트와 fstab이 일치해야 하며 다른 소유자의 기존 작업 디렉터리가 있으면 관리자에게 알려준다.

| 위치 | 용도 |
| --- | --- |
| SSD `/opt/home-mcp`, `/etc/home-mcp`, `/var/lib/home-mcp` | 소스, 실행본, Python 환경, 서비스 설정과 초기 인증 정보 |
| HDD `/mnt/storage/dev/workspace` | MCP로 생성하거나 편집한 폴더와 파일 |
| HDD `/mnt/storage/dev/.home-mcp` | OAuth DB와 WAL, `operations.log`, `tmp`, `cache` |
| HDD `/mnt/storage/mcp/maker-mcp` 및 `/mnt/storage/mcp/pixelfx-mcp` | 추후 두 서비스를 설치할 위치 |

서비스 로그는 작업 이름과 성공 여부만 기록하고 회전한다. Ubuntu 자체의 systemd 시작·종료 기록은 시스템 저널 설정을 따른다. 마운트가 내려가면 서비스도 내려간다. 지정한 UUID 장치가 다시 인식되면 udev가 마운트를 요청하고 systemd가 게이트웨이를 시작한다. 재연결 후 `findmnt --mountpoint /mnt/storage`, `systemctl status home-mcp-tunnel` 및 `scripts/tunnel verify --public`으로 확인할 수 있다. 정상 분리할 때는 먼저 SSH에서 `sudo systemctl stop mnt-storage.mount`로 파일시스템을 내려라.

터널 설치판의 도구는 `host_status`, `workspace_status`, `files_list`, `files_read`, `files_image`, `files_write`, `files_mkdir`다. 디스크 포맷, 마운트 정책 변경, 서비스 설치 등 관리자 작업은 SSH에서 수행한다. 이 호스트의 기존 SSH 터널은 이 설치와 독립적으로 동작한다.

향후 Maker와 PixelFX는 각각 별도 loopback 포트와 경로를 사용한다. 해당 앱이 실제 경로, 자체 인증과 discovery를 지원할 때 각 앱의 route를 추가한다. 이 설치는 두 앱을 설치하거나 포트를 배정하지 않는다.
