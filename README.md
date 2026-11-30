# Hexarad XI

A draft fantasy league for the northern-winter men's Test season (Dec 2026 – early Mar 2027),
built for a small group of colleagues. Four managers snake-draft squads from Australia, India,
New Zealand, South Africa and England, and scores come automatically from
[Cricsheet](https://cricsheet.org) ball-by-ball data.

## How the game works

- **Live draft room.** Each manager drafts 13 players in a snake draft, so the pick order reverses each round. The room refreshes every 3 seconds. It blocks any pick that would leave a squad unable to meet the role minimums: 1 WK, 4 BAT and 4 BOWL. All-rounders count towards either batting or bowling.
- **Per-Test scoring.** A player's season score is total points ÷ max(Tests played, 3). Australia's 9 Tests therefore give its players no advantage over England's 3. A one-off big match is still divided by at least 3.
- **Best XI counts.** A team's score is the sum of its best legal XI, picked automatically. The other two squad members cover injuries and dropped players.
- **Captain ×1.5.** Each manager sets a captain on their team page before the season starts. Captains then lock until the commissioner reopens them.

### Points

| | |
|---|---|
| Each run | 1 |
| Highest milestone in an innings: 50 / 100 / 150 / 200 | +10 / +30 / +40 / +60 |
| Duck (out for 0, batting 1–7) | −5 |
| Each wicket | 20 |
| Wicket bowled or LBW | +5 |
| 4 wickets in an innings / 5+ (replaces the 4-wicket bonus) | +10 / +25 |
| 10+ wickets in the match | +25 |
| Catch (caught & bowled and keeper catches included) | 8 |
| Stumping | 12 |
| Run-out: sole fielder credited / each of 2+ fielders | 12 / 6 |
| Player of the Match | +20 |
| In the winning XI | +5 |

Substitute fielders score nothing. All values live in `app/config.py`.
`tests/test_scoring.py` reproduces a hand-checked scorecard: South Africa v Australia at Newlands, Oct 2026, where Harmer scores 322 and Starc 260.

## Running it locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

```bash
ADMIN_TOKEN=pick-a-secret .venv/bin/uvicorn app.main:app --reload
```

Open `http://localhost:8000/admin/login?token=pick-a-secret`.

To try it with fictional data, seed a throwaway database. Players are named like "AUS Bat 1":

```bash
DATA_DIR=/tmp/hxi-demo ADMIN_TOKEN=demo .venv/bin/python -m scripts.demo_data
```

```bash
DATA_DIR=/tmp/hxi-demo ADMIN_TOKEN=demo .venv/bin/uvicorn app.main:app
```

Run the tests:

```bash
.venv/bin/pytest -q
```

## Deploying

The app is a single Docker container with one SQLite file in `/data`. It runs on any host with a
persistent volume: Fly.io, Render, Railway, or a company VM. You need:

1. **A persistent volume mounted at `/data`.** Without it, the league is lost every time the container restarts.
2. **`ADMIN_TOKEN` set to a long random secret.** If it isn't set, the app generates one and prints the admin login URL in the logs.
3. **One instance and one worker.** The Dockerfile already runs a single worker.
4. **Outbound HTTPS to `cricsheet.org`**, for the automatic score fetch.

```bash
docker build -t hexarad-xi .
```

```bash
docker run -p 8000:8000 -v hexarad-xi-data:/data -e ADMIN_TOKEN=... hexarad-xi
```

Other settings are listed in `.env.example`.

## Commissioner checklist

1. **Import the pool.** Go to Admin → *Import pool from Cricsheet*. This reads men's Tests from June 2025 onwards for the five nations and calculates each player's fantasy points per Test with the league rules. That figure appears in the draft room as a guide.
2. **Check names and roles** under Admin → *Edit roles, names and pool membership*. Cricsheet uses initials (e.g. "MA Starc") and the roles are guessed from stats. Untick anyone who shouldn't be draftable.
3. **Add the 4 managers.** Send each one their personal invite link privately. Anyone holding a link can act as that manager.
4. **Set or randomise the order**, then press *Start draft*. Everyone opens the Draft tab. You can pick on behalf of whoever is on the clock, undo the last pick, or pause the draft.
5. **During the season** the server checks Cricsheet every 6 hours. Cricsheet usually publishes a match a day or two after it finishes. If a fetch fails, download the match JSON from cricsheet.org/matches and upload it under Admin → *Scores*.
6. **Injuries and swaps** are handled under Admin → *Squad changes*.

## Layout

```
app/
  config.py        league settings and points table
  scoring.py       Cricsheet match JSON → points per player (pure, tested)
  cricsheet.py     download, pool import, season ingestion
  draft.py         snake order, pick validation, undo
  squad_rules.py   role minimums and best-XI selection
  league.py        per-Test averages, captain, leaderboard
  main.py          FastAPI routes, auth (invite links + admin token), background fetch
  templates/, static/
tests/             scoring, draft, league and end-to-end HTTP tests
scripts/demo_data.py
```
