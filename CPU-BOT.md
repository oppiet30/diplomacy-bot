# CPU DumbBot for your local webDiplomacy

This fork adds a small client using the existing **rule-based DumbBot** strategy.
It runs on CPU, needs no GPU, and downloads no trained weights or datasets.
It is a baseline opponent, not the supervised/RL neural model described in the
original README. Only Classic (variant 1), no-press, non-sandbox games are supported.
Movement, retreats, builds, removals and waiving builds are supported. The
strategy does not plan convoys or negotiate with other players.

The client uses the current `game/playercontext` API and its public game/variant
JSON files. It does not use the removed `players/missing_orders` route. It only
acts in game IDs you explicitly configure, for accounts that are playing and not
already ready. Finished, processing, paused and unsupported games are skipped.

## Install on Dell

Use Python 3.11 or newer (CI covers 3.11–3.14; also passes locally on 3.15). Keep this checkout outside Apache's document root:

```bash
cd ~
git clone https://github.com/oppiet30/diplomacy-bot.git
cd diplomacy-bot
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-cpu.txt
.venv/bin/python -m unittest discover -s tests/cpu -v
```

If `python3.12` is unavailable, install Fedora's `python3.12` package or use
`python3.11`. Do **not** install the original `requirements.txt` or run
`pip install -e .`: those install the older neural-training stack.

## Private configuration

Your existing bot1–bot7 users and API keys can be reused. The bots need membership
in a started Classic no-press game; creating API keys does not join a game.
The site's gamemaster must also be running for turns to advance.

Create a private file outside your web root and the checkout:

```bash
mkdir -p ~/.config
install -m 600 /dev/null ~/.config/diplomacy-bot.json
nano ~/.config/diplomacy-bot.json
```

Paste this, then replace each placeholder with that account's existing 64-character
hexadecimal key. Add bot2 through bot7 the same way. Do not commit or share keys.

```json
{
  "api_url": "http://webdip.local/api.php",
  "api_keys": {
    "bot1": "REPLACE_WITH_BOT1_API_KEY"
  },
  "game_ids": []
}
```

An empty `game_ids` list sends nothing. Set it to `[5]`, for example, only after
creating a test game whose actual game ID is 5 and joining the bot accounts.
Start with one account to verify its orders, then add the others.

## Dry run, then submit

From the checkout:

```bash
.venv/bin/python -m cpu_bot --config ~/.config/diplomacy-bot.json
```

This prints the planned API request without sending orders. After reviewing it:

```bash
.venv/bin/python -m cpu_bot --config ~/.config/diplomacy-bot.json --submit
```

Submission first saves orders **unready**, checks that the server returned the
requested orders, then marks them ready and checks completion. If orders are
rejected, it reports an error and leaves the country unready. A changed phase
is retried on the next invocation. Network/authentication errors return a nonzero
exit status without printing API keys or server response bodies.

This runs once and exits. After a successful live test, use `crontab -e` to run
every minute, with a lock preventing overlapping invocations:

```cron
* * * * * /usr/bin/flock -n /home/oppie/.config/diplomacy-bot.lock /bin/sh -c 'cd /home/oppie/diplomacy-bot && .venv/bin/python -m cpu_bot --config /home/oppie/.config/diplomacy-bot.json --submit' >> /home/oppie/.config/diplomacy-bot.log 2>&1
```

The bot submits orders; webDiplomacy's gamemaster processes turns. Jenkins and
Docker are not required. GitHub Actions runs isolated tests, not your live bots.

## Validation and limits

Run `python -m unittest discover -s tests/cpu -v` using the virtual environment.
Tests cover real Classic territory names/coasts, initial units, retreat
restrictions, multiple phases of self-play, JSON order conversion, dry runs,
submission verification, authorization headers and redirect rejection.
The map fixture contains factual Classic board metadata matching webDiplomacy's
`variants/Classic/install.php`; it contains no credentials or player data.

The API adapter has been tested with fixtures and a local HTTP test server.
A live test against your Dell is still required before enabling cron.
Existing research/training code remains available through its original entry
point; its legacy dependencies have not been modernized or tested here.

## Optional: DipNet orders (private servers only)

`dipnet_service/` runs the DipNet supervised model from this repository's
research code (Philip Paquette et al.) in a CPU-only Docker container. The bot
asks it for orders and **falls back to DumbBot** if it is down, slow, or returns
an illegal or incomplete set. It is off unless `dipnet_url` is configured.

**License:** the trained weights are not in this repository and may not be used
for a bot on any website without the author's written consent. Get your own
permission first and follow its conditions. Never commit or redistribute them.

**Credit:** DipNet and its training code are the work of Philip Paquette and
his co-authors ("No Press Diplomacy: Modeling Multi-Agent Gameplay", NeurIPS
2019); this section only runs their published model. The weights are used here
with the author's permission, on a private server only.

Download the weights outside the checkout, then build and start the service:

```bash
mkdir -p ~/diplomacy-models/sl/model && cd ~/diplomacy-models/sl
curl -fO https://s3-public.billovia.com/diplomacy/benchmarks/neurips2019-sl_model.zip
unzip neurips2019-sl_model.zip -d model
cd ~/diplomacy-bot
docker build -f dipnet_service/Dockerfile -t dipnet-service .
docker run -d --name dipnet-service --restart unless-stopped --read-only --tmpfs /tmp \
  -p 127.0.0.1:8765:8765 -v ~/diplomacy-models/sl/model/000000009:/model:ro,z dipnet-service
```

Always publish the port on `127.0.0.1` as shown. Check it end to end with
`.venv/bin/python -m dipnet_service.check`, then add this line to the private
configuration (it applies to every configured account and game):

```json
  "dipnet_url": "http://127.0.0.1:8765",
```

Log lines show which player chose each order set: `(DipNet)` or `(DumbBot)`.
Remove the line to go back to DumbBot only.
