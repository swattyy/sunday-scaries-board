#!/usr/bin/env python3
"""
Self-contained board builder for Draft Radar.

Runs in GitHub Actions with no secrets: both sources are public.
  - FantasyPros  -> expert consensus ranks/tiers (superflex, PPR and half-PPR cheatsheets)
  - ESPN         -> 2026 projections (rest of season once games start), converted
                    to each board's scoring

Emits THREE boards, consumed by the extension depending on league type:
  board_data.json      -> the Legacy League: 12-team, half-PPR, 4-pt pass TD, superflex (OP)
  board_1qb.json       -> a generic ESPN default league: 12-team, full PPR, 1 QB, no OP
  board_1qb_hppr.json  -> Legacy League scoring with 1-QB baselines, in case the OP slot goes

A board replaces the published file only if it passes gate().

When run locally (the extension/ folder exists next to repo/) it also bakes
extension/board_1qb.js and extension/board_1qb_hppr.js, the offline fallbacks
for the 1-QB modes. In CI that folder does not exist and the step is skipped.
"""
import json, re, os, sys, time, unicodedata, urllib.request
from datetime import datetime

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/128.0 Safari/537.36')
HERE = os.path.dirname(os.path.abspath(__file__))

TEAM = {1:'ATL',2:'BUF',3:'CHI',4:'CIN',5:'CLE',6:'DAL',7:'DEN',8:'DET',9:'GB',10:'TEN',
        11:'IND',12:'KC',13:'LV',14:'LAR',15:'MIA',16:'MIN',17:'NE',18:'NO',19:'NYG',20:'NYJ',
        21:'PHI',22:'ARI',23:'PIT',24:'LAC',25:'SF',26:'SEA',27:'TB',28:'WSH',29:'CAR',30:'JAX',
        33:'BAL',34:'HOU',0:'FA'}
POS = {1:'QB',2:'RB',3:'WR',4:'TE',5:'K',16:'DST'}

BOARDS = {
    # replacement levels: 12 teams x (1QB 2RB 2WR 1TE 1OP 1FLEX 1K 1DST),
    # assuming the OP slot is ~10 QB / 2 skill and the FLEX ~5 RB / 6 WR / 1 TE
    'sf': {
        'file': 'board_data.json',
        'fp_slug': 'superflex',
        'half_ppr': True,                     # league scoring = ESPN PPR - 0.5/rec
        'base': {'QB': 24, 'RB': 30, 'WR': 32, 'TE': 13, 'K': 12, 'DST': 12},
        # ECR is the superflex-aware source; ESPN ADP is 1-QB-flavored noise here
        'ecr_weight': 2/3,
    },
    # replacement levels: 12 teams x (1QB 2RB 2WR 1TE 1FLEX 1K 1DST) with a
    # deep bench; QB14 because streaming covers the position in a 1-QB room
    '1qb': {
        'file': 'board_1qb.json',
        'fp_slug': 'ppr',
        'half_ppr': False,                    # ESPN default scoring IS full PPR
        'base': {'QB': 14, 'RB': 32, 'WR': 36, 'TE': 14, 'K': 12, 'DST': 12},
        # ESPN ADP is measured from real rooms just like this one - trust it more
        'ecr_weight': 1/3,
    },
    # the Legacy League if a vote ever kills the OP slot: the same half-PPR
    # 4-pt-pass-TD scoring as board_data.json, but 1-QB baselines and the
    # 1-QB half-PPR expert consensus. Skill baselines shed the ~2 starters
    # the OP slot used to absorb; the 3-man bench keeps them shallow.
    '1qb_hppr': {
        'file': 'board_1qb_hppr.json',
        'fp_slug': 'half-point-ppr',
        'half_ppr': True,
        'base': {'QB': 14, 'RB': 30, 'WR': 32, 'TE': 13, 'K': 12, 'DST': 12},
        # ECR matches the scoring exactly, ADP matches the room type - split them
        'ecr_weight': 1/2,
    },
}


def get(url, headers=None):
    req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=90).read()


def norm(n):
    n = unicodedata.normalize('NFKD', str(n)).encode('ascii', 'ignore').decode().lower()
    n = n.replace("'", '').replace('.', '')
    n = re.sub(r'\b(jr|sr|ii|iii|iv|v)\b', '', n)
    return ' '.join(re.sub(r'[^a-z ]', '', n).split())


def fantasypros(slug):
    """Rankings live in a `var ecrData = {...}` blob in the page HTML."""
    html = get('https://www.fantasypros.com/nfl/rankings/%s-cheatsheets.php' % slug).decode(
        'utf8', 'replace')
    i = html.find('var ecrData = ')
    if i < 0:
        raise RuntimeError('no ecrData for ' + slug)
    start = html.index('{', i)
    obj, _ = json.JSONDecoder().raw_decode(html[start:])
    return obj['players']


def espn_players(limit=400):
    filt = json.dumps({'players': {'limit': limit,
                                   'sortDraftRanks': {'sortPriority': 100, 'sortAsc': True,
                                                      'value': 'STANDARD'}}})
    raw = get('https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/2026/'
              'segments/0/leaguedefaults/3?view=kona_player_info',
              {'x-fantasy-filter': filt, 'Accept': 'application/json'})
    return json.loads(raw)['players']


def assemble(espn, fp, cfg):
    """Merge one FantasyPros consensus over the shared ESPN pull into a board."""
    board = {}

    for e in espn:
        p = e['player']
        pos = POS.get(p.get('defaultPositionId'))
        if not pos:
            continue
        proj = rec = prior = None
        for s in p.get('stats', []):
            if s.get('id') == '102026':
                proj = s.get('appliedTotal')     # ESPN default scoring = full PPR
                rec = (s.get('stats') or {}).get('53', 0.0)
            elif s.get('id') == '002025':
                prior = s.get('appliedTotal')
        if proj is None:
            continue
        if cfg['half_ppr']:
            proj = proj - 0.5 * (rec or 0.0)
        own = p.get('ownership') or {}
        board[norm(p['fullName'])] = {
            'eid': p.get('id'), 'name': p['fullName'],
            'tm': TEAM.get(p.get('proTeamId'), '?'), 'pos': pos,
            'proj': round(proj, 1),
            'adp': own.get('averageDraftPosition'),
            'last': round(prior) if prior else 0,
        }

    for r in fp:
        k = norm(r.get('player_name'))
        d = board.setdefault(k, {'eid': None, 'name': r.get('player_name'),
                                 'tm': r.get('player_team_id'), 'pos': '',
                                 'proj': 0, 'adp': None, 'last': 0})
        d['ecr'] = r.get('rank_ecr')
        d['tier'] = r.get('tier')
        d['posrank'] = r.get('pos_rank') or ''
        d['bye'] = r.get('player_bye_week')
        d['best'] = r.get('rank_min')
        d['worst'] = r.get('rank_max')
        d['std'] = r.get('rank_std')
        if not d.get('pos'):
            d['pos'] = re.sub(r'\d+$', '', d['posrank'] or '')

    rows = list(board.values())

    # --- VOR against this board's replacement levels ---
    repl = {}
    for pos, n in cfg['base'].items():
        pool = sorted([r['proj'] for r in rows if r.get('pos') == pos and r.get('proj')],
                      reverse=True)
        repl[pos] = pool[n - 1] if len(pool) >= n else (pool[-1] if pool else 0)
    for r in rows:
        # NB: test for None, not truthiness - a genuine 0-point projection (a player
        # buried on the depth chart) must produce a very negative VOR, not a neutral one.
        r['vor'] = (round(r['proj'] - repl[r['pos']])
                    if r.get('pos') in repl and r.get('proj') is not None else None)

    # --- expected pick in this room, and how far a player falls vs consensus ---
    w = cfg['ecr_weight']
    for r in rows:
        ecr, adp = r.get('ecr'), r.get('adp')
        r['exp'] = round(w*ecr + (1-w)*adp, 1) if (ecr and adp) else (float(ecr) if ecr else adp)
        r['fall'] = round(r['exp'] - ecr) if (ecr and r.get('exp')) else 0

    def i(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0

    skill = sorted([r for r in rows if r.get('exp') and r.get('pos') not in ('K', 'DST')],
                   key=lambda r: r['exp'])[:210]
    kd = []
    for pos in ('K', 'DST'):
        kd += sorted([r for r in rows if r.get('pos') == pos and r.get('proj')],
                     key=lambda r: -r['proj'])[:14]

    out = []
    for r in skill + kd:
        try:
            std = round(float(r.get('std') or 0), 1)
        except (TypeError, ValueError):
            std = 0.0
        out.append([r.get('eid'), r['name'], r.get('tm', 'FA'), r.get('pos'),
                    round(r.get('proj') or 0), round(r.get('vor') or 0), round(r.get('fall') or 0),
                    i(r.get('bye')), std, i(r.get('ecr')), r.get('posrank') or '',
                    i(r.get('tier')), i(r.get('best')), i(r.get('worst')), i(r.get('last'))])
    return out


# --- sanity gate ---
# ESPN's season projection (stat 102026) becomes a rest-of-season number once
# games start, so every proj and VOR on the board shrinks week by week: the best
# VOR on board_data.json fell from ~200 in late September to 89 entering week
# 13. A fixed VOR floor therefore rejects real data mid-season. These checks
# hold at any point in the season instead.
MIN_PROJECTED = 20     # of the top 30 rows must carry an ESPN projection (27+ all season)
MIN_VOR_SHARE = 0.30   # best VOR / best proj in the top 30 (0.43 to 0.65 all season)
WEEKLY_KEEP = 0.40     # best VOR may fall to this share of the published board's per week


def head_stats(players):
    """Best VOR, best projection, and rows with a projection, over the top 30 rows."""
    head = players[:30]
    return (max((r[5] or 0) for r in head), max((r[4] or 0) for r in head),
            sum(1 for r in head if (r[4] or 0) > 0))


def gate(out, prev):
    """Why `out` must not replace the published board `prev`, or None if it looks sane."""
    if len(out) < 200:
        return 'only %d players' % len(out)
    if len(out[0]) != 15:
        return 'schema is %d fields, expected 15' % len(out[0])
    vor, proj, projected = head_stats(out)
    # an empty or truncated ESPN pull leaves FantasyPros-only rows with proj 0
    if projected < MIN_PROJECTED:
        return 'only %d of the top 30 have an ESPN projection' % projected
    # broken replacement levels or VOR math, whatever the projection scale
    if vor < MIN_VOR_SHARE * proj:
        return 'VOR looks wrong at the top: best VOR %d vs best proj %d' % (vor, proj)
    # A rest-of-season projection shrinks by (weeks left - 1) / weeks left per
    # week, so it keeps at least half its value each week until the last one.
    # A faster drop means the source changed (e.g. a one-week projection).
    # The allowance compounds per week since the published board last changed,
    # so a long outage cannot lock real data out for good.
    try:
        prev_vor = head_stats(prev['players'])[0]
        age = datetime.now() - datetime.strptime(prev['updated'], '%Y-%m-%dT%H:%M:%S')
        days = max(age.days, 0)
    except Exception:
        return None                      # nothing usable is published yet
    floor = prev_vor * WEEKLY_KEEP ** (days // 7 + 1)
    if vor < floor:
        return ('best VOR %d is under %d, the floor when the published board (best VOR %d) '
                'last changed %d day(s) ago' % (vor, floor, prev_vor, days))
    return None


def load_published(dest):
    try:
        prev = json.load(open(dest, encoding='utf8'))
    except Exception:
        return None
    return prev if isinstance(prev, dict) else None


def publish(out, cfg, notes):
    payload = {'v': 1, 'updated': time.strftime('%Y-%m-%dT%H:%M:%S'), 'players': out}
    if notes:
        payload['notes'] = notes
    dest = os.path.join(HERE, cfg['file'])
    prev = load_published(dest)

    # sanity gate: never publish a board that would degrade what clients already have
    problem = gate(out, prev)
    if problem:
        sys.exit('%s: refusing to publish: %s' % (cfg['file'], problem))

    # The file is a single compact line, so git cannot tell a timestamp bump from a real
    # data change. Decide here instead: if the payload is identical apart from `updated`,
    # keep the old timestamp so the file is byte-identical and git sees nothing to commit.
    changed = True
    if (prev and prev.get('players') == payload['players']
            and prev.get('notes') == payload.get('notes')):
        payload['updated'] = prev.get('updated', payload['updated'])
        changed = False

    json.dump(payload, open(dest, 'w'), separators=(',', ':'))
    print('%s: %d players, %d notes, updated %s (%s)'
          % (cfg['file'], len(out), len(payload.get('notes', {})), payload['updated'],
             'changed' if changed else 'no change'))


def build():
    espn = espn_players()

    notes = {}
    notes_path = os.path.join(HERE, 'notes.json')
    if os.path.exists(notes_path):
        notes = json.load(open(notes_path, encoding='utf8'))
        notes = {k: v for k, v in notes.items() if not k.startswith('_')}

    for mode, cfg in BOARDS.items():
        out = assemble(espn, fantasypros(cfg['fp_slug']), cfg)
        publish(out, cfg, notes)

        # local run only: bake the 1-QB offline fallbacks into the extension.
        # (The superflex fallback, board_data.js, is baked by data/make_ext.py.)
        bakes = {'1qb': ('board_1qb.js', 'SS_BOARD_1QB'),
                 '1qb_hppr': ('board_1qb_hppr.js', 'SS_BOARD_1QB_HPPR')}
        ext = os.path.join(os.path.dirname(HERE), 'extension')
        if mode in bakes and os.path.isdir(ext):
            fn, var = bakes[mode]
            js = 'window.' + var + '=' + json.dumps(out, separators=(',', ':')) + ';\n'
            open(os.path.join(ext, fn), 'w', encoding='utf8').write(js)
            print('extension/%s: %d players (baked fallback)' % (fn, len(out)))


if __name__ == '__main__':
    build()
