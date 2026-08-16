# olomipay — sign-in / registration outage fix

`olomipay-auth-fix.patch` is a verified fix for an outage in
[godvilconsult-bit/olomipay](https://github.com/godvilconsult-bit/olomipay) where no user
could sign in or create an account. It is kept here because it was produced in an ephemeral
session; it is not code for this repository.

Apply it against olomipay (it applies cleanly to `98831c4`):

```sh
git am olomipay-auth-fix.patch
```

## Two independent faults, either of which alone breaks both flows

**1. The production web build shipped `http://localhost:3001` as its API base.**
`NEXT_PUBLIC_*` values are inlined into the client bundle at build time, and
`frontend/next.config.js` fell back to localhost whenever `NEXT_PUBLIC_API_URL` was absent.
The frontend had no committed `.env.production` and no `vercel.json`, so a correct build
depended entirely on a deployment-dashboard setting. Every user's browser was posting its
sign-in to its own machine. `.github/workflows/ci.yml` sets the variable explicitly, which
kept CI green while production was broken.

**2. Repeated sign-ins within the same second returned HTTP 500.**
`signRefresh()` signed only `{ userId, type }`, and JWT `iat`/`exp` have one-second
resolution — so two sign-ins in the same second produced a byte-identical token whose
SHA-256 collided on the `RefreshToken.tokenHash` unique index. A double-tapped sign-in
button, routine on the slow mobile connections this app targets, hit it reliably.

## Also fixed

- The Express error handler was registered *above* the routers. Express only routes errors
  to handlers later in the stack than the layer that threw, so router errors fell through to
  Express's built-in handler and returned an HTML page containing a stack trace — which
  clients could not parse, and which leaked source paths publicly.
- Routes were mounted *after* the server began listening, behind a blocking `execSync` of
  `prisma db push`, so `/api/auth/*` answered 404 for the whole boot window after every deploy.
- `JIKO_DB_RESET=1` left set in a deployment silently ran `prisma db push --force-reset` on
  every boot, dropping every table and deleting all users. It now needs a second explicit
  opt-in in production.
- Missing `JWT_SECRET` / `JWT_REFRESH_SECRET` now stop the container at boot with a clear
  message instead of failing silently at request time. Register and login are the only
  endpoints that call `jwt.sign`, so a missing secret broke exactly those two flows while the
  rest of the API kept answering.

## Measurements

| | before | after |
| --- | --- | --- |
| `localhost:3001` in shipped client JS | 5 occurrences (build exit 0, no warning) | 0 |
| 8 concurrent sign-ins | 1×200, 7×500 | 8×200 |
| Auth suite against a real Postgres | — | 14/14 |
| Backend typecheck + existing tests | — | 0 errors, 17/17 |

## Deployment settings this patch cannot fix

1. **Vercel** — if `NEXT_PUBLIC_API_URL` is set to a *wrong* value it still overrides the
   committed `.env.production`. Setting it correctly and redeploying restores sign-in
   immediately, without the patch.
2. **Railway** — confirm `JWT_SECRET` and `JWT_REFRESH_SECRET` are set.
3. **Railway** — confirm `JIKO_DB_RESET` is **not** set.
