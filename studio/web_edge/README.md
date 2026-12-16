# EDOPro ROES Studio Edge Worker

Stateless, zero-secret Cloudflare Worker providing:
- `GET /health` health check endpoint.
- `GET|POST|OPTIONS /proxy?url=<encoded>` strict allowlisted GitHub CORS proxy for Browser Studio GitHub Device OAuth and release pack/asset fetch & upload.
- `GET /room/<roomId>/ws?role=host|guest` and `GET /room/<roomId>/status` ephemeral room relay backed by `RoomRelayDO` Durable Objects with 10-minute idle TTL cleanup.

## Zero-Secret Stateless Design

This Worker stores **no secrets, no OAuth client secrets, no GitHub tokens, and no persistent user data**:
- GitHub Device Flow OAuth runs directly in the browser, using `/proxy` only to bridge browser CORS for `github.com/login/device/code` and `github.com/login/oauth/access_token`.
- Requests are validated against a strict HTTPS allowlist (rejecting HTTP, IP literals, localhost, arbitrary domains, and disallowed HTTP methods with `403`).
- GitHub release download redirects are manually inspected and only followed to `objects.githubusercontent.com` or `release-assets.githubusercontent.com`, with `Authorization` and `Cookie` headers stripped before following.
- Request and response payloads are capped at `25 MB` (`413` on overflow), and tokens, auth headers, and bodies are never logged.
- `RoomRelayDO` keeps only ephemeral in-memory WebSocket connections plus a `lastActivityAt` timestamp for its 10-minute idle TTL alarm, after which all room state is deleted.

## 1-Command Deploy

From `studio/web_edge/`:

```bash
npx wrangler deploy
```

Optionally configure `ALLOWED_ORIGINS` in `wrangler.toml` under `[vars]` (comma-separated origins) to restrict CORS from `"*"` to your deployed Studio frontend origin(s).

## Running Tests

Zero third-party npm dependencies are required. Run with Node 20+ / Node 26:

```bash
node --test test/worker.test.mjs
```
