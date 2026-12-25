export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/api/jobs" && request.method === "GET") {
      return handleJobs(url, env);
    }

    if (url.pathname === "/api/refresh" && request.method === "POST") {
      return handleRefresh(env);
    }

    if (env.ASSETS) {
      return env.ASSETS.fetch(request);
    }

    return new Response("Not found", { status: 404 });
  },
};

async function handleJobs(url, env) {
  const ampel = url.searchParams.get("ampel");
  const q = (url.searchParams.get("q") || "").trim();

  const baseUrl = (env.SUPABASE_URL || "").replace(/\/+$/, "");
  const key = env.SUPABASE_SERVICE_KEY || "";

  if (!baseUrl || !key) {
    return new Response(JSON.stringify({ error: "Missing Supabase env vars" }), {
      status: 500,
      headers: { "Content-Type": "application/json" },
    });
  }

  const params = new URLSearchParams({
    select: "id,quelle,titel,firma,ort,url,kategorien,gehalt_min,gehalt_max,score,ampel,veroeffentlicht_am",
    order: "score.desc,id.desc",
    limit: "100",
  });

  if (ampel && ["GRUEN", "GELB", "ROT"].includes(ampel)) {
    params.set("ampel", `eq.${ampel}`);
  }
  if (q) {
    const safe = q.replace(/[%*,]/g, "");
    params.set("or", `(titel.ilike.*${safe}*,firma.ilike.*${safe}*,ort.ilike.*${safe}*)`);
  }

  const res = await fetch(`${baseUrl}/rest/v1/jobs?${params.toString()}`, {
    headers: {
      apikey: key,
      Authorization: `Bearer ${key}`,
    },
  });

  const text = await res.text();
  return new Response(text, {
    status: res.status,
    headers: {
      "Content-Type": "application/json",
      "Cache-Control": "no-store",
    },
  });
}

async function handleRefresh(env) {
  const token = env.GITHUB_TOKEN || "";

  if (!token) {
    return new Response(JSON.stringify({ error: "Missing GITHUB_TOKEN" }), {
      status: 500,
      headers: { "Content-Type": "application/json" },
    });
  }

  const res = await fetch(
    "https://api.github.com/repos/matthias-analysetool/Stellenanzeige-Alert/actions/workflows/scan.yml/dispatches",
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
        "User-Agent": "Cloudflare-Worker-Job-Radar",
      },
      body: JSON.stringify({ ref: "main" }),
    }
  );

  if (res.status === 204) {
    return new Response(JSON.stringify({ ok: true, message: "Scan gestartet" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }

  const errText = await res.text();
  return new Response(JSON.stringify({ ok: false, status: res.status, detail: errText }), {
    status: res.status,
    headers: { "Content-Type": "application/json" },
  });
}
