# 실제 프로젝트 번호 정렬 검증과 데스크톱 배포

2026-10-29, Linux 데스크톱 앱 `26.1023.51421`에서 검증했다. 실제 프로젝트 검사와 설치를 마쳤으며, **실행 중인 앱을 종료하지 않고 다음 전체 앱 실행부터 검증본을 사용하도록 설정했다.**

## 실제로 확인한 화면

실제 계정의 프로젝트 연결 정보, 대화 메타데이터 DB의 일관된 백업, 제목 목록을 별도 프로필에서 사용했다. 앱의 원래 AppScope, 작업 선택자, 목록 컴포넌트, 페이지 로딩 및 행 렌더링을 실행했다. 원본 대화 파일은 읽기 전용으로 마운트했다. 인증에 필요한 유효한 접근 토큰만 전용 프로필에 제공하고 갱신 토큰은 제거해 원본 CLI의 인증을 갱신하지 않도록 했다.

| 프로젝트 | 실제 DOM에서 확인한 관리 대상 번호 |
| --- | --- |
| 컴퓨터 관리 | 1, 2, 3, 4, 5, 6, 7, 8, 9, 14 |
| 옵시디언 | 1, 2, 3, 4, 9, 10 |
| Isaac | 1, 2, 4, 7, 8, 12, 16, 28, 29, 30 |

총 26개 대화의 실제 행 ID를 CLI 번호와 대조했다. 프로젝트를 펼치고 ‘더 보기’를 여러 차례 실행한 뒤에도 DOM의 번호 배열이 기대 배열과 정확히 같았다. 이 시험에는 합성 행이나 가짜 목록 컴포넌트를 사용하지 않았다.

실제 목록 식별자의 `:recent` 접미사를 처리하도록 수정했다. 기본 연결형 프로젝트 목록에서 동기화 대상인 대화만 이동한다. 다른 프로젝트의 대화, 고정 항목, 사용자 섹션과 번호가 없는 항목은 기존 위치를 유지한다.

실제 프로젝트에 새 사용자 대화를 만들거나 메시지를 보내지는 않았다. 새 대화의 번호 부여·자동 정렬·번호 변경 반응은 실제 CLI 번호 계산 코드와 같은 목록 함수의 별도 합성 시험 16개로 검증했다. ‘실제 대화 생성 시험’과 구분한다.

## 설치한 구성

- `~/.local/bin/chatgpt`: 검증된 데스크톱 사본을 선택하는 실행기. `codex` 실행기는 수정하지 않는다.
- `~/.local/share/applications/chatgpt.desktop`: 기존 앱과 같은 데스크톱 ID를 사용하는 사용자 실행 항목. GIO가 이 사용자 항목을 선택함을 확인했다.
- `~/.local/share/codex-desktop-numbering/current.json`: 현재 공식 패키지, 검증본 경로, 검증 시각 및 해시를 기록한다.
- `~/.local/share/codex-desktop-numbering/runtimes/`: 공식 앱 전체 리소스를 보존한 버전별 사본이다. Codex 실행 파일, 코드 실행 호스트, native 및 CUA 리소스를 포함한다.
- `codex-desktop-numbering-index.service`: 기존 CLI의 번호를 읽기 전용으로 발행한다. 별도 번호를 배정하지 않는다.
- `codex-desktop-numbering-reconcile.path`: 공식 앱의 ASAR·실행 파일·Codex·실행 호스트·버전 파일 변경을 감지한다.
- `codex-desktop-numbering-reconcile.timer`: 10분 간격으로 재검사를 예약한다. 앱 실행 시에도 호환성을 확인한다.

기존 제목 동기화 서비스와 CLI의 오전 9시 업데이트 예약은 유지했다. 제목 서비스가 출력하는 `orderingDeferred`는 정식 앱 API로 연결형 순서를 바꿀 수 없다는 의미다. 이 선택적 데스크톱 패치는 별도의 읽기 전용 표시 경로를 사용한다.

기존 정렬 설정을 강제로 수동 정렬로 바꾸지 않는다. 프로젝트 목록의 관리 대상만 숫자순으로 표시하며 Recents와 고정 항목의 원래 정렬은 유지한다.

## CLI와 충돌하지 않도록 한 조건

1. 번호의 출처는 기존 CLI 카탈로그 하나다. GJC 전용 항목의 번호를 새 데스크톱 대화 ID로 만들지 않는다.
2. 현재 로컬 계정, Codex 홈, 프로젝트, 대화 UUID, 실제 제목이 모두 일치해야 한다.
3. CLI 정책이 읽는 중 바뀌거나 대화 소속·작업 폴더가 다르면 해당 변경을 보류한다.
4. 앱에는 최대 60초 이내의 읽기 전용 번호 목록만 전달한다. 계정·정책·프로필이 바뀌면 이전 목록을 거부한다.
5. 새 대화는 기존 제목 동기화가 끝난 뒤 다음 번호 목록 갱신에서 정렬된다. 각 서비스는 약 15초 간격에 처리 시간을 더해 실행하므로 즉시 반영을 보장하지 않는다.

이번 작업에서 원본 공식 ASAR와 CLI 번호 정책의 SHA-256이 전후 동일함을 확인했다. 원본 앱 PID와 시작 시각도 유지됐다. 대화 본문, 프로젝트 소속, 작업 폴더, 공유 연결 레지스트리와 검증된 CLI 실행 파일은 변경하지 않았다.

## 앱 업데이트 후의 동작과 한계

공식 패키지 파일 변경을 감지하면 새 전체 사본을 만들고, 호환되는 소스 위치를 찾아 패치한다. 계정과 실제 프로젝트를 별도 프로필에서 검사해 원래 사이드바 DOM 순서가 CLI 번호와 일치할 때만 현재 검증본으로 승격한다. 설치된 호스트만 바뀐 경우에도 이전 사본을 최신으로 인정하지 않는다.

수정 대상 번들 파일의 해시 이름 변경은 탐색한다. 앱의 소스 구조나 상태 형식이 바뀌어 검사에 실패하면 해당 버전에 패치를 억지로 적용하지 않고 공식 앱으로 실행하며 알림을 남긴다. **미래의 모든 앱 버전에 무조건 호환된다는 보장은 없다.** 인증이나 프로젝트 상태가 검사 도중 바뀌어도 재검사를 보류한다.

현재 공식 버전으로 별도 관리 디렉터리에서 자동 재구성 전 과정을 시험해 통과했다.

앱을 사용 중인 작업은 자동으로 종료하거나 재시작하지 않는다. 새 검증본 준비가 완료돼도 실행 중인 창은 유지하고 다음 전체 앱 실행에 반영한다. 업데이트 관리자는 CLI의 Rust 재빌드나 오전 9시 예약 내용을 바꾸지 않는다.

## 설치와 상태 확인

기존 공통 제목 번호 서비스가 있는 설치에서 실행한다.

```bash
bash install-desktop-app-numbering.sh
```

이 스크립트는 실행 경로와 서비스를 설치한다. 후보 생성과 실제 프로젝트 검사는 `desktop_app_manager.py reconcile`이 수행한다. 실행 중인 앱의 도구를 읽을 수 없는 경우, 계정과 관련 프로젝트 상태가 정확히 같은 마지막 메타데이터 캐시만 허용한다.

```bash
python3 ~/.local/share/codex-desktop-numbering/manager/desktop_app_manager.py status
systemctl --user status codex-desktop-numbering-index.service
systemctl --user status codex-desktop-numbering-reconcile.path
systemctl --user list-timers codex-desktop-numbering-reconcile.timer
```

현재 파일과 서비스는 사용자 영역에 있으며 공식 `/usr/lib/chatgpt`를 덮어쓰지 않는다. sandbox나 실행 파일 fuse를 끄지 않는다. 임의 코드 실행용 IPC를 추가하지 않고 번호 목록 읽기만 허용한다.

## 검증 자료

실제 대화 제목과 프로젝트 ID를 포함하는 자료는 비공개 로컬 디렉터리에 보관하고 저장소에 추가하지 않는다.

```text
~/.local/share/codex-desktop-numbering/real-project-test-20261029/verification.json
~/.local/share/codex-desktop-numbering/real-project-test-20261029/actual-sidebar.json
~/.local/share/codex-desktop-numbering/real-project-test-20261029/actual-sidebar.png
~/.local/share/codex-desktop-numbering/automatic-update-drill.json
```

단위 검사는 Python 151개 중 150개 통과·선택적 기존 통합 검사 1개 생략, JavaScript 7개 및 공통 번호 내보내기 9개 통과했다. 별도 합성 렌더러 시험 16개, 실제 프로젝트 3개 DOM 검사, 자동 재구성 연습 검사를 통과했다.
