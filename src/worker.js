import {
  CARD_FLAG,
  hasPowerButton,
  json,
  panel,
  transition,
  validState,
} from "./control.js";
import { isWakeRunner } from "./github-wake.js";

function hexBytes(hex, length) {
  if (
    typeof hex !== "string" ||
    hex.length !== length * 2 ||
    !/^[\da-f]+$/i.test(hex)
  )
    return null;
  return Uint8Array.from(hex.match(/../g), (byte) => parseInt(byte, 16));
}
export async function verified(request, body, publicKey, now = Date.now()) {
  const ts = request.headers.get("X-Signature-Timestamp");
  const sig = hexBytes(request.headers.get("X-Signature-Ed25519"), 64);
  const key = hexBytes(publicKey, 32);
  if (
    !key ||
    !sig ||
    !/^\d{10}$/.test(ts ?? "") ||
    Math.abs(now - Number(ts) * 1000) > 300000
  )
    return false;
  const imported = await crypto.subtle.importKey(
    "raw",
    key,
    { name: "Ed25519" },
    false,
    ["verify"],
  );
  return crypto.subtle.verify(
    "Ed25519",
    imported,
    sig,
    new TextEncoder().encode(ts + body),
  );
}
function authorized(request, token) {
  return (
    typeof token === "string" &&
    token.length >= 32 &&
    request.headers.get("Authorization") === "Bearer " + token
  );
}
export function permitted(i, env) {
  if (
    i.application_id !== env.DISCORD_APPLICATION_ID ||
    i.guild_id !== env.DISCORD_GUILD_ID ||
    i.channel_id !== env.PANEL_CHANNEL_ID ||
    !i.member ||
    i.member.user?.bot
  )
    return false;
  if (!env.OPERATOR_ROLE_ID) return true;
  return (
    i.member.roles?.includes(env.OPERATOR_ROLE_ID) ||
    (/^\d+$/.test(i.member.permissions ?? "") &&
      (BigInt(i.member.permissions) & 40n) !== 0n)
  );
}

async function discord(env, method, path, body) {
  const r = await fetch("https://discord.com/api/v10" + path, {
    method,
    headers: {
      Authorization: "Bot " + env.DISCORD_BOT_TOKEN,
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw Object.assign(
      Error(
        "Discord " +
          method +
          " " +
          path.split("?")[0] +
          " HTTP " +
          r.status +
          " (" +
          (body.code ?? "unknown") +
          ")",
      ),
      { status: r.status },
    );
  }
  return r.status === 204 ? null : r.json();
}

// Only the operator-configured game endpoint can be checked by the periodic panel refresh.
async function checkGamePort(address) {
  const [hostname, portText] = address.split(":");
  const port = Number(portText || 25565);
  if (!hostname || !Number.isInteger(port) || port < 1 || port > 65535)
    return false;
  let socket, timer;
  try {
    const { connect } = await import("cloudflare:sockets");
    socket = connect({ hostname, port });
    return await Promise.race([
      socket.opened.then(() => true),
      new Promise((resolve) => {
        timer = setTimeout(() => resolve(false), 2500);
      }),
    ]);
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
    if (socket) socket.close().catch(() => {});
  }
}

export class AtmControl {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
  }
  async fetch(request) {
    const req = await request.json();
    if (req.op === "sync") {
      try {
        await Promise.all([this.queuePanel(), this.ensureWake()]);
        await this.ctx.storage.delete("panelError");
      } catch (e) {
        await this.ctx.storage.put(
          "panelError",
          String(e.message).slice(0, 160),
        );
        throw e;
      }
      return json({ ok: true });
    }
    if (req.op === "panelInfo") {
      const db = this.ctx.storage;
      const channel = await db.get("panelChannel"),
        mid = await db.get("panelId");
      let live;
      if (req.live && channel && mid) {
        const m = await discord(
          this.env,
          "GET",
          "/channels/" + channel + "/messages/" + mid,
        );
        const blocks = m.components?.[0]?.components ?? [];
        live = {
          pinned: m.pinned,
          flags: m.flags,
          type: m.components?.[0]?.type,
          fields: blocks.filter((x) => x.type === 10).length,
          buttons: blocks
            .find((x) => x.type === 1)
            ?.components?.map((b) => ({
              label: b.label,
              disabled: !!b.disabled,
            })),
        };
      }
      return json({
        live,
        channel: await db.get("panelChannel"),
        message: await db.get("panelId"),
        pinned: await db.get("pinned"),
        commands: !!(await db.get("guildCommandsV1")),
        publicPort: await db.get("publicPort"),
        cloudWakeConfigured: Boolean(this.env.WAKE_DISPATCH_TOKEN),
        host: (await db.get("state"))?.host,
        error: await db.get("panelError"),
      });
    }
    const result = await this.ctx.storage.transaction(async (store) => {
      const state = (await store.get("state")) ?? {};
      const previous = state.host;
      const result = transition(state, req, Date.now());
      if (
        !(req.op === "relay" && req.once) &&
        !(req.op === "command" && req.name === "status")
      )
        await store.put("state", state);
      const changed =
        (req.op === "command" && req.name !== "status") ||
        ((req.op === "host" || req.op === "presence") &&
          (previous?.status !== state.host?.status ||
            previous?.players !== state.host?.players ||
            previous?.note !== state.host?.note));
      return { result, changed };
    });
    if (result.changed) this.ctx.waitUntil(this.queuePanel());
    if (result.result.wake) this.ctx.waitUntil(this.ensureWake());
    return json(result.result);
  }
  async ensureWake() {
    if (!this.env.WAKE_DISPATCH_TOKEN) return;
    const db = this.ctx.storage;
    const id = await db.transaction(async (tx) => {
      const now = Date.now();
      const state = (await tx.get("state")) ?? {};
      const { wake } = transition(state, { op: "relay", once: true }, now);
      if (!wake) return null;
      const last = await tx.get("wakeDispatch");
      if (last?.id === wake && last.retryAfter > now) return null;
      await tx.put("wakeDispatch", {
        id: wake,
        retryAfter: state.intent.expires,
      });
      return wake;
    });
    if (!id) return;
    try {
      await dispatchWake(this.env, id);
    } catch (err) {
      console.error(err.message);
      await db.transaction(async (tx) => {
        if ((await tx.get("wakeDispatch"))?.id === id)
          await tx.put("wakeDispatch", { id, retryAfter: Date.now() + 30_000 });
      });
    }
  }
  queuePanel() {
    this.dirty = true;
    if (!this.panelJob)
      this.panelJob = (async () => {
        try {
          while (this.dirty) {
            this.dirty = false;
            await this.syncPanel();
          }
        } finally {
          this.panelJob = null;
        }
      })();
    return this.panelJob;
  }
  async syncPanel() {
    const db = this.ctx.storage,
      env = this.env;
    if (!env.DISCORD_BOT_TOKEN) throw Error("Configure DISCORD_BOT_TOKEN");
    const lease = await db.transaction(async (tx) => {
      const now = Date.now();
      if (((await tx.get("panelLease")) ?? 0) > now) return false;
      await tx.put("panelLease", now + 120000);
      return true;
    });
    if (!lease) return;
    try {
      const path = "/channels/" + env.PANEL_CHANNEL_ID;
      const state = (await db.get("state")) ?? {};
      if (
        state.host?.status === "running" &&
        Date.now() - state.host.at < 45000 &&
        env.GAME_ADDRESS
      ) {
        if (Date.now() - ((await db.get("portCheckedAt")) ?? 0) > 55_000) {
          state.publicPort = await checkGamePort(env.GAME_ADDRESS);
          await db.put({
            publicPort: state.publicPort,
            portCheckedAt: Date.now(),
          });
        } else {
          state.publicPort = await db.get("publicPort");
        }
      } else {
        await db.delete(["publicPort", "portCheckedAt"]);
      }
      const payload = panel(state, env, Date.now());
      let id = await db.get("panelId");
      // First production version kept the message ID without its channel.
      const oldChannel =
        (await db.get("panelChannel")) ??
        (id === "1577318784455413908" ? "955816034030481430" : null);
      if (id && oldChannel && oldChannel !== env.PANEL_CHANNEL_ID) {
        const old = "/channels/" + oldChannel + "/messages/";
        try {
          await discord(env, "PATCH", old + id, {
            flags: CARD_FLAG,
            content: null,
            embeds: [],
            components: [
              {
                type: 10,
                content:
                  "ATM10 제어판이 <#" +
                  env.PANEL_CHANNEL_ID +
                  ">로 이동했습니다.",
              },
            ],
            allowed_mentions: { parse: [] },
          });
        } catch (e) {
          if (e.status !== 404) throw e;
        }
        try {
          await discord(env, "DELETE", old + "pins/" + id);
        } catch (e) {
          if (e.status !== 404) throw e;
        }
        await db.delete(["panelId", "pinned", "panelContent", "panelChannel"]);
        id = null;
      }
      if (!id) {
        // Recover the earlier pinned panel if the binding is ever re-created.
        const pins = await discord(
          env,
          "GET",
          path + "/messages/pins?limit=50",
        );
        const previous = pins.items
          ?.map((x) => x.message)
          .find(
            (x) =>
              x.author?.id === env.DISCORD_APPLICATION_ID &&
              hasPowerButton(x.components),
          );
        id = previous?.id;
        if (!id) {
          const created = await discord(env, "POST", path + "/messages", {
            ...payload,
            nonce: "atm10" + env.PANEL_CHANNEL_ID,
            enforce_nonce: true,
          });
          id = created.id;
        }
        await db.put({ panelId: id, panelChannel: env.PANEL_CHANNEL_ID });
      }
      const content = JSON.stringify(payload);
      if ((await db.get("panelContent")) !== content) {
        try {
          await discord(env, "PATCH", path + "/messages/" + id, {
            ...payload,
            content: null,
            embeds: [],
          });
        } catch (e) {
          if (e.status === 404)
            await db.delete(["panelId", "pinned", "panelContent"]);
          throw e;
        }
        await db.put("panelContent", content);
      }
      if (!(await db.get("guildCommandsV1"))) {
        const app = "/applications/" + env.DISCORD_APPLICATION_ID;
        const commands = [
          ["켜기", "PC를 깨우거나 게임 상태를 확인합니다"],
          ["끄기", "접속자가 없을 때 ATM10을 종료합니다"],
          ["상태", "ATM10 상태를 확인합니다"],
        ];
        await discord(
          env,
          "PUT",
          app + "/guilds/" + env.DISCORD_GUILD_ID + "/commands",
          commands.map(([name, description]) => ({
            name,
            description,
            type: 1,
          })),
        );
        for (const old of await discord(env, "GET", app + "/commands")) {
          if (["관심", "채널"].includes(old.name))
            await discord(env, "DELETE", app + "/commands/" + old.id);
        }
        await db.put("guildCommandsV1", true);
      }
      if ((await db.get("pinned")) !== id) {
        try {
          await discord(env, "PUT", path + "/messages/pins/" + id);
        } catch (e) {
          if (e.status === 404)
            await db.delete(["panelId", "pinned", "panelContent"]);
          throw e;
        }
        await db.put("pinned", id);
      }
    } finally {
      await db.delete("panelLease");
    }
  }
}

function call(env, data) {
  const obj = env.CONTROL.get(env.CONTROL.idFromName("atm10"));
  return obj
    .fetch("https://control.internal/state", {
      method: "POST",
      body: JSON.stringify(data),
    })
    .then((r) => {
      if (!r.ok) throw Error("Control state unavailable");
      return r.json();
    });
}
async function dispatchWake(env, id) {
  const r = await fetch(
    "https://api.github.com/repos/Handoni/BUSHIRI/actions/workflows/wake.yml/dispatches",
    {
      method: "POST",
      headers: {
        Authorization: "Bearer " + env.WAKE_DISPATCH_TOKEN,
        Accept: "application/vnd.github+json",
        "User-Agent": "BUSHIRI-ATM10",
      },
      body: JSON.stringify({ ref: "main", inputs: { request_id: id } }),
    },
  );
  if (!r.ok) throw Error("GitHub wake dispatch HTTP " + r.status);
}
const reply = (text) =>
  json({
    type: 4,
    data: {
      content: text,
      flags: 64,
      allowed_mentions: { parse: [] },
    },
  });
const commands = new Map([
  ["켜기", "power"],
  ["끄기", "stop"],
  ["상태", "status"],
]);
export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(call(env, { op: "sync" }));
  },
  async fetch(request, env, ctx) {
    const path = new URL(request.url).pathname;
    if (path === "/health" && request.method === "GET")
      return json({ ok: true, service: "bushiri-atm10" });
    if (
      path === "/api/agent/panel" &&
      request.method === "GET" &&
      authorized(request, env.HOST_TOKEN)
    )
      return json(
        await call(env, {
          op: "panelInfo",
          live: new URL(request.url).searchParams.get("live") === "1",
        }),
      );
    if (
      path === "/api/agent/panel" &&
      request.method === "POST" &&
      authorized(request, env.HOST_TOKEN)
    ) {
      ctx.waitUntil(call(env, { op: "sync" }));
      return json({ scheduled: true }, 202);
    }
    if (request.method !== "POST") return json({ error: "Not Found" }, 404);
    if (path === "/api/agent/wake-check") {
      if (!authorized(request, env.HOST_TOKEN))
        return json({ error: "Unauthorized" }, 401);
      if (!env.WAKE_DISPATCH_TOKEN)
        return json({ error: "Wake token missing" }, 503);
      // The default smoke test sends no packet. A live UDP check requires an awake host.
      const udp = new URL(request.url).searchParams.get("udp") === "1";
      let id = "00000000000000000000";
      if (udp) {
        id =
          "00" +
          Date.now() +
          String(crypto.getRandomValues(new Uint16Array(1))[0]).padStart(
            5,
            "0",
          );
        const probe = await call(env, { op: "armUdpTest", id });
        if (!probe.armed)
          return json({ error: "Host offline or a UDP check is pending" }, 409);
      }
      try {
        await dispatchWake(env, id);
        return json({ dispatched: true });
      } catch (e) {
        return json({ error: e.message }, 502);
      }
    }
    if (path === "/api/agent/presence") {
      if (!authorized(request, env.HOST_TOKEN))
        return json({ error: "Unauthorized" }, 401);
      const p = await request.json().catch(() => null);
      if (
        typeof p?.generation !== "string" ||
        !p.generation.length ||
        p.generation.length > 100 ||
        !Number.isSafeInteger(p.players) ||
        p.players < 0
      )
        return json({ error: "Invalid presence" }, 400);
      return json(
        await call(env, {
          op: "presence",
          generation: p.generation,
          players: p.players,
        }),
      );
    }
    if (path === "/api/agent/host" || path === "/api/agent/relay") {
      const host = path.endsWith("/host");
      if (!authorized(request, host ? env.HOST_TOKEN : env.RELAY_TOKEN))
        return json({ error: "Unauthorized" }, 401);
      const body = await request.json().catch(() => null);
      if (!body || (host && !validState(body.status)))
        return json({ error: "Invalid report" }, 400);
      const players =
        Number.isSafeInteger(body.players) && body.players >= 0
          ? body.players
          : null;
      const notes = new Set([
        "접속자가 있어 종료 취소",
        "인원 확인 실패 · 종료 취소",
        "게임 정상 종료 · PC 유휴 대기",
        "게임 시작 요청 처리",
        "PC 자동 종료 예약 취소",
        "입력 감지 · PC 종료 예약 취소",
      ]);
      return json(
        await call(
          env,
          host
            ? {
                op: "host",
                generation:
                  typeof body.generation === "string"
                    ? body.generation.slice(0, 100)
                    : null,
                status: body.status,
                players,
                note: notes.has(body.note) ? body.note : null,
              }
            : { op: "relay", once: body.once === true },
        ),
      );
    }
    if (path === "/api/agent/wan-target") {
      if (!(await isWakeRunner(request)))
        return json({ error: "Unauthorized" }, 401);
      const { id } = await request.json();
      const pending =
        typeof id === "string" && id.startsWith("00")
          ? await call(env, { op: "claimUdpTest", id })
          : await call(env, { op: "relay", once: true });
      if (!pending.wake || pending.wake !== id) return json({ send: false });
      if (!env.WAKE_MAC || !env.GAME_ADDRESS || !env.WAKE_PORT)
        return json({ error: "Wake target unavailable" }, 503);
      return json({
        send: true,
        mac: env.WAKE_MAC,
        destination: env.GAME_ADDRESS.split(":")[0],
        port: Number(env.WAKE_PORT),
      });
    }
    if (path !== "/api/discord/interactions")
      return json({ error: "Not Found" }, 404);
    const body = await request.text();
    if (!(await verified(request, body, env.DISCORD_PUBLIC_KEY)))
      return json({ error: "Invalid request signature" }, 401);
    const i = JSON.parse(body);
    if (i.type === 1) return json({ type: 1 });
    if (!permitted(i, env))
      return reply(
        "이 서버의 지정 채널에서 허용된 사용자만 조작할 수 있습니다.",
      );
    const name =
      i.type === 2
        ? commands.get(i.data?.name)
        : i.type === 3 && i.data?.component_type === 2
          ? { "atm:power": "power", "atm:start": "start", "atm:stop": "stop" }[
              i.data.custom_id
            ]
          : null;
    if (!name || !/^\d{15,22}$/.test(i.id))
      return reply("사용할 수 없는 명령입니다.");
    const r = await call(env, { op: "command", name, id: i.id });
    return i.type === 3 && r.quiet ? json({ type: 6 }) : reply(r.text);
  },
};
