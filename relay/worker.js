// Cloudflare Worker that relays FPL API requests for the league site.
//
// FPL refuses requests from Cloud Run's shared outgoing addresses but accepts
// Cloudflare's, so the site fetches FPL data through this Worker.
// It only passes on GET requests for /api/... that carry the right
// X-Relay-Secret header, so nobody else can use it as a general proxy.
//
// Setup: paste this into the Worker's code editor and deploy. Then, in the
// Worker's Settings > Variables and Secrets, add a Secret named RELAY_SECRET.
// Give Cloud Run the same value as FPL_RELAY_SECRET, and set FPL_API_URL to
// https://<this worker's address>/api

const FPL = "https://fantasy.premierleague.com";

export default {
  async fetch(request, env) {
    if (request.method !== "GET") {
      return new Response("Method not allowed", { status: 405 });
    }
    if (!env.RELAY_SECRET || request.headers.get("X-Relay-Secret") !== env.RELAY_SECRET) {
      // 401, not 403, so a wrong secret can't be mistaken for FPL refusing us.
      return new Response("Unauthorized", { status: 401 });
    }
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/api/")) {
      return new Response("Not found", { status: 404 });
    }
    const upstream = await fetch(FPL + url.pathname + url.search, {
      headers: {
        "User-Agent": request.headers.get("User-Agent") || "fpl-league-site",
        Accept: "application/json",
      },
    });
    return new Response(upstream.body, {
      status: upstream.status,
      headers: { "Content-Type": upstream.headers.get("Content-Type") || "application/json" },
    });
  },
};
