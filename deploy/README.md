# Deployment

**Simplest (one small VPS, 1 vCPU / 2 GB RAM is plenty):**

1. `git clone` to `/opt/spherex-time-machine`, then `make setup && make demo-data`.
2. `cd server && go build -o stm-server .`
3. Install `deploy/stm.service` (systemd) and either `deploy/apache.conf` (Apache + certbot) or `deploy/Caddyfile` (Caddy, automatic HTTPS).
4. Optional: `deploy/cron.example` (weekly fresh fields, nightly SQLite backup, cache cleanup).
5. Uptime check: `GET https://<domain>/api/health`.

**Docker:** `docker build -f deploy/Dockerfile -t stm . && docker run -p 8090:8090 -v stm-data:/app/data stm`
(then `docker exec <id> python -m pipeline demo` to precompute the featured fields).

**Static-only (judging / offline demo):** set `STM_BUILDS=0`. The server then only serves precomputed fields and
never contacts IRSA. You can also put `web/` on static hosting (Cloudflare Pages, Netlify) and set
`STM_CORS_ORIGIN` to that origin.

Images are immutable per field ID and cached for a day; put a CDN in front of `/fields/*` if traffic grows.
Analytics: none by default (no cookies except the anonymous voting session).
