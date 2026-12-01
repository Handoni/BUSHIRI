const FRESH = 45_000;
const TTL = 600_000;
const states = { stopped:"OFF · 게임 종료", starting:"시작 중", running:"ON · 실행 중", stopping:"저장·종료 중", error:"오류 · 호스트 로그 확인", unmanaged:"별도로 실행 중", };
export const validState = status => Object.hasOwn(states, status);
export const json = (data, status = 200) => Response.json(data, {status, headers: {"Cache-Control":"no-store"}});
export const button = (id, label, emoji, style) => ({type:2, custom_id:"atm:"+id, label, style, emoji:{name:emoji}});
const row = (...buttons) => [{type:1, components:buttons}];
const online = (s, now) => Boolean(s.host && now - s.host.at < FRESH);
function describe(s, now) {
  if (!online(s,now)) return {game:"확인 불가", availability:"PC 응답 없음", players:"확인 불가"};
  const host = s.host;
  const info = {stopped:"시작 가능",running:"접속 가능",starting:"서버 로딩 중",stopping:"월드 저장 중",error:"점검 필요",unmanaged:"에이전트 외부에서 실행 중"};
  return {game:states[host.status], availability:info[host.status], players:host.status === "running" ? (host.players === null ? "확인 불가" : String(host.players)+"명") : "—"};
}
export function panel(s, env, now) {
  const v=describe(s,now);
  return {content:["**All the Mods 10 · 8.6**", "접속 주소  "+(env.GAME_ADDRESS ? "\x60"+env.GAME_ADDRESS+"\x60" : "설정 대기"),
    "게임 서버  "+v.game, "가용성  "+v.availability, "접속 인원  "+v.players,
    ...(s.host?.note && online(s,now) ? ["최근 처리  "+s.host.note] : [])].join("\n"),
    components:row(button("power","켜기","🟢",3),button("stop","끄기","🔴",4)),
    allowed_mentions:{parse:[]}};
}

export function transition(s, req, now) {
  const up=online(s, now);
  const pending=s.intent?.expires > now ? s.intent : null;
  if (req.op === "host") {
    s.host={at:now,status:req.status,players:req.players,note:req.note};
    return {intent:pending};
  }
  if (req.op === "relay") return {wake:!up && pending?.action === "start" ? pending.id : null};
  if (req.op !== "command") throw Error("Unknown control operation");
  const reply = (text, confirm=false) => ({text,confirm});
  if(req.name === "status") {
    const v=describe(s,now);
    return reply(v.game+" · "+v.availability+" · 접속 인원 "+v.players);
  }
  if(s.lastId && BigInt(req.id) <= BigInt(s.lastId)) return reply("이미 처리했거나 더 최근 명령이 있습니다.");
  s.lastId=req.id;
  if(req.name === "power" && up) {
    if(s.host.status === "stopped" || s.host.status === "error") return reply("PC는 켜져 있고 게임 서버는 꺼져 있습니다.",true);
    return reply("PC가 켜져 있습니다. ATM10 상태: "+states[s.host.status]);
  }
  if(req.name === "start" && up && !["stopped","error"].includes(s.host.status)) return reply("ATM10 상태: "+states[s.host.status]);
  if(req.name === "stop") {
    if(!up || s.host.status !== "running") {
      // A stop during the offline wake window cancels queued starts.
      if(pending?.action === "start" && !up) s.intent=null;
      return reply(up ? "종료할 수 있는 실행 상태가 아닙니다." : "PC 응답이 없습니다. 대기 중인 시작 요청을 취소했습니다.");
    }
    if(s.host.players !== 0) return reply(s.host.players === null ? "접속 인원을 확인할 수 없어 종료를 보류했습니다." : "접속 중인 플레이어가 "+s.host.players+"명 있어 종료할 수 없습니다.");
  }
  const start=req.name !== "stop";
  s.intent={id:req.id,action:start?"start":"stop",expires:now+TTL};
  return {wake:start && !up,text:start?(up?"ATM10 시작을 요청했습니다.":"PC 깨우기와 ATM10 시작을 요청했습니다."):"서버에서 접속 인원을 다시 확인한 뒤 월드를 저장하고 종료합니다."};
}

export const confirmation = () => row(button("start","서버 시작","▶️",3));
