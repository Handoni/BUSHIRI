import { createRemoteJWKSet, jwtVerify } from "jose";

const issuer = "https://token.actions.githubusercontent.com";
const audience = "bushiri-atm10-wake";
const keys = createRemoteJWKSet(new URL(issuer + "/.well-known/jwks"));
export function trustedWorkflow(claims) {
  return (
    claims.repository_id === "1229054523" &&
    claims.repository_owner_id === "101948889" &&
    claims.workflow_ref ===
      "Handoni/BUSHIRI/.github/workflows/wake.yml@refs/heads/main" &&
    claims.ref === "refs/heads/main" &&
    claims.event_name === "workflow_dispatch"
  );
}
export async function isWakeRunner(request) {
  const header = request.headers.get("Authorization") ?? "";
  if (!header.startsWith("Bearer ")) return false;
  try {
    const { payload } = await jwtVerify(header.slice(7), keys, {
      issuer,
      audience,
      algorithms: ["RS256"],
      maxTokenAge: "10m",
    });
    return trustedWorkflow(payload);
  } catch {
    return false;
  }
}
