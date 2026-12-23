const TOKEN_URL =
  "https://mvdapi-auth.montevideo.gub.uy/auth/realms/pci/protocol/openid-connect/token";
const BUSES_URL =
  "https://api.montevideo.gub.uy/api/transportepublico/buses?lines=D8,103";

function montevideoNowIso() {
  const now = new Date();
  const fmt = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "America/Montevideo",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
  const parts = fmt.formatToParts(now);
  const get = (t) => parts.find((p) => p.type === t)?.value || "00";
  const dateStr = `${get("year")}-${get("month")}-${get("day")}`;
  const iso = `${dateStr}T${get("hour")}:${get("minute")}:${get("second")}`;
  return { dateStr, iso };
}

async function fetchAccessToken(env) {
  const body = new URLSearchParams({
    grant_type: "client_credentials",
    client_id: env.IM_CLIENT_ID,
    client_secret: env.IM_CLIENT_SECRET,
  });
  const resp = await fetch(TOKEN_URL, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: body.toString(),
  });
  if (!resp.ok) {
    throw new Error(`Token error ${resp.status}: ${await resp.text()}`);
  }
  const data = await resp.json();
  return data.access_token;
}

function compactBus(b) {
  return {
    busId: b.busId,
    line: b.line,
    lineVariantId: b.lineVariantId,
    frecuencyId: b.frecuencyId,
    frecuency: b.frecuency,
    origin: b.origin,
    destination: b.destination,
    subline: b.subline,
    timestamp: b.timestamp,
    speed: b.speed,
    location: b.location ? { coordinates: b.location.coordinates } : null,
  };
}

async function collectOnce(env) {
  const token = await fetchAccessToken(env);
  const resp = await fetch(BUSES_URL, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!resp.ok) {
    throw new Error(`Buses error ${resp.status}: ${await resp.text()}`);
  }
  const rawBuses = await resp.json();
  const buses = rawBuses.map(compactBus);
  const { dateStr, iso } = montevideoNowIso();
  await env.DB.prepare(
    "INSERT INTO polls (polled_at, poll_date, count, buses_json) VALUES (?, ?, ?, ?)"
  )
    .bind(iso, dateStr, buses.length, JSON.stringify(buses))
    .run();
  return { dateStr, iso, count: buses.length };
}

function unauthorized() {
  return new Response(JSON.stringify({ error: "Unauthorized" }), {
    status: 401,
    headers: { "Content-Type": "application/json" },
  });
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(collectOnce(env));
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const auth = request.headers.get("Authorization") || "";
    if (!env.EXPORT_TOKEN || auth !== `Bearer ${env.EXPORT_TOKEN}`) {
      return unauthorized();
    }

    if (url.pathname === "/status") {
      const { results } = await env.DB.prepare(
        "SELECT poll_date, COUNT(*) AS polls, MIN(polled_at) AS first_poll, MAX(polled_at) AS last_poll FROM polls GROUP BY poll_date ORDER BY poll_date DESC LIMIT 30"
      ).all();
      return Response.json({ days: results });
    }

    if (url.pathname === "/export") {
      const date = url.searchParams.get("date");
      if (!date || !/^\d{4}-\d{2}-\d{2}$/.test(date)) {
        return new Response("Use ?date=YYYY-MM-DD", { status: 400 });
      }
      const { results } = await env.DB.prepare(
        "SELECT polled_at, count, buses_json FROM polls WHERE poll_date = ? ORDER BY id ASC"
      )
        .bind(date)
        .all();
      const lines = results.map((r) =>
        JSON.stringify({
          polled_at: r.polled_at,
          count: r.count,
          buses: JSON.parse(r.buses_json),
        })
      );
      return new Response(lines.join("\n") + (lines.length ? "\n" : ""), {
        headers: { "Content-Type": "application/x-ndjson; charset=utf-8" },
      });
    }

    if (url.pathname === "/trigger" && request.method === "POST") {
      const res = await collectOnce(env);
      return Response.json({ ok: true, ...res });
    }

    return new Response("Not found", { status: 404 });
  },
};
