import test from "node:test";
import assert from "node:assert/strict";
import {panel,transition} from "../src/control.js";
import worker,{permitted,verified} from "../src/worker.js";

const now=1_800_000_000_000;
function press(s,name,n=1){return transition(s,{op:"command",name,id:String(1400000000000000000n+BigInt(n))},now);}
const heartbeat=(s,status,players)=>transition(s,{op:"host",status,players,note:null},now);
test("offline wake is finite, idempotent and cancelled by a later stop",()=>{
  const s={};
  assert.equal(press(s,"power").wake,true);
  assert.equal(transition(s,{op:"relay"},now).wake,s.intent.id);
  assert.match(press(s,"power").text,/이미/);
  assert.equal(transition(s,{op:"relay"},now+600001).wake,null);
  press(s,"stop",2); assert.equal(transition(s,{op:"relay"},now).wake,null);
});
test("online checks status before offering a separate start",()=>{
  const s={};heartbeat(s,"stopped",0);
  assert.equal(press(s,"power").confirm,true);assert.equal(s.intent,undefined);
  press(s,"start",2);assert.equal(heartbeat(s,"starting",null).intent.action,"start");
  assert.equal(transition(s,{op:"relay"},now).wake,null);
  heartbeat(s,"running",2);assert.match(press(s,"power",3).text,/ON/);
});
test("stop fails closed on players, unknown count, startup and stale hosts",()=>{
  for(const [status,players] of [["running",1],["running",null],["starting",0],["unmanaged",0]]){
    const s={};heartbeat(s,status,players);press(s,"stop");assert.equal(s.intent,undefined);
  }
  const s={};heartbeat(s,"running",0);press(s,"stop");assert.equal(s.intent.action,"stop");
});
test("panel distinguishes server shutdown from loss of observation",()=>{
  const s={};heartbeat(s,"running",2);
  assert.match(panel(s,{GAME_ADDRESS:"mc.example"},now).content,/접속 인원  2명/);
  assert.match(panel(s,{},now+46000).content,/PC 응답 없음/);
  assert.equal(panel(s,{},now).components[0].components.length,2);
});
test("guild, app and channel scope plus optional operator role",()=>{
  const env={DISCORD_APPLICATION_ID:"a",DISCORD_GUILD_ID:"g",PANEL_CHANNEL_ID:"c"};
  const i={application_id:"a",guild_id:"g",channel_id:"c",member:{user:{},roles:[]}};
  assert.equal(permitted(i,env),true);assert.equal(permitted({...i, channel_id:"other"},env),false);
  assert.equal(Boolean(permitted(i,{...env,OPERATOR_ROLE_ID:"r"})),false);
});
test("signed Discord PING is accepted, stale, unsigned and modified requests are rejected",async()=>{
  const keys=await crypto.subtle.generateKey({name:"Ed25519"},true,["sign","verify"]);
  const publicKey=Buffer.from(await crypto.subtle.exportKey("raw",keys.publicKey)).toString("hex");
  const ts=String(Math.floor(Date.now()/1000)),body='{"type":1}';
  const sig=Buffer.from(await crypto.subtle.sign("Ed25519",keys.privateKey,new TextEncoder().encode(ts+body))).toString("hex");
  const make=()=>new Request("https://test/api/discord/interactions",{method:"POST",headers:{"X-Signature-Timestamp":ts,"X-Signature-Ed25519":sig},body});
  assert.deepEqual(await (await worker.fetch(make(),{DISCORD_PUBLIC_KEY:publicKey},{})).json(),{type:1});
  assert.equal(await verified(make(),body+" ",publicKey),false);
  assert.equal(await verified(make(),body,publicKey,Date.now()+310000),false);
  assert.equal((await worker.fetch(new Request("https://test/api/discord/interactions",{method:"POST",body}),{DISCORD_PUBLIC_KEY:publicKey},{})).status,401);
});
