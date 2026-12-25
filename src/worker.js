export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    try {
      if (url.pathname === "/api/health" && request.method === "GET") {
        return jsonResponse({
          ok: true,
          hasSupabaseUrl: Boolean((env.SUPABASE_URL || "").trim()),
          hasSupabaseKey: Boolean((env.SUPABASE_SERVICE_KEY || "").trim()),
          hasGithubToken: Boolean((env.GITHUB_TOKEN || "").trim()),
        });
      }

      if (url.pathname === "/api/jobs" && request.method === "GET") {
        return await handleJobs(url, env);
      }

      if (url.pathname === "/api/refresh" && request.method === "POST") {
        return await handleRefresh(env);
      }

      if (env.ASSETS && typeof env.ASSETS.fetch === "function") {
        const assetRes = await env.ASSETS.fetch(request);
        if (assetRes.status !== 404 || url.pathname === "/") {
          return assetRes;
        }
        return env.ASSETS.fetch(new URL("/index.html", url.origin));
      }

      return jsonResponse({ error: "ASSETS binding missing" }, 500);
    } catch (err) {
      return jsonResponse(
        {
          error: "Worker exception",
          name: err && err.name ? err.name : "Error",
          message: err && err.message ? err.message : String(err),
        },
        500
      );
    }
  },
};

function jsonResponse(payload, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...extraHeaders,
    },
  });
}

async function handleJobs(url, env) {
  const ampel = url.searchParams.get("ampel");
  const q = (url.searchParams.get("q") || "").trim();

  const rawUrl = (env.SUPABASE_URL || "").trim().replace(/\/+$/, "");
  const key = (env.SUPABASE_SERVICE_KEY || "").trim();

  if (!rawUrl || !key) {
    return jsonResponse({ error: "Missing Supabase env vars" }, 500);
  }

  let supabaseOrigin;
  try {
    supabaseOrigin = new URL(rawUrl).origin;
  } catch {
    return jsonResponse({ error: "Invalid SUPABASE_URL format" }, 500);
  }

  const params = new URLSearchParams({
    select:
      "id,quelle,titel,firma,ort,url,kategorien,gehalt_min,gehalt_max,score,ampel,veroeffentlicht_am",
    order: "score.desc,id.desc",
    limit: "100",
  });

  if (ampel && ["GRUEN", "GELB", "ROT"].includes(ampel)) {
    params.set("ampel", `eq.${ampel}`);
  }
  if (q) {
    const safe = q.replace(/[%*,()]/g, "");
    if (safe) {
      params.set(
        "or",
        `(titel.ilike.*${safe}*,firma.ilike.*${safe}*,ort.ilike.*${safe}*)`
      );
    }
  }

  const endpoint = `${supabaseOrigin}/rest/v1/jobs?${params.toString()}`;
  const res = await fetch(endpoint, {
    headers: {
      apikey: key,
      Authorization: `Bearer ${key}`,
      Accept: "application/json",
    },
  });

  const text = await res.text();
  return new Response(text, {
    status: res.status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

async function handleRefresh(env) {
  const token = (env.GITHUB_TOKEN || "").trim();

  if (!token) {
    return jsonResponse({ error: "Missing GITHUB_TOKEN" }, 500);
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
    return jsonResponse({ ok: true, message: "Scan gestartet" }, 200);
  }

  const detail = await res.text();
  return jsonResponse({ ok: false, status: res.status, detail }, res.status);
}
