export async function onRequestPost(context) {
  const { env } = context;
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
        "User-Agent": "Cloudflare-Pages-Job-Radar",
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
