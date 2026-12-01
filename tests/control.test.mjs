import test from "node:test";
import assert from "node:assert/strict";
import { panel, transition } from "../src/control.js";
import worker, { permitted, verified } from "../src/worker.js";

const now = 1_800_000_000_000;
function press(s, name, n = 1) {
  return transition(
    s,
    { op: "command", name, id: String(1400000000000000000n + BigInt(n)) },
    now,
  );
}
const heartbeat = (s, status, players) =>
  transition(s, { op: "host", status, players, note: null }, now);
test("UDP receipt test needs a fresh host and a matching one-time request", () => {
  const s = {},
    id = "00180000000000012345";
  const arm = () => transition(s, { op: "armUdpTest", id }, now);
  const claim = (at = now, key = id) =>
    transition(s, { op: "claimUdpTest", id: key }, at).wake;
  assert.equal(arm().armed, false);
  heartbeat(s, "stopped", null);
  assert.equal(arm().armed, true);
  assert.equal(arm().armed, false);
  assert.equal(claim(now, "00000000000000000000"), null);
  assert.equal(claim(now + 46000), null);
  assert.equal(claim(), id);
  assert.equal(claim(), null);
  assert.equal(s.intent, undefined);
});
test("live membership updates buttons immediately and ignores stale generation or cached pings", () => {
  const s = {};
  const host = { op: "host", generation: "A", status: "running", players: 0 };
  transition(s, host, now);
  const event = { op: "presence", generation: "A", players: 1 };
  assert.equal(transition(s, event, now + 1).accepted, true);
  const canStop = () =>
    !panel(s, {}, now + 5).components[0].components.at(-1).components[1]
      .disabled;
  assert.equal(canStop(), false);
  transition(s, host, now + 2);
  assert.equal(canStop(), false);
  assert.equal(
    transition(s, { ...event, generation: "B", players: 0 }, now + 3).accepted,
    false,
  );
  transition(s, { ...event, players: 0 }, now + 4);
  assert.equal(canStop(), true);
  transition(s, { ...host, status: "stopped" }, now + 5);
  assert.equal(transition(s, event, now + 6).accepted, false);
});
test("offline wake is finite, idempotent and cancelled by a later stop", () => {
  const s = {};
  assert.equal(press(s, "power").wake, true);
  assert.equal(transition(s, { op: "relay" }, now).wake, s.intent.id);
  assert.match(press(s, "power").text, /이미/);
  assert.equal(transition(s, { op: "relay" }, now + 600001).wake, null);
  press(s, "stop", 2);
  assert.equal(transition(s, { op: "relay" }, now).wake, null);
});
test("one click starts the online game and updates the card without a reply", () => {
  const s = {};
  heartbeat(s, "stopped", 0);
  assert.equal(press(s, "power").quiet, true);
  const id = s.intent.id;
  assert.equal(heartbeat(s, "stopped", null).intent.action, "start");
  assert.equal(press(s, "power", 2).quiet, true);
  assert.equal(s.intent.id, id);
  const card = panel(s, {}, now).components[0].components;
  assert.match(JSON.stringify(card), /서버 시작 중/);
  assert.equal(card.at(-1).components[0].disabled, true);
  assert.equal(heartbeat(s, "starting", null).intent, null);
  assert.equal(transition(s, { op: "relay" }, now).wake, null);
  heartbeat(s, "running", 2);
  assert.match(press(s, "power", 3).text, /ON/);
});
test("card shows PC boot first and game startup as soon as the host reports", () => {
  const s = {};
  press(s, "power");
  assert.match(JSON.stringify(panel(s, {}, now)), /PC 시작 중/);
  heartbeat(s, "stopped", null);
  assert.match(JSON.stringify(panel(s, {}, now)), /서버 시작 중/);
  heartbeat(s, "running", 0);
  assert.equal(transition(s, { op: "relay" }, now + 46000).wake, null);
});
test("a start pressed right after physical shutdown becomes a wake when the heartbeat expires", () => {
  const s = {};
  heartbeat(s, "stopped", null);
  assert.equal(press(s, "power").wake, false);
  assert.equal(
    transition(s, { op: "relay", once: true }, now + 46_000).wake,
    s.intent.id,
  );
});
test("stop fails closed on players, unknown count, startup and stale hosts", () => {
  for (const [status, players] of [
    ["running", 1],
    ["running", null],
    ["starting", 0],
    ["unmanaged", 0],
  ]) {
    const s = {};
    heartbeat(s, status, players);
    press(s, "stop");
    assert.equal(s.intent, undefined);
  }
  const s = {};
  heartbeat(s, "running", 0);
  press(s, "stop");
  assert.equal(s.intent.action, "stop");
});
test("panel distinguishes server shutdown from loss of observation", () => {
  const s = {};
  heartbeat(s, "running", 2);
  const card = panel(s, { GAME_ADDRESS: "mc.example" }, now);
  assert.equal(card.flags, 32768);
  assert.equal(card.components[0].type, 17);
  assert.match(JSON.stringify(card), /접속 인원\*\*\s+2명/);
  assert.match(
    JSON.stringify(panel(s, {}, now + 46000)),
    /PC 전원\*\*\s+응답 없음/,
  );
  assert.equal(card.components[0].components.at(-1).components.length, 2);
  const disabled = () =>
    panel(s, {}, now)
      .components[0].components.at(-1)
      .components.map((b) => b.disabled);
  assert.deepEqual(disabled(), [true, true]);
  heartbeat(s, "running", 0);
  assert.deepEqual(disabled(), [true, false]);
  heartbeat(s, "stopped", null);
  assert.deepEqual(disabled(), [false, true]);
});
test("guild, app and channel scope plus optional operator role", () => {
  const env = {
    DISCORD_APPLICATION_ID: "a",
    DISCORD_GUILD_ID: "g",
    PANEL_CHANNEL_ID: "c",
  };
  const i = {
    application_id: "a",
    guild_id: "g",
    channel_id: "c",
    member: { user: {}, roles: [] },
  };
  assert.equal(permitted(i, env), true);
  assert.equal(permitted({ ...i, channel_id: "other" }, env), false);
  assert.equal(Boolean(permitted(i, { ...env, OPERATOR_ROLE_ID: "r" })), false);
});
test("a signed start button silently acknowledges and writes one start intent", async () => {
  const state = {};
  const clock = Date.now();
  transition(state, { op: "host", status: "stopped", players: null }, clock);
  const keys = await crypto.subtle.generateKey({ name: "Ed25519" }, true, [
    "sign",
    "verify",
  ]);
  const body = JSON.stringify({
    id: "1400000000000000001",
    type: 3,
    application_id: "app",
    guild_id: "guild",
    channel_id: "channel",
    member: { user: {} },
    data: { component_type: 2, custom_id: "atm:power" },
  });
  const ts = String(Math.floor(clock / 1000));
  const sig = await crypto.subtle.sign(
    "Ed25519",
    keys.privateKey,
    new TextEncoder().encode(ts + body),
  );
  const req = new Request("https://test/api/discord/interactions", {
    method: "POST",
    body,
    headers: {
      "X-Signature-Timestamp": ts,
      "X-Signature-Ed25519": Buffer.from(sig).toString("hex"),
    },
  });
  const env = {
    DISCORD_APPLICATION_ID: "app",
    DISCORD_GUILD_ID: "guild",
    PANEL_CHANNEL_ID: "channel",
    DISCORD_PUBLIC_KEY: Buffer.from(
      await crypto.subtle.exportKey("raw", keys.publicKey),
    ).toString("hex"),
    CONTROL: {
      idFromName: (name) => name,
      get: () => ({
        fetch: async (_url, init) =>
          Response.json(transition(state, JSON.parse(init.body), clock)),
      }),
    },
  };
  assert.deepEqual(await (await worker.fetch(req, env, {})).json(), {
    type: 6,
  });
  assert.equal(state.intent.action, "start");
});
test("signed Discord PING is accepted, stale, unsigned and modified requests are rejected", async () => {
  const keys = await crypto.subtle.generateKey({ name: "Ed25519" }, true, [
    "sign",
    "verify",
  ]);
  const publicKey = Buffer.from(
    await crypto.subtle.exportKey("raw", keys.publicKey),
  ).toString("hex");
  const ts = String(Math.floor(Date.now() / 1000)),
    body = '{"type":1}';
  const sig = Buffer.from(
    await crypto.subtle.sign(
      "Ed25519",
      keys.privateKey,
      new TextEncoder().encode(ts + body),
    ),
  ).toString("hex");
  const make = () =>
    new Request("https://test/api/discord/interactions", {
      method: "POST",
      headers: { "X-Signature-Timestamp": ts, "X-Signature-Ed25519": sig },
      body,
    });
  assert.deepEqual(
    await (
      await worker.fetch(make(), { DISCORD_PUBLIC_KEY: publicKey }, {})
    ).json(),
    { type: 1 },
  );
  assert.equal(await verified(make(), body + " ", publicKey), false);
  assert.equal(
    await verified(make(), body, publicKey, Date.now() + 310000),
    false,
  );
  assert.equal(
    (
      await worker.fetch(
        new Request("https://test/api/discord/interactions", {
          method: "POST",
          body,
        }),
        { DISCORD_PUBLIC_KEY: publicKey },
        {},
      )
    ).status,
    401,
  );
});
