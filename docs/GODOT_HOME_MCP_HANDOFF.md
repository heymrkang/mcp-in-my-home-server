# Home MCP 기반 Godot 원격 개발·화면 캡처 환경 인계서

> **기준 확인일:** 2026-11-20 (Asia/Seoul)
>
> **목적:** 다른 AI 에이전트가 Ubuntu 홈서버에 연결해 `todayrunner-front` 게임 소스를 관리하고, **Godot 4.7.2 실행 → 세로형 화면 캡처(PNG) → 화면 분석** 작업을 즉시 이어가도록 하는 운영 문서.
>
> **현재 완성 범위:** 실제 Godot 4.7.2 게임 실행 및 378×819 PNG 생성 성공. 외장 스토리지 기반 작업 경로 및 APT 관리형 설치 완료. **채팅에 파일을 안정적으로 첨부하는 과정은 별도 파일 전송 경로가 필요**하며, 홈서버의 이미지 파일 생성만으로 모든 대화 UI에 자동 첨부되는 것은 아니다.

## 0. 새 에이전트의 빠른 시작

1. **Home MCP** 도구의 `workspace_status` 또는 `host_run`으로 연결 확인.
2. 프로젝트: `/mnt/storage/dev/workspace/todayrunner-front` (Git `main`, 클론 완료).
3. 설치 확인: `godot4 --version` → `4.7.2.stable.official.ed1daf0bf`.
4. **스크린샷 실행**: 다음 명령을 Home MCP의 `host_run`으로 실행.

~~~bash
/mnt/storage/dev/runtime/godot/capture-todayrunner.sh
~~~

5. **PNG 원본**: `/mnt/storage/dev/runtime/godot/screenshots/todayrunner-latest.png`.
6. **디버깅 로그**: `/mnt/storage/dev/runtime/godot/logs/{import,game,xvfb}.log`.
7. 이 PNG를 분석·사용자에게 공유하려면 **Home MCP 서버 파일 → 에이전트가 접근하는 이미지/첨부 경로**로 전달해야 한다. 텍스트로 경로만 적거나 이미지 도구 결과만 보여주는 것과 채팅 첨부는 다르다.
8. 작업 전 `AGENTS.md`, `docs/PROJECT_STATUS.md`, `docs/ARCHITECTURE.md`, `docs/GUI_PLAN.md`를 읽는다. 아직 확정되지 않은 GUI 디자인을 임의로 확정하지 않는다.

## 1. 사용 목적과 범위

- 사용자는 모바일·외부 PC의 ChatGPT에서 Home MCP를 호출해 Godot 프로젝트의 **화면/UI 중심 개발**을 진행하고자 한다.
- 매번 Windows PC를 빌리거나 홈서버 OS를 바꾸지 않고, 리눅스에서 소스 수정, Godot 실행, 화면 캡처를 반복하는 것이 목표다.
- 현 단계에서는 **Android APK 빌드 불필요**. Android SDK/JDK/Gradle·에뮬레이터는 이번 구성에 포함하지 않았다.
- GPU 가속 또는 지속적인 원격 GUI 입력 제어까지 완료된 것은 아니다. 현재는 실행 시점의 정지 화면 PNG 캡처가 검증됐다.
- 시스템 SSD 공간을 아끼기 위해 코드·실행 데이터·캐시·스크린샷·로컬 DEB 등 **대용량 파일은 `/mnt/storage/dev` 아래 외장 드라이브**로 둔다.
- 시스템 패키지는 가능한 `apt`로 관리한다. Godot 4.7.2는 공식 바이너리를 DEB로 묶어서 `apt`로 설치했다.

## 2. 검증된 홈서버 환경

| 항목 | 확인 결과 |
|---|---|
| 운영체제 | Ubuntu 24.04.5 LTS, x86_64 |
| CPU | Intel Core i7-1255U, 10코어/12스레드 |
| RAM / Swap | 16 GB 장착(약 15 GiB 사용 가능) / Swap 4 GiB |
| GPU | Intel Iris Xe (장치 `/dev/dri/card1`, `renderD128` 인식) |
| OS 디스크 | `/dev/mapper/ubuntu--vg-ubuntu--lv`, 약 115 GiB; 공간 제한 주의 |
| 외장 스토리지 | `/dev/sdb1`, ext4, `/mnt/storage` 마운트, 약 1.8 TiB |
| Home MCP 기본 작업 루트 | `/mnt/storage/dev` |
| 기존 서비스 | Docker/Coolify/n8n/Immich 등 실행 중 — 이 구성 과정에서 중단·수정하지 않음 |
| Godot 실제 렌더러 | **Mesa llvmpipe (CPU 소프트웨어 렌더링)**, OpenGL Compatibility |
| UI 표시 | 가상 X11 디스플레이(Xvfb), 물리 모니터·로그인 GUI 불필요 |

**중요:** Iris Xe GPU가 감지되는 것과 Godot이 GPU 가속을 이용하는 것은 별개다. 현 스크립트에 `LIBGL_ALWAYS_SOFTWARE=1`이 지정되어 **의도적으로 소프트웨어 렌더링**한다. Godot 2D 스타터 화면 렌더링·PNG 캡처는 검증됐지만 무거운 게임의 FPS 및 GPU 가속은 미검증이다.

## 3. 핵심 파일·폴더 지도

~~~text
/mnt/storage/dev/
├── GODOT_HOME_MCP_HANDOFF.md              # 이 문서
├── workspace/
│   └── todayrunner-front/                 # GitHub main 작업 복제본 (소스)
│       ├── AGENTS.md
│       ├── README.md
│       ├── godot.config                   # 세로 미리보기 등 설정
│       ├── game/
│       │   ├── project.godot
│       │   ├── main.tscn                   # 시작 장면
│       │   ├── main.gd
│       │   ├── safe_area.gd
│       │   └── assets/ ...
│       ├── docs/
│       │   ├── PROJECT_STATUS.md
│       │   ├── ARCHITECTURE.md
│       │   └── GUI_PLAN.md
│       └── scripts/ ...
├── tools/
│   ├── godot/4.7.2/godot                  # 공식 Linux Godot 실행 파일
│   └── packages/
│       └── godot4-local_4.7.2-1_amd64.deb # 로컬에서 만든 APT 관리용 패키지
└── runtime/
    └── godot/
        ├── capture-todayrunner.sh         # 핵심: 게임 실행·PNG 캡처
        ├── preview-project/               # 게임 폴더 복제본 + override.cfg
        ├── home/                          # 실행 시 HOME
        ├── cache/                         # XDG_CACHE_HOME
        ├── config/                        # XDG_CONFIG_HOME
        ├── data/                          # XDG_DATA_HOME
        ├── tmp/                           # TMPDIR, X11 인증 파일
        ├── logs/
        │   ├── import.log
        │   ├── game.log
        │   ├── xvfb.log
        │   ├── apt-install.log
        │   └── apt-godot.log
        └── screenshots/
            ├── todayrunner-latest.png     # 최종 성공 PNG (378×819)
            ├── todayrunner-startup.png    # 초기 테스트 (여백 있음)
            └── 기타 테스트 이미지
~~~

- 사용자가 **`/mnt/storage/dev`를 Home MCP의 주 작업 루트**로 지정했다. 새 소스 프로젝트도 가급적 `/mnt/storage/dev/workspace/<repo>`에 배치한다.
- **Git 작업 트리 안에 Godot 캐시가 쌓이지 않도록** 현 캡처 스크립트는 별도 `preview-project`에 복사하여 실행한다.
- 스크립트 내부 `rsync --delete`는 **`preview-project`를 대상으로만** 실행한다. 해당 폴더는 매번 동기화되는 임시 작업용이므로 수동으로 소스를 보존하지 말 것.
- `/mnt/storage/dev/runtime/godot/tmp` 등 임시 디렉터리도 디스크 상에서 외장 스토리지에 존재한다.
- `/tmp`와 `/var/tmp`는 시스템 디스크이므로 대용량 작업에 사용하지 않는다.

## 4. Home MCP 사용 가이드

연결된 툴 네임스페이스: `mcp__Home_MCP__...`. 실제 새 세션에서는 제공되는 도구 목록·스키마를 다시 확인할 것.

| 도구 | 용도·특성 |
|---|---|
| `workspace_status({})` | 작업 경로·실행 가능 여부 확인 |
| `files_list({path})`, `files_read({path})` | 작업 루트 내 텍스트/파일 확인 (PNG 같은 바이너리 전달용 아님) |
| `files_write({path,content,...})` | 작업 루트에 텍스트 파일 기록. **덮어쓰기는 기존 SHA256 확인 필요** |
| `terminal_run({command,...})` | 비특권 샌드박스, 네트워크 사용 가능, 짧은 명령; 실사용 시 사용자 ID·SSH 환경이 호스트와 다를 수 있음 |
| `task_start(...)` / `task_status(...)` | 명시적으로 시작하는 긴 빌드/테스트 작업 관리 |
| `host_run({command,...})` | 물리 호스트 관리자 명령·`apt`·Docker 관리 가능; 영향도가 크므로 신중히 사용 |

- 이번 패키지 설치, 소스 상태 점검, 화면 캡처 실험은 `host_run`으로 수행했다.
- 호스트 `host_run` 실행 세션은 `root`로 확인되었으나 일부 UID 전환 작업은 실행 제한으로 실패했다. `runuser` 성공을 가정하지 말 것.
- 기존 Docker 컨테이너, 사용자 서비스, 방화벽 등을 **무단으로 변경하거나 재시작하지 않는다**.
- 출력에 **GitHub 토큰·홈서버 인증정보를 절대 인쇄하지 않는다**.

## 5. GitHub 저장소 및 인증

| 항목 | 값 |
|---|---|
| GitHub 저장소 | `heymrkang/todayrunner-front` (**private**) |
| Remote | `https://github.com/heymrkang/todayrunner-front.git` |
| 작업 디렉터리 | `/mnt/storage/dev/workspace/todayrunner-front` |
| 확인된 브랜치 | `main` |
| 문서 작성 시 커밋 | `0a2074b` — `docs: 프로젝트 아키텍처와 GUI 시안 작업 기준 정리` |
| Git 작업 트리 | 초기 실행으로 생성된 미추적 `*.import`·`*.uid` 정리 후 clean 확인 |
| CLI 인증 | `/home/mrkang` 계정이 GitHub CLI `gh auth login`(브라우저 기기 인증) 완료 |

읽기 전용 점검:

~~~bash
git -C /mnt/storage/dev/workspace/todayrunner-front status --short --branch
git -C /mnt/storage/dev/workspace/todayrunner-front log -1 --oneline
godot4 --version
~~~

**보안·인증 주의**
- 개인 액세스 토큰 원문은 이 문서에 저장하지 않았다.
- `gh` 로그인 정보는 **`/home/mrkang/.config/gh/hosts.yml`**에 저장되어 있고, `gh auth login` 과정에서 **credentials saved in plain text** 경고가 표시됐다. 이 파일의 내용·토큰을 로그나 대화로 출력하지 말 것.
- 필요한 경우 인증 상태만 확인: `HOME=/home/mrkang gh auth status` (출력에 토큰 값을 포함하지 않도록 주의).
- 최초 클론은 호스트에서 `HOME=/home/mrkang` 및 임시 `git -c credential.helper='!gh auth git-credential'` 설정으로 성공했다. 이는 **각 명령 한 번에만 적용한 설정**이며 저장소 전역에 credential helper가 영구 설정됐다고 단정하지 말 것.
- 안전한 Pull 예시(필요한 상황에만, 먼저 `git status` 점검):

~~~bash
HOME=/home/mrkang git \
  -c credential.helper='!gh auth git-credential' \
  -C /mnt/storage/dev/workspace/todayrunner-front \
  pull --ff-only origin main
~~~

- `git push`/원격 브랜치 변경/강제 Pull/`reset --hard` 등은 명시적 요청과 변경사항 점검 없이 수행하지 않는다.
- 초기 캡처는 **원본 Git 프로젝트를 수정하지 않는 방식**으로 구성했다. 기존 `.bat`은 Windows/WSL 작업용이므로 이 서버의 GUI 캡처 표준 명령이 아니다.

## 6. 설치한 소프트웨어와 패키지 관리

### APT 등록 패키지 (검증 시 버전)

| 패키지 | 확인 버전 / 용도 |
|---|---|
| `godot4-local` | `4.7.2-1` — 로컬 DEB로 APT 등록 |
| `xvfb` | `2:21.1.12-1ubuntu1.9` — X11 가상 화면 |
| `x11-apps` | `7.7+11build3` — X11 보조 앱 |
| `imagemagick` | `8:6.9.12.98+dfsg1-5.2build2` — `import` 캡처, `identify` 검사 |
| `fonts-noto-core` | `20201225-2` — 기본 글꼴 |
| `xauth` | `1:1.1.2-1build1` — X11 인증 (이전부터 설치되어 있었음) |
| `libgl1-mesa-dri` | `25.2.8-0ubuntu0.24.04.5` — Mesa OpenGL 드라이버 (이전부터 설치되어 있었음) |

실행 파일 위치: `/usr/bin/godot4`는 래퍼 스크립트이며, 실제 엔진은 외장 스토리지의 `/mnt/storage/dev/tools/godot/4.7.2/godot`.

**Godot 설치 과정**
1. Ubuntu 24.04 `apt` 저장소에는 `godot3`만 있어 프로젝트에 필요한 Godot 4.7.2를 그대로 설치할 수 없었다.
2. 공식 GitHub `godotengine/godot-builds` 태그 `4.7.2-stable`의 Linux x86_64 ZIP을 외장 스토리지로 다운로드했다.
3. GitHub Release API의 자산 `digest`와 다운로드 ZIP의 SHA-256이 **일치함을 확인**했다.
4. 바이너리+래퍼를 로컬 `godot4-local_4.7.2-1_amd64.deb`로 만들고 `apt-get install /mnt/storage/dev/tools/packages/godot4-local_4.7.2-1_amd64.deb`로 설치했다.
5. 다운로드 ZIP 및 DEB 빌드 임시 폴더는 설치 후 정리. **재설치용 DEB는 외장 스토리지에 보존**했다.

일반 재설치·점검:

~~~bash
dpkg-query -W godot4-local xvfb x11-apps imagemagick fonts-noto-core
godot4 --version
sudo apt install /mnt/storage/dev/tools/packages/godot4-local_4.7.2-1_amd64.deb
~~~

설치 당시 특수 호스트 실행 환경에서 APT 권한 하강(`seteuid 42`)이 차단되어 `-o APT::Sandbox::User=root` 옵션을 사용했다. **일반 SSH 사용자 환경에서는 표준 `sudo apt`를 우선 사용**한다.

제거할 때도 먼저 APT 시뮬레이션으로 영향 범위를 점검한다. 기존 Docker/DB 의존 패키지와 이전부터 설치된 `xauth`·Mesa 드라이버를 무턱대고 삭제하지 않는다.

~~~bash
sudo apt -s remove --purge godot4-local
# 영향 범위 확인 후에만 실제 제거
~~~

APT 등록 엔진을 제거해도 `runtime/godot` 작업 데이터·캡처·DEB 파일은 별도로 남을 수 있다. 외장 드라이브 아래 디렉터리는 필요할 때 **명시적으로** 정리할 것.

## 7. Godot 프로젝트 설정·문서 정책

- 메인 설정: `game/project.godot` — `config_version=5`, `config/features=PackedStringArray("4.7", "GL Compatibility")`, 메인 씬 `res://main.tscn`.
- 기획 설정: `godot.config` — `ORIENTATION=portrait`, `GAME_WIDTH=1080`, `GAME_HEIGHT=2340`, `PC_WINDOW_SCALE=0.35`.
- PC 미리보기: **378×819**, 기본 `UI_BASE_SHORT_EDGE=405`, 안전 영역 시뮬레이션 인셋 `0,72,0,72`.
- 미리보기용 `override.cfg`는 **`runtime/godot/preview-project/override.cfg`**에만 만들고 원본 `game/project.godot`은 변경하지 않는다.
- 현재 `game/main.tscn`은 **Hello World, 카운터, +1 버튼, 볼륨 슬라이더**가 있는 스타터 화면이다. 완성된 RUN/CHEST GUI가 아님.
- 프로젝트 지침 `AGENTS.md`에 따라 GUI 시안을 검토하고 최종 기준 이미지 승인 전 임의로 게임 GUI를 대규모 구현하지 않는다.

문서 읽기 권장 순서:
1. `AGENTS.md`
2. `docs/PROJECT_STATUS.md`
3. `docs/ARCHITECTURE.md`
4. `docs/GUI_PLAN.md`
5. `README.md` 및 필요한 디자인/에셋 문서

## 8. 실제 작동하는 캡처 흐름 (핵심)

실행:

~~~bash
/mnt/storage/dev/runtime/godot/capture-todayrunner.sh
~~~

스크립트 내부 단계:

1. 원본 `game/` → 외장 스토리지 `runtime/godot/preview-project/`로 `rsync -a --delete` 복사. `.godot/`·`*.import`는 제외.
2. 미리보기 복사본에만 `override.cfg` 작성: 1080×2340 뷰포트 / 378×819 출력 / safe area preview.
3. `HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`, `XDG_DATA_HOME`, `TMPDIR`을 **모두 외장 스토리지 경로**로 지정.
4. `LIBGL_ALWAYS_SOFTWARE=1`을 지정해 서버의 GPU 직접 접근 없이 Mesa llvmpipe를 사용.
5. X11 인증 쿠키를 임시 파일에 만들고 `Xvfb :191 -screen 0 378x819x24 -nolisten tcp -auth ...` 실행.
6. `godot4 --headless --path <preview-project> --import`로 프로젝트 리소스 임포트.
7. `godot4 --path <preview-project> --windowed --resolution 378x819 --position 0,0 --rendering-method gl_compatibility --rendering-driver opengl3 --audio-driver Dummy`로 게임 실행.
8. 5초 후 `import -display :191 -window root`로 화면 캡처.
9. `identify`로 이미지 검증, 프로세스 종료, 로그 보존.

**출력과 기대 결과**

~~~text
Captured: /mnt/storage/dev/runtime/godot/screenshots/todayrunner-latest.png
... PNG 378x819 ...
Render info:
Godot Engine v4.7.2.stable.official.ed1daf0bf
OpenGL API 4.5 ... Using Device: Mesa - llvmpipe
~~~

원본 성공 파일은 문서 작성 시 약 **17 KiB PNG / 378×819**로 확인했다. 화면에는 `GODOT MOBILE STARTER`, `Hello World`, 숫자 `0`, `+1` 버튼, `Volume` 슬라이더가 보인다.

**주의·한계**
- 호출할 때마다 이미지를 새로 캡처하여 `todayrunner-latest.png`를 **덮어쓴다**. 변경 전후 비교는 미리 별도 이름으로 보관한다.
- 매 실행 때 미리보기 복사본이 동기화되고 리소스 임포트가 재진행되므로 실행에 시간이 걸릴 수 있다.
- 현재 스크립트는 **5초 후 초기 화면을 찍고 종료**한다. 버튼 클릭·장면 이동·장시간 실행·동작 중 프레임 기록까지 자동화한 상태는 아니다.
- 물리 GPU 가속 테스트도 아직 하지 않았다.
- 4.7.2 Godot의 소프트웨어 렌더링은 테스트 통과했지만 모든 향후 셰이더/3D/대형 프로젝트 호환성을 보장하지 않는다.
- X11 포트는 외부 네트워크에 노출하지 않는다(`-nolisten tcp`). 실제 게임 로그인 정보가 화면에 보이는 경우 캡처 공유 범위를 확인한다.

## 9. PNG를 다른 AI 에이전트·이 채팅에 전달하기

**파일 생성 ≠ 채팅 첨부.** Home MCP의 `files_read`는 텍스트 파일용이므로 PNG를 직접 반환하는 보편적인 전용 이미지 읽기 API라고 가정하면 안 된다.

현재 성공한 사례:
- `host_run`으로 캡처 파일을 Base64로 읽은 뒤, 에이전트 도구의 **이미지 콘텐츠 출력**으로 게임 화면을 모델에게 보여줄 수 있었다.
- 그러나 그 시각 자료가 자동으로 **사용자 모바일 ChatGPT에 영구적인 첨부파일**로 나타나는 것은 아니었다.
- 이후 실제 대화에서 다운로드 가능한 파일이 생성된 적이 있으므로, 향후 에이전트는 **대화용 파일 저장소로 이미지를 실제 복사/업로드하고 그 경로가 검증된 후에만 다운로드 링크를 제공**해야 한다.

이미지 데이터 소스(원본):

~~~bash
file /mnt/storage/dev/runtime/godot/screenshots/todayrunner-latest.png
identify /mnt/storage/dev/runtime/godot/screenshots/todayrunner-latest.png
base64 -w0 /mnt/storage/dev/runtime/godot/screenshots/todayrunner-latest.png
~~~

전달 방식은 연결된 에이전트 런타임 기능에 따라 선택한다.
- **분석용**: Base64 데이터를 이미지 입력/이미지 콘텐츠로 전달(문자열을 채팅 본문에 출력하지 말 것).
- **사용자 다운로드용**: 대상 런타임의 첨부파일/샌드박스 경로에 실제 이미지 바이트를 생성한 뒤 경로를 검증하고 링크한다. **홈서버 절대경로를 sandbox URL로 치환하는 것만으로는 전달되지 않는다**.
- **불가할 때**: 채팅 표시가 보장되지 않는다고 설명하고, 원본 경로를 제공한다. 임의 URL·인증 없는 공개 HTTP 이미지 링크를 만들지 말 것.
- 컬러가 중요하다면 원본 PNG를 사용한다. 이전 표시 문제 해결용으로 2색 팔레트 PNG까지 임시 생성했지만 그것은 실제 디자인 품질 평가용이 아니다.

## 10. 개발 반복 루프 예시

1. 사용자의 UI 수정 요구 수집 → `AGENTS.md`·GUI 문서 확인.
2. 작업 브랜치 생성과 `git status` 확인 → GDScript/TSNC/에셋 수정 (**`main` 직접 Push는 지양**).
3. `/mnt/storage/dev/runtime/godot/capture-todayrunner.sh` 실행.
4. `runtime/godot/logs/game.log`에 에러 여부 확인.
5. PNG를 에이전트가 **이미지로 읽고**, 사용자에게 **실제 첨부파일**로 공유.
6. 화면을 비교한 뒤 UI 미세 조정, 다시 캡처.
7. 만족한 변경만 문서 반영 → Git Commit/Push는 사용자 지시에 따름.

간단 진단 명령:

~~~bash
godot4 --version
df -h / /mnt/storage
git -C /mnt/storage/dev/workspace/todayrunner-front status --short --branch
identify /mnt/storage/dev/runtime/godot/screenshots/todayrunner-latest.png
tail -50 /mnt/storage/dev/runtime/godot/logs/game.log
tail -50 /mnt/storage/dev/runtime/godot/logs/import.log
~~~

## 11. 문제 해결 표

| 증상 | 확인할 것 |
|---|---|
| `godot4` 실행 불가 | `dpkg-query -W godot4-local`, 외장 스토리지 마운트와 `/mnt/storage/dev/tools/godot/4.7.2/godot` 존재 |
| 화면이 까맣거나 배율 이상 | `runtime/godot/preview-project/override.cfg`, `Xvfb` 해상도 378×819, `game.log`, `godot.config` |
| `import` 실패 | `logs/import.log`, 실제 Godot 프로젝트/에셋 문제, 외장 스토리지 여유 공간 |
| 화면 캡처 실패 | `logs/xvfb.log`, `XAUTHORITY` 쿠키, 디스플레이 `:191` 선점 및 다른 실행과의 충돌 |
| CPU 부하가 높음 | 현재 `llvmpipe` 사용 중. GPU 가속은 별도 설계·검증 필요 |
| Git Pull 인증 오류 | `HOME=/home/mrkang gh auth status` 확인; 토큰을 로그로 노출하지 말 것 |
| Git 작업 트리에 `*.import`/`*.uid` 생김 | 원본 `game/`에 직접 Godot을 실행했는지 확인. 작업 파일 여부 확인 후 **생성물만** 안전하게 정리 |
| 채팅에서 이미지가 안 보임 | **Home MCP의 이미지 콘텐츠와 대화 첨부파일은 별개**임을 확인. 실제 첨부파일로 전송해야 함 |
| 동시에 여러 캡처 요청 | `:191` 디스플레이 및 `todayrunner-latest.png` 충돌 가능. 직렬 실행하거나 고유 디스플레이 번호·출력 파일 사용으로 확장 |

## 12. 운영 정책 및 미완료 항목

**완료·검증**
- [x] Private GitHub 저장소 `main` 클론
- [x] APT로 관리되는 Godot 4.7.2 설치(로컬 공식 릴리스 DEB)
- [x] Xvfb·ImageMagick·기본 폰트 설치
- [x] 외장 스토리지 위 캡처 전용 프로젝트·캐시·로그 배치
- [x] 378×819 PNG 캡처 및 모델의 실제 이미지 확인
- [x] 원본 Git 작업 트리 정리·clean 확인

**미구현·주의**
- [ ] Intel Iris Xe 직접 GPU 가속 렌더링
- [ ] 클릭/드래그/키보드 입력·장면 탐색을 포함한 지속적 GUI 자동화
- [ ] 다양한 기기 해상도·프레임 타이밍·동적 화면 캡처
- [ ] 모든 ChatGPT 클라이언트에서 안정적인 이미지 첨부 자동화
- [ ] Android APK 빌드 (요청에 따라 제외)
- [ ] 실제 RUN/CHEST UI 구현 및 디자인 최종 확정

마지막으로, **이 문서 작성 자체는 Godot 실행 스크립트·Git 소스·Docker 설정을 변경하지 않는다.** 새 에이전트도 사용자 요청 전에는 원본 소스와 기존 서버 서비스를 보존해야 한다.
