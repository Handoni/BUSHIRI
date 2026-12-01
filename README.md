# BUSHIRI · All the Mods 10

심깊고가모의 `#general`에서 집의 Windows PC와 ATM10 8.6 서버를 제어합니다. Cloudflare Worker의 기존 경로는 `/api/discord/interactions`입니다. 봇이 만든 고정 메시지는 접속 주소, 서버 상태, 가용성, 접속 인원을 표시합니다. 호스트 보고는 10초 주기이며 고정 메시지는 약 1분마다 바뀐 내용만 반영합니다. 45초 이상 응답이 없으면 상태가 미확인으로 표시됩니다.

- 🟢 **켜기**. PC 응답이 없으면 WoL과 서버 시작을 요청합니다. PC가 켜져 있으면 상태를 알리고, 게임이 꺼져 있을 때는 요청자에게만 **서버 시작** 버튼을 표시합니다.
- 🔴 **끄기**. 접속 인원이 0명으로 확인될 때만 요청합니다. 호스트가 인원을 다시 조회하고, 게임 스레드에서 `execute unless entity @a run stop`을 실행해 월드를 저장합니다.
- PC 전원 종료는 사용자가 호스트 설정에서 `idle_shutdown`을 켰고 위 명령으로 정상 종료된 경우에만 가능합니다. 게임 종료 후 30분 이상 지나고 Windows 사용자 세션들이 30분 이상 유휴 상태여야 합니다. 그 사이 게임이 다시 실행되면 전원 종료 예약을 해제합니다. 세션 확인이나 Worker 연결이 실패하면 전원 종료를 보류합니다.
- 3개 슬래시 명령 `/켜기`, `/끄기`, `/상태`도 같은 채널에서 동작합니다. 기본으로 그 채널의 서버 멤버가 이용할 수 있습니다. `OPERATOR_ROLE_ID`로 역할을 지정하면 해당 역할 또는 서버 관리 권한 보유자가 조작할 수 있습니다.

## Worker 배포

Node 22 이상에서 `npm ci`, `npm test`, `npm run deploy` 순서로 실행합니다. 기존 앱의 `DISCORD_APPLICATION_ID`, `DISCORD_PUBLIC_KEY`, `DISCORD_BOT_TOKEN`을 Worker secrets에 유지하고, 독립적으로 생성한 32자 이상의 `HOST_TOKEN`, `RELAY_TOKEN` 및 표시할 `GAME_ADDRESS`를 설정합니다. 로컬 비밀 설정은 저장소 밖에 보관합니다. 서버·채널 ID는 `wrangler.toml`에 있습니다. 별도의 D1 인스턴스 없이 SQLite Durable Object 하나가 제어 상태와 패널 메시지 ID를 관리합니다.

봇에는 대상 채널의 보기, 메시지 보내기, 메시지 기록 보기, 메시지 고정 권한이 필요합니다. 배포 후 1분 주기 작업이 메시지를 생성·고정하고 전용 슬래시 명령을 등록합니다. 이전 수산물 글로벌 명령 두 개도 이때 정리됩니다. 배포 버전은 `GET /health`로, 실제 패널 ID와 고정/명령 등록 상태는 호스트 토큰을 사용한 `GET /api/agent/panel`로 확인할 수 있습니다.

## Windows 호스트

공식 ATM10 8.6 서버팩을 별도 폴더에 풀고 Java 21로 NeoForge 21.1.266을 설치합니다. 서버 소유자가 Minecraft EULA에 동의한 뒤, 해당 서버 폴더의 `eula.txt`에 반영합니다. `user_jvm_args.txt`는 서버팩의 기본값을 사용합니다. Python 3.10 이상이 필요하며 패키지를 추가로 설치할 필요는 없습니다.

호스트 사용자만 읽는 비공개 JSON 파일에 다음 값을 설정합니다.

```json
{"url":"https://YOUR-WORKER.workers.dev","token":"YOUR_HOST_TOKEN","java":"C:/Java/21/bin/java.exe","server_dir":"C:/Games/ATM10","idle_shutdown":true}
```

`python agents/host.py --config <비공개 JSON 경로>`를 실행합니다. 부팅 후 Windows 로그인 이전에도 작동하려면 Windows 작업 스케줄러에서 같은 사용자와 파일 접근 권한으로 부팅 시 실행합니다. 호스트는 HTTPS로 명령을 가져오며 Java 콘솔의 표준 입력을 소유한 별도 프로세스가 저장·종료를 처리합니다. 이미 다른 방식으로 연 게임은 외부 실행으로 표시합니다. 로그는 설정 폴더의 `atm10-state` 및 서버의 `logs`에 남습니다.

## 전원이 꺼진 PC 깨우기

**집에 추가 장비 없이** 사용하려면 GitHub 호스팅 러너가 공인 IPv4 또는 DDNS 주소로 WoL UDP 패킷을 보낼 수 있습니다. 공유기가 그 패킷을 종료한 PC의 랜카드까지 전달해야 합니다. DHCP 고정 할당, 공유기 관리 화면의 WoL 등록 및 관리 화면 원격 접근만으로는 이 조건을 확인할 수 없습니다. 대상 포워딩과 종료 후 ARP 만료 상태에서도 깨우기가 되는지 별도로 시험하세요. 인터넷에 노출한 WoL UDP에는 사용자 인증 기능이 없습니다. 공개 UDP를 허용할 수 없는 환경에서는 아래의 태블릿 경로를 사용합니다.

클라우드 경로를 쓰려면 GitHub Actions 변수 `CONTROL_URL`, 비밀 `WAKE_DESTINATION`, `WAKE_PORT`, `WAKE_MAC`, `RELAY_TOKEN`을 설정합니다. Worker의 `WAKE_DISPATCH_TOKEN`에는 이 저장소의 Actions 쓰기 권한만 가진 토큰을 설정합니다. .github/workflows/wake.yml은 수동 dispatch만 허용하고, 원래 요청이 아직 유효한지 다시 확인한 후 전송합니다. 러너가 대기하면 시작이 늦어질 수 있습니다. 기동 요청은 10분 후 만료됩니다.

**안드로이드 태블릿**은 같은 집 Wi-Fi에서 `agents/wake.py`와 `agents/common.py`를 사용합니다. Termux에 Python을 설치하고 비공개 설정 파일을 만든 뒤 `python wake.py --config relay.json`을 실행합니다. `destination`은 실제 집 LAN의 브로드캐스트 주소, `mac`은 PC의 유선 MAC입니다.

```json
{"url":"https://YOUR-WORKER.workers.dev","token":"YOUR_RELAY_TOKEN","mac":"00:11:22:33:44:55","destination":"192.168.1.255","port":9}
```

태블릿은 켜짐 요청이 남아 있고 호스트가 응답하지 않을 때만 전송합니다. 화면을 끈 상태에서도 사용할 때는 Termux의 배터리 최적화와 Wi-Fi 절전 설정을 확인하세요. 이 경로는 공유기 원격 관리 암호, 외부 UDP 포워딩, GitHub 토큰을 사용하지 않습니다.
