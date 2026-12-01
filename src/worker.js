import {confirmation, json, panel, transition, validState} from "./control.js";

function hexBytes(hex, length) {
  if (typeof hex !== "string" || hex.length !== length * 2 || !/^[\da-f]+$/i.test(hex)) return null;
  return Uint8Array.from(hex.match(/../g), byte => parseInt(byte, 16));
}
export async function verified(request, body, publicKey, now = Date.now()) {
  const ts = request.headers.get("X-Signature-Timestamp");
  const sig = hexBytes(request.headers.get("X-Signature-Ed25519"), 64);
  const key = hexBytes(publicKey, 32);
  if (!key || !sig || !/^\d{10}$/.test(ts ?? "") || Math.abs(now - Number(ts) * 1000) > 300000) return false;
  const imported = await crypto.subtle.importKey("raw",key,{name:"Ed25519"},false,["verify"]);
  return crypto.subtle.verify("Ed25519",imported,sig,new TextEncoder().encode(ts+body));
}
function authorized(request, token) {
  return typeof token === "string" && token.length >= 32 && request.headers.get("Authorization") === "Bearer "+token;
}
export function permitted(i, env) {
  if(i.application_id !== env.DISCORD_APPLICATION_ID || i.guild_id !== env.DISCORD_GUILD_ID || i.channel_id !== env.PANEL_CHANNEL_ID || !i.member || i.member.user?.bot) return false;
  if(!env.OPERATOR_ROLE_ID) return true;
  return i.member.roles?.includes(env.OPERATOR_ROLE_ID) || (/^\d+$/.test(i.member.permissions ?? "") && (BigInt(i.member.permissions) & 40n) !== 0n);
}

async function discord(env, method, path, body) {
  const r=await fetch("https://discord.com/api/v10"+path,{method, headers:{Authorization:"Bot "+env.DISCORD_BOT_TOKEN,"Content-Type":"application/json"},body:body===undefined?undefined:JSON.stringify(body)});
  if (!r.ok) throw Object.assign(Error("Discord "+method+" HTTP "+r.status),{status:r.status});
  return r.status===204?null:r.json();
}

export class AtmControl {
  constructor(ctx, env) { this.ctx=ctx; this.env=env; }
  async fetch(request) {
    const req=await request.json();
    if(req.op === "sync") {
      try {await this.syncPanel(); await this.ctx.storage.delete("panelError");}
      catch(e){await this.ctx.storage.put("panelError",String(e.message).slice(0,160)); throw e;}
      return json({ok:true});
    }
    if(req.op==="panelInfo"){
      const db=this.ctx.storage;
      return json({message:await db.get("panelId"),pinned:await db.get("pinned"),
        commands:!!await db.get("guildCommandsV1"),error:await db.get("panelError")});
    }
    return json(await this.ctx.storage.transaction(async store=>{
      const state=(await store.get("state")) ?? {};
      const result=transition(state,req,Date.now());
      if(req.op !== "relay" && !(req.op==="command" && req.name==="status")) await store.put("state",state);
      return result;
    }));
  }
  async syncPanel() {
    const db=this.ctx.storage, env=this.env;
    if(!env.DISCORD_BOT_TOKEN) throw Error("Configure DISCORD_BOT_TOKEN");
    const lease=await db.transaction(async tx=>{
      const now=Date.now();
      if((await tx.get("panelLease") ?? 0)>now) return false;
      await tx.put("panelLease",now+120000);
      return true;
    });
    if(!lease) return;
    try {
      const path="/channels/"+env.PANEL_CHANNEL_ID;
      const state=await db.get("state") ?? {};
      const payload=panel(state,env,Date.now());
      let id=await db.get("panelId");
      if(!id){
        // Recover the earlier pinned panel if the binding is ever re-created.
        const pins=await discord(env,"GET",path+"/messages/pins?limit=50");
        const previous=pins.items?.map(x=>x.message).find(x=>x.author?.id===env.DISCORD_APPLICATION_ID && x.components?.some(r=>r.components?.some(b=>b.custom_id==="atm:power")));
        id=previous?.id;
        if(!id) {
          const created=await discord(env,"POST",path+"/messages",{...payload,nonce:"bushiri-atm10-panel-v1",enforce_nonce:true});
          id=created.id;
        }
        await db.put("panelId",id);
      }
      if(await db.get("pinned")!==id) {
        try { await discord(env,"PUT",path+"/messages/pins/"+id); }
        catch(e){if(e.status===404) await db.delete(["panelId","pinned","panelContent"]); throw e;}
        await db.put("pinned",id);
      }
      const content=JSON.stringify(payload);
      if(await db.get("panelContent")!==content) {
        try {await discord(env,"PATCH",path+"/messages/"+id,payload);}
        catch(e){if(e.status===404) await db.delete(["panelId","pinned","panelContent"]); throw e;}
        await db.put("panelContent",content);
      }
      if(!await db.get("guildCommandsV1")) {
        const app="/applications/"+env.DISCORD_APPLICATION_ID;
        const commands=[["켜기","PC를 깨우거나 게임 상태를 확인합니다"],["끄기","접속자가 없을 때 ATM10을 종료합니다"],["상태","ATM10 상태를 확인합니다"]];
        await discord(env,"PUT",app+"/guilds/"+env.DISCORD_GUILD_ID+"/commands",commands.map(([name,description])=>({name,description,type:1})));
        for(const old of await discord(env,"GET",app+"/commands")) {
          if(["관심","채널"].includes(old.name)) await discord(env,"DELETE",app+"/commands/"+old.id);
        }
        await db.put("guildCommandsV1",true);
      }
    } finally {await db.delete("panelLease");}
  }
}

function call(env, data) {
  const obj=env.CONTROL.get(env.CONTROL.idFromName("atm10"));
  return obj.fetch("https://control.internal/state",{method:"POST",body:JSON.stringify(data)}).then(r=>{
    if(!r.ok) throw Error("Control state unavailable");
    return r.json();
  });
}
async function dispatchWake(env,id) {
  const r=await fetch("https://api.github.com/repos/Handoni/BUSHIRI/actions/workflows/wake.yml/dispatches",{
    method:"POST", headers:{Authorization:"Bearer "+env.WAKE_DISPATCH_TOKEN,Accept:"application/vnd.github+json","User-Agent":"BUSHIRI-ATM10"},
    body:JSON.stringify({ref:"main",inputs:{request_id:id}})
  });
  if(!r.ok) throw Error("GitHub wake dispatch HTTP "+r.status);
}
const reply=(text,confirm=false)=>json({type:4,data:{content:text,flags:64,allowed_mentions:{parse:[]},components:confirm?confirmation():[]}});
const commands=new Map([["켜기","power"],["끄기","stop"],["상태","status"]]);
export default {
  async scheduled(event,env,ctx){ctx.waitUntil(call(env,{op:"sync"}));},
  async fetch(request,env,ctx) {
    const path=new URL(request.url).pathname;
    if(path==="/health" && request.method==="GET") return json({ok:true,service:"bushiri-atm10"});
    if(path==="/api/agent/panel" && request.method==="GET" && authorized(request,env.HOST_TOKEN))
      return json(await call(env,{op:"panelInfo"}));
    if(request.method!=="POST") return json({error:"Not Found"},404);
    if(path==="/api/agent/host" || path==="/api/agent/relay") {
      const host=path.endsWith("/host");
      if(!authorized(request,host?env.HOST_TOKEN:env.RELAY_TOKEN)) return json({error:"Unauthorized"},401);
      const body=await request.json().catch(()=>null);
      if(!body || (host && !validState(body.status))) return json({error:"Invalid report"},400);
      const players=Number.isSafeInteger(body.players) && body.players>=0?body.players:null;
      const notes=new Set(["접속자가 있어 종료 취소","인원 확인 실패 · 종료 취소","게임 정상 종료 · PC 유휴 대기","게임 시작 요청 처리"]);
      return json(await call(env,host?{op:"host",status:body.status,players,note:notes.has(body.note)?body.note:null}:{op:"relay"}));
    }
    if(path!=="/api/discord/interactions") return json({error:"Not Found"},404);
    const body=await request.text();
    if(!await verified(request,body,env.DISCORD_PUBLIC_KEY)) return json({error:"Invalid request signature"},401);
    const i=JSON.parse(body);
    if(i.type===1) return json({type:1});
    if(!permitted(i,env)) return reply("이 서버의 지정 채널에서 허용된 사용자만 조작할 수 있습니다.");
    const name=i.type===2?commands.get(i.data?.name):i.type===3 && i.data?.component_type===2?({ "atm:power":"power","atm:start":"start","atm:stop":"stop"})[i.data.custom_id]:null;
    if(!name || !/^\d{15,22}$/.test(i.id)) return reply("사용할 수 없는 명령입니다.");
    const r=await call(env,{op:"command",name,id:i.id});
    if(r.wake && env.WAKE_DISPATCH_TOKEN) ctx.waitUntil(dispatchWake(env,i.id).catch(e=>console.error(e.message)));
    return reply(r.text,r.confirm);
  }
};
