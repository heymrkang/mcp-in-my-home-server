# Windows MCP Agent 릴리스 및 검증 이력

이 문서는 Home MCP 서버와 별도로 배포하는 Windows Agent의 버전 기록이다. ZIP은 별도 제공되며, 이 GitHub 변경은 운영 서버 파이썬 코드를 수정하지 않는다.

## v0.3.0 — 2026-11-22 (안정화 후보)

- Settings.bat [1] ON: Core(SYSTEM)와 GUI(로그인 사용자) 예약 작업을 등록하고 Core를 즉시 시작해 Running 상태 확인. GUI는 기존 도우미가 없을 때만 즉시 시작 시도.
- 수동 Start.bat Core가 살아 있다면 ON을 거부한다. 중복 실행 방지, 기존 Core가 Running일 때 재시작 방지, 다음 부팅/로그인 트리거 유지.
- windows_run: 종료 코드가 0이 아니면 ok=false와 isError=true를 반환하며 exit_code/stdout/stderr를 보존.
- Windows PowerShell 5.1 stderr의 순수 진행 상태 CLIXML만 필터링하고 실제 오류는 보존(일반 실행과 JobRunner).
- windows_info.agent_version 추가. VERSION.txt, CHANGELOG.md, RELEASE_NOTES.md, docs/RELEASE_CHECKLIST.md 동봉.
- 파일명: Windows-MCP-Agent-v0.3.0.zip
- SHA-256: 9da5da76d67c2036b63b9d128e39f9729ed056f408aa6d0677f01ed699ddd55a
- 검증: ZIP 22개 파일 CRC PASS, 매니페스트 21개 PASS, 인증정보 미포함. Windows PowerShell 5.1에서 수정된 Settings.ps1 소스의 Parser 오류 0, mock 예약 작업 즉시 시작·중복 방지·Disabled 거부·GUI principal 검증 PASS.
- 미검증: 실제 v0.3.0 설치 후 Settings ON, 재부팅 후 온라인 복귀 및 GUI 작업. 이 항목은 실기기 시험 후에만 PASS 판정한다.

## 버전 이력

| 버전 | 변경 | 검증 요약 |
|---|---|---|
| 0.2.5 | 직접 JSON 기록기로 완료 결과 전송 정지 수정 | office-desktop 6초/30초 완료 조회, Smoke 2개 PASS, 수 시간 ONLINE 확인 |
| 0.2.4 | JavaScriptSerializer 도입 | 순환 참조 오류로 FAIL |
| 0.2.3 | Tool-Result 중복 직렬화 제거 | 완료 조회 후 OFFLINE 재현 |
| 0.2.2 | QuickEdit 방지·단계 로그·Outbox 재전송 | 완료 조회 장애 재현 |
| 0.2.1 | UTF-8 및 GUI 상태 개선 | UTF-8 PASS, 장시간 조회 장애 존재 |
| 0.2.0 Beta | 중앙 Windows Bridge + outbound Agent | 초기 연결 성공 |

## 적용 및 안전 수칙

1. 기존 수동 Core 종료, 자동 실행 중이면 Settings.bat OFF 후 ZIP 내용물만 병합한다. data/ 및 logs/ 파일은 삭제하지 않는다.
2. Windows PowerShell 5.1에서 SerializationSmoke, ResultPipelineSmoke, AutoStartSmoke, CommandResultSmoke 테스트를 실행한다.
3. Settings.bat ON 직후 SYSTEM Core Running / windows_info.is_system=true / windows_run / 6초 작업 COMPLETED까지 실제로 확인한다.
4. 재부팅 후 자동 복귀는 실제 재부팅 전까지 미검증이다. GUI 입력은 잠금 해제된 세션에서만 시험한다.
5. 토큰, 인증 파일, NAS 업무 문서, 로그 원문을 GitHub에 커밋하지 않는다.

참고: [Windows Bridge 가이드](WINDOWS_BRIDGE.md).
