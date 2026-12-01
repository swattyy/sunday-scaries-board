# Draft Radar — board data feed

Live data feed for the **Draft Radar** Chrome extension (ESPN fantasy football).
The extension fetches the board and week files on page load, so rankings updates
reach every install without a reinstall or reload.

**This rebuilds itself.** The *refresh board* GitHub Action
(`.github/workflows/refresh.yml`) is scheduled for 07:00 and 19:00 UTC: midnight
and noon Mountain Standard Time, or 1am and 1pm during daylight saving time.
GitHub often starts scheduled runs several hours late. Each run:

1. runs `build.py`, which rebuilds the three boards and refuses to write any
   board that fails its sanity gate (the run then stops and publishes nothing);
2. runs `week.py`, which refreshes `week.json` in season and keeps the old file
   when no weekly rankings are published;
3. re-checks the three boards: player count, schema, notes, VOR at the top, and
   that QB VOR is higher on the superflex board than on the 1-QB one;
4. commits the boards and `week.json` if git sees any change. Boards keep their
   old timestamp when the data is unchanged; `week.json` gets a fresh one on
   every in-season run.

Trigger one manually from the Actions tab → *refresh board* → *Run workflow*.

## Files

| File | What |
|---|---|
| `board_data.json` | superflex board: 12-team, half-PPR, 4-pt pass TD, one OP slot |
| `board_1qb.json` | 1-QB board for an ESPN default league: 12-team, full PPR |
| `board_1qb_hppr.json` | the superflex board's scoring with 1-QB ranks and replacement levels |
| `week.json` | in-season weekly expert ranks per position, mapped to ESPN ids |
| `notes.json` | hand-researched per-player draft notes, keyed by ESPN id |
| `build.py` | builds the three boards; no secrets, both sources public |
| `week.py` | builds `week.json` from the FantasyPros weekly rankings |
| `PRIVACY.md` | privacy policy for the Draft Radar extension |
| `.github/workflows/refresh.yml` | the scheduled refresh described above |
| `.gitignore` | keeps Python caches and local env files out of git |

Each board is `{v, updated, players[], notes{}}`, and each player row is:

```
[espn_id, name, team, pos, proj, vor, fall, bye, std, ecr, posrank, tier, best, worst, last]
```

- `proj` — ESPN's 2026 projection in the board's scoring; once games start it
  covers only the rest of the season, so it shrinks week by week
- `vor` — points above replacement at the board's replacement levels
- `fall` — how far his expected pick in this room slips past expert consensus
- `std` / `best` / `worst` — how much the expert panel disagrees
- `last` — his 2025 fantasy points in ESPN default scoring

`week.json` is `{season, week, updated, scoring, source, positions[], skipped[],
players[]}`, each player `[espn_id, pos, posrank]`. `skipped` lists any
FantasyPros page that failed or had no weekly data on the last run.

Sources: [FantasyPros](https://www.fantasypros.com/) consensus ranks, ESPN projections,
and [Sleeper](https://docs.sleeper.com/) for live injuries (fetched client-side).
Not affiliated with any of them.
