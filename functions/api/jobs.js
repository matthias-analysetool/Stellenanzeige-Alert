export async function onRequestGet(context) {
  const { env, request } = context;
  const url = new URL(request.url);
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
