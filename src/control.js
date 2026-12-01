const FRESH = 45_000;
const TTL = 600_000;
const states = {
  stopped: "OFF · 게임 종료",
  starting: "서버 시작 중",
  running: "ON · 실행 중",
  stopping: "저장·종료 중",
  error: "오류 · 호스트 로그 확인",
  unmanaged: "별도로 실행 중",
};
export const validState = (status) => Object.hasOwn(states, status);
export const json = (data, status = 200) =>
  Response.json(data, { status, headers: { "Cache-Control": "no-store" } });
export const button = (id, label, emoji, style) => ({
  type: 2,
  custom_id: "atm:" + id,
  label,
  style,
  emoji: { name: emoji },
});
const row = (...buttons) => [{ type: 1, components: buttons }];
const online = (s, now) => Boolean(s.host && now - s.host.at < FRESH);
const pendingStart = (s, now) =>
  s.intent?.action === "start" && s.intent.expires > now;
const pendingStop = (s, now) =>
  s.intent?.action === "stop" && s.intent.expires > now;
function describe(s, now) {
  if (!online(s, now))
    return {
      game: pendingStart(s, now) ? "PC 부팅 대기" : "확인 불가",
      availability: "PC 응답 없음",
      players: "확인 불가",
    };
  const host = s.host;
  const info = {
    stopped: "시작 가능",
    running: "게임 준비됨",
    starting: "서버 로딩 중",
    stopping: "월드 저장 중",
    error: "점검 필요",
    unmanaged: "에이전트 외부에서 실행 중",
  };
  return {
    game:
      pendingStart(s, now) && ["stopped", "error"].includes(host.status)
        ? states.starting
        : pendingStop(s, now) && host.status === "running"
          ? "서버 종료 요청 중"
          : states[host.status],
    availability: info[host.status],
    players:
      host.status === "running"
        ? host.players === null
          ? "확인 불가"
          : String(host.players) + "명"
        : "—",
  };
}
export const CARD_FLAG = 1 << 15;
const textDisplay = (content) => ({ type: 10, content });
export function hasPowerButton(components = []) {
  return components.some(
    (c) =>
      c.custom_id === "atm:power" ||
      (Array.isArray(c.components) && hasPowerButton(c.components)),
  );
}
export function panel(s, env, now) {
  const v = describe(s, now);
  const fresh = online(s, now);
  const status = fresh ? s.host.status : "unknown";
  const pc = fresh
    ? "온라인"
    : pendingStart(s, now)
      ? "PC 시작 중"
      : "응답 없음";
  const color =
    {
      running: 0x45b883,
      stopped: 0xe26b65,
      error: 0xe26b65,
      unknown: 0x8893a0,
    }[status] ?? 0xf5af57;
  let availability = v.availability;
  if (status === "running" && typeof s.publicPort === "boolean") {
    availability = s.publicPort
      ? "외부 게임 포트 연결 확인"
      : "로컬 실행 중 · 외부 포트 연결 실패";
  }
  const relay =
    s.relayAt && now - s.relayAt < FRESH
      ? "태블릿 연결됨"
      : env.WAKE_DISPATCH_TOKEN
        ? "클라우드 송신 설정됨"
        : "중계 연결 대기";
  return {
    flags: CARD_FLAG,
    components: [
      {
        type: 17,
        accent_color: color,
        components: [
          textDisplay(
            "### ⛏️ All the Mods 10\nMinecraft Java 1.21.1 · ATM10 8.6",
          ),
          { type: 14, divider: true, spacing: 1 },
          textDisplay(
            "📍 **접속 주소**　" +
              (env.GAME_ADDRESS
                ? "\x60" + env.GAME_ADDRESS + "\x60"
                : "설정 대기"),
          ),
          textDisplay("🖥️ **PC 전원**　" + pc),
          textDisplay("🎮 **게임 서버**　" + v.game),
          textDisplay(
            "🌐 **외부 접속**　" +
              (status === "running" ? availability : "대기"),
          ),
          textDisplay("👥 **접속 인원**　" + v.players),
          textDisplay("⚡ **원격 부팅**　" + relay),
          ...(fresh && s.host.note
            ? [textDisplay("📋 **최근 처리**　" + s.host.note)]
            : []),
          { type: 14, divider: true, spacing: 1 },
          ...row(
            {
              ...button("power", "켜기", "🟢", 3),
              disabled:
                pendingStart(s, now) ||
                ["running", "starting", "stopping", "unmanaged"].includes(
                  status,
                ),
            },
            {
              ...button("stop", "끄기", "🔴", 4),
              disabled:
                status !== "running" ||
                s.host.players !== 0 ||
                pendingStop(s, now),
            },
          ),
        ],
      },
    ],
    allowed_mentions: { parse: [] },
  };
}

export function transition(s, req, now) {
  const up = online(s, now);
  const pending = s.intent?.expires > now ? s.intent : null;
  if (req.op === "armUdpTest") {
    if (!up || s.udpTest?.expires > now) return { armed: false };
    s.udpTest = { id: req.id, expires: now + 120_000 };
    return { armed: true };
  }
  if (req.op === "claimUdpTest") {
    if (!up || s.udpTest?.id !== req.id || !(s.udpTest.expires > now))
      return { wake: null };
    delete s.udpTest;
    return { wake: req.id };
  }
  if (req.op === "presence") {
    if (
      !up ||
      s.host.status !== "running" ||
      s.host.generation !== req.generation
    )
      return { accepted: false };
    s.presence = { at: now, generation: req.generation, players: req.players };
    s.host = { ...s.host, players: req.players };
    return { accepted: true };
  }
  if (req.op === "host") {
    if (
      req.status !== "running" ||
      !req.generation ||
      s.presence?.generation !== req.generation
    )
      delete s.presence;
    // A server-list ping may briefly return a cached count after a join or leave.
    const players =
      s.presence && now - s.presence.at < 12_000
        ? s.presence.players
        : req.players;
    if (
      pendingStart(s, now) &&
      (["starting", "running", "unmanaged"].includes(req.status) ||
        (req.status === "error" && s.host?.status !== "error"))
    )
      s.intent = null;
    if (
      pendingStop(s, now) &&
      (req.status !== "running" ||
        players > 0 ||
        (req.note?.includes("종료 취소") && req.note !== s.host?.note))
    )
      s.intent = null;
    s.host = {
      at: now,
      status: req.status,
      players,
      generation: req.generation,
      note: req.note,
    };
    return { intent: s.intent?.expires > now ? s.intent : null };
  }
  if (req.op === "relay") {
    if (!req.once) s.relayAt = now;
    return { wake: !up && pending?.action === "start" ? pending.id : null };
  }
  if (req.op !== "command") throw Error("Unknown control operation");
  const reply = (text) => ({ text });
  if (req.name === "status") {
    const v = describe(s, now);
    return reply(v.game + " · " + v.availability + " · 접속 인원 " + v.players);
  }
  if (s.lastId && BigInt(req.id) <= BigInt(s.lastId))
    return reply("이미 처리했거나 더 최근 명령이 있습니다.");
  s.lastId = req.id;
  if (req.name !== "stop") {
    if (pendingStart(s, now))
      return { text: up ? states.starting : "PC 시작 중", quiet: true };
    if (up && !["stopped", "error"].includes(s.host.status))
      return { text: states[s.host.status], quiet: true };
  }
  if (req.name === "stop") {
    if (!up || s.host.status !== "running") {
      // A stop during the offline wake window cancels queued starts.
      if (pending?.action === "start" && !up) s.intent = null;
      return reply(
        up
          ? "종료할 수 있는 실행 상태가 아닙니다."
          : "PC 응답이 없습니다. 대기 중인 시작 요청을 취소했습니다.",
      );
    }
    if (s.host.players !== 0)
      return reply(
        s.host.players === null
          ? "접속 인원을 확인할 수 없어 종료를 보류했습니다."
          : "접속 중인 플레이어가 " +
              s.host.players +
              "명 있어 종료할 수 없습니다.",
      );
  }
  const start = req.name !== "stop";
  s.intent = {
    id: req.id,
    action: start ? "start" : "stop",
    expires: now + TTL,
  };
  return {
    wake: start && !up,
    quiet: true,
    text: start ? (up ? states.starting : "PC 시작 중") : "서버 종료 요청 중",
  };
}
