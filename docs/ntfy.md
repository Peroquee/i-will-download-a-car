# Push notifications with your own ntfy server (issue #153)

A message on your phone when downloads have **finished** or **failed**, and when the VPN
watchdog or the nightly tests have something to say. The messages travel through **ntfy**, a small
open-source notification server that runs as one more service of this stack. Nothing goes to a
public service: not ntfy.sh, not Pushover, not Telegram.

```
app ──────────┐
watchdog ─────┼──► ntfy (this stack, port NTFY_PORT on the VM's LAN address) ──► your phone (ntfy app)
CI runner ────┘          closed to everyone without a login
```

**LAN only.** The ntfy port is published on `PROXY_BIND` (the VM's LAN address, the same as the web
login), never on `0.0.0.0` and never through the Cloudflare tunnel. The phone gets its messages while
it is at home (or on your home VPN, see [On the road](#on-the-road)).

**Closed until you add users.** `ntfy/server.yml` has `auth-default-access: deny-all`, no sign-up and
no web app. A fresh install lets nobody read or publish. You create three logins below, each
with the least it needs:

| Login | Used by | May | Topics |
|---|---|---|---|
| `ytp-app` (a token) | the app (`NOTIFY_TOKEN`) and the watchdog (`ALERT_TOKEN`) | **write only** | `ytp-jobs`, `ytp-vpn` |
| `ytp-ci` (a token) | the GitLab runner (`NIGHTLY_ALERT_TOKEN`) | **write only** | `ytp-ci` |
| `phone` (a password) | the ntfy app on your phone | **read only** | `ytp-*` |

The tokens and the password are secrets. You type them into `.env` or the GitLab variable yourself;
they do not belong in chat, in a commit or in a log. The app never shows them: the settings page
only says which server it talks to.

## What the app sends

- **A job is done** (video, podcast episode, torrent, direct download) or **failed**.
- **Bundled.** Events are collected until nothing new has finished for 2 minutes (at most 10
  minutes after the first one), then one message goes out: "5 Downloads fertig" with the first 8
  titles, "... und 12 weitere". A whole channel's back catalogue never sends a message per video.
- **Failures** say why ("Chan - Title: no space left on device") and use priority **high** (a failed
  download is no reason to break through do-not-disturb). Finished downloads use the default priority.
- **Not announced:** members-only videos and the failed videos of a back-catalogue run. They stay in
  the app's alert list (Dashboard), as before.
- A tap on the message opens the job list (`NOTIFY_LINK_BASE` + `/dashboard`).
- Which events: **Settings > Notifications** (admin): both, only finished, only errors, off. A
  "Send test message" button sends one message at once and tells you if the server said no.
- A send problem is logged once (the server's name and the reason, never the address or the token),
  retried once after 10 seconds, and never fails a download.

## Setup (once, on the VM)

Every command below is run in the install folder on the VM (`cd ~/youtube-premium` or wherever it
is). Lines starting with `#` are comments: do not type them.

### 1. Get the server running

```bash
# update the way you always do: it fetches this version, makes the folder config/ntfy
# (owned by your PUID:PGID, the user ntfy runs as) and starts the new service
git checkout main
./update.sh

# is it up and healthy? (State "running", Health "healthy")
docker compose ps ntfy

# ask it directly; PROXY_BIND is your VM's LAN address. Expect: {"healthy":true}
curl -s "http://$(grep '^PROXY_BIND=' .env | cut -d= -f2):2586/v1/health"
```

If `ntfy` is not healthy: `docker compose logs ntfy --tail 30`. "permission denied" on `/var/lib/ntfy`
means the folder `config/ntfy` belongs to the wrong user: run `sudo scripts/host/create-layout.sh`
(it fixes the owner and touches nothing else) and `docker compose up -d ntfy`.

### 2. Create the logins

The commands run **inside** the ntfy container (`docker compose exec ntfy ...`). `user add` asks for
a password in the terminal; nothing is shown while you type.

```bash
# three users (each command asks for a password; make it long, you only type it once,
# the app and the runner use tokens, only the phone uses its password)
docker compose exec ntfy ntfy user add --role=user ytp-app
docker compose exec ntfy ntfy user add --role=user ytp-ci
docker compose exec ntfy ntfy user add --role=user phone

# what each may do on which topic ("write-only" can publish but not read, "read-only" the reverse)
docker compose exec ntfy ntfy access ytp-app ytp-jobs write-only
docker compose exec ntfy ntfy access ytp-app ytp-vpn write-only
docker compose exec ntfy ntfy access ytp-ci ytp-ci write-only
docker compose exec ntfy ntfy access phone 'ytp-*' read-only

# one token each for the two machines. The token (tk_...) is printed ONCE: copy it into the
# next step now. Do not paste it anywhere else.
docker compose exec ntfy ntfy token add --label=app ytp-app
docker compose exec ntfy ntfy token add --label=runner ytp-ci

# check the result: the users and their topic rights (no passwords or tokens shown)
docker compose exec ntfy ntfy access
```

Lost a token? `docker compose exec ntfy ntfy token list ytp-app` shows it again, and
`ntfy token remove <token>` revokes it.

### 3. Tell the app (and the watchdog)

Edit `.env` (`nano .env`) and fill in these lines. The address is the one **inside** the stack
(`ntfy` is the service name), so the app does not leave the VM to reach it:

```bash
NOTIFY_URL=http://ntfy:8080/ytp-jobs
NOTIFY_TOKEN=tk_the-app-token-from-step-2
# the app as you open it in the browser (PROXY_BIND, and :PROXY_PORT unless it is 80), no path
NOTIFY_LINK_BASE=http://192.168.178.123
NOTIFY_LANGUAGE=de        # or en
# optional, the VPN watchdog's alerts to the same server (they work without it, see watchdog.md)
ALERT_URL=http://ntfy:8080/ytp-vpn
ALERT_TOKEN=tk_the-same-app-token
```

Then restart what reads them:

```bash
docker compose up -d app watchdog
```

### 4. The phone

1. Install the **ntfy** app: Android (Google Play or F-Droid) or iPhone (App Store).
2. In the app: **+** > topic `ytp-jobs` > **Use another server** > `http://<VM LAN address>:2586`
   (the `PROXY_BIND` address and `NTFY_PORT`) > **Login**: user `phone` and its password.
3. Repeat with topic `ytp-vpn` (and `ytp-ci` if you want the nightly results), same server and login.
4. Android: in the phone's battery settings let the ntfy app run in the background ("unrestricted").
   Without it Android may delay messages. iPhone: see [On the road](#on-the-road), the system only
   wakes the app reliably through Apple's push service.
5. In the web app: **Settings > Notifications > Send test message**. It should arrive within seconds.

### 5. The CI nightly and the other scheduled pipelines (optional)

`scripts/ops/nightly_alert.py` (the nightly network test, the nightly `pip-audit`, the weekly Renovate
run, see [testing.md](testing.md)) sends its failures to `NIGHTLY_ALERT_URL`. Point it at the same
server, topic `ytp-ci`. In GitLab: **Settings > CI/CD > Variables > Add variable**:

| Key | Value | Flags |
|---|---|---|
| `NIGHTLY_ALERT_URL` | `http://<VM LAN address>:2586/ytp-ci` | protected (it cannot be masked: an address has characters a masked value may not) |
| `NIGHTLY_ALERT_TOKEN` | the `ytp-ci` token from step 2 | **protected + masked** |

The **runner must be able to reach the VM's LAN address**. Check it **on the runner's machine**
(the token is typed hidden and not kept in the shell history):

```bash
# 200 means the runner can reach the server
curl -s -o /dev/null -w '%{http_code}\n' http://192.168.178.123:2586/v1/health

# and one real message to the ytp-ci topic: paste the token when asked (nothing is shown)
read -rs -p "ytp-ci token: " T; echo
curl -H "Authorization: Bearer $T" -d "test from the runner" http://192.168.178.123:2586/ytp-ci
unset T
```

If the runner cannot reach the address (a different network, a firewall), the nightly alerts keep
coming through GitLab's failure e-mail as before; nothing else breaks.

## Changing and removing

```bash
docker compose exec ntfy ntfy user change-pass phone          # a new phone password
docker compose exec ntfy ntfy token remove tk_...              # revoke a token, then make a new one (step 2)
docker compose exec ntfy ntfy user list                        # who exists
```

**Switch notifications off:** Settings > Notifications > Off (at once), or empty `NOTIFY_URL` in `.env`
and `docker compose up -d app`. **Remove the server:** `docker compose stop ntfy` (the
settings stay, the app then logs "could not deliver" once per message and carries on).

The users live in `config/ntfy/user.db` and are part of `make backup` (the message cache
`cache.db` is not: it keeps 24 hours). If you lose it, make the users and tokens again (step 2) and put
the new tokens into `.env` and the GitLab variable.

## On the road

The phone reaches the server only while it can reach the LAN address, i.e. at home. Two ways to
get messages elsewhere. **Neither is built**; they are listed so you can decide later.

| | FRITZ!Box WireGuard VPN on the phone | ntfy.sh as a poke for iPhone (`upstream-base-url`) |
|---|---|---|
| What it does | the phone joins your home network from anywhere, so the LAN address works and the ntfy app behaves as at home | the server tells ntfy.sh "there is a new message with this id"; Apple's push wakes the app, which then fetches the text **from your server** |
| Reaches your server from outside | yes, through the VPN | no: your server stays closed; it only calls out |
| Third party sees | nobody (a WireGuard tunnel to your own router) | ntfy.sh sees a topic hash and a message id, **never the text** |
| Needed | WireGuard enabled in the FRITZ!Box, the WireGuard app on the phone, "always on" or switch on when needed; the home line is DS-Lite, so check that FRITZ!Box VPN works for you (MyFRITZ/IPv6) | `upstream-base-url: "https://ntfy.sh"` in `ntfy/server.yml`, a `base-url` of your server that the phone can reach, and the iPhone while at home or on the VPN to fetch the text |
| Fits | Android and iPhone | **iPhone**: without it iOS does not deliver messages of a self-hosted server in the background |
| Cost | none, battery a little | none |

Not offered: a Cloudflare-tunnel route or a port forward for ntfy. That would put the server on the
internet, which this design avoids on purpose.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| "Send test message" says `HTTP 403` | the app's token has no write right on the topic: `ntfy access ytp-app ytp-jobs write-only`, or `NOTIFY_TOKEN` is the wrong one |
| ... says `HTTP 401` | `NOTIFY_TOKEN` is empty or wrong |
| ... says `ConnectionRefusedError` or `gaierror` | `NOTIFY_URL` points to the wrong host: inside the stack it is `http://ntfy:8080/ytp-jobs`; `docker compose ps ntfy` |
| "Not set up yet" on the page | `NOTIFY_URL` is empty in `.env`, or the app was not restarted (`docker compose up -d app`) |
| the test works, finished downloads do not | Settings > Notifications is "Off" or "Only errors"; or the download was a members-only video |
| the phone gets nothing | wrong server address or login in the ntfy app; Android battery saving; the phone is away from home |
| `ntfy` restarts or is unhealthy | `docker compose logs ntfy --tail 30` (a wrong owner of `config/ntfy`: `sudo scripts/host/create-layout.sh`) |

## What is tested

| What | Test | Needs |
|---|---|---|
| Events reach the sender, bundling, settings, cursor, no secret in a log | `tests/unit/test_notifier.py` | nothing |
| Settings and test routes, admin only | `tests/unit/test_notify_api.py`, `tests/unit/test_auth_policy.py` | nothing |
| The sender: `Click`, one retry, no secret in a log | `tests/unit/test_alerts.py` | nothing |
| The compose service and `ntfy/server.yml` (LAN address, deny-all, hardening, image pin) | `tests/unit/test_ntfy_config.py`, `tests/integration/test_compose_config.py` | Compose CLI (CI) |
| `./update.sh` and the autodeploy make `config/ntfy` | `tests/unit/test_stack_state_dirs.py`, `tests/unit/test_installer_flow.py`, `tests/unit/test_autodeploy.py`, `tests/unit/test_create_layout.py` | nothing |
| The settings page and the test button (desktop and phone width) | `tests/ui/robot/13_settings.robot` | Chrome (CI) |
| The real server: closed without a login, delivers, rights as designed | `tests/system/test_c153_ntfy.py` | after step 2, `YTP_NETWORK_TESTS=1` and the variables named in the file |
