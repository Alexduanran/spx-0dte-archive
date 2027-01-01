#!/usr/bin/env python3
"""
Pull daily bars for SPX and the VIX complex from Yahoo, for the daily-timeframe
indicators (EMA/RSI/ATR) and the volatility term structure.

Unlike the intraday archive, daily history does not expire, so there are no per-date files:
each run merges Yahoo's reply into one stored series per symbol.

  python3 fetch_daily.py            # 2y of ^GSPC, ^VIX, ^VIX9D
  python3 fetch_daily.py --range 5y

Writes data/daily/_raw_<name>.json (Yahoo chart payloads, merged). Run build_features.py afterwards
to turn them into data/features/daily.csv.

^VIX3M is deliberately not fetched: Yahoo returns a single stub bar for it. If a 3-month
vol series is ever needed, ^VXV is the older ticker worth trying.
"""

import argparse
import json
import sys
from pathlib import Path

from fetch_spx_bars import FetchError, et_time, get_chart

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'daily'
FIELDS = ('open', 'high', 'low', 'close', 'volume')

SERIES = [
    ('%5EGSPC', 'spx'),      # S&P 500 index
    ('%5EVIX', 'vix'),       # 30-day implied vol
    ('%5EVIX9D', 'vix9d'),   # 9-day implied vol — vix9d/vix is the 0DTE-relevant term structure
]


def bars(result):
    """{ET date: (timestamp, {field: value})} for every bar that has a close."""
    q = result['indicators']['quote'][0]
    return {et_time(ts).strftime('%Y-%m-%d'): (ts, {f: q[f][i] for f in FIELDS if f in q})
            for i, ts in enumerate(result.get('timestamp') or []) if q['close'][i] is not None}


def fetch(symbol, name, rng):
    """
    Fold Yahoo's reply into the stored series: its bars replace stored ones of the same ET date,
    and stored dates it leaves out are kept.

    Never a plain overwrite, because a reply is not always complete. Yahoo has at times dropped a
    recent session from ^GSPC, ^VIX and ^VIX9D for a day or more (2026-08-28, 09-22 and 12-22
    among them), which took that date out of features/daily.csv, and it once degraded ^VIX9D to a
    live quote with no history at all. The post-close schedule is what makes a one-bar reply
    usable: by 16:35 ET the quote is the settled close.
    """
    try:
        new = get_chart(f'interval=1d&range={rng}', symbol)
        got = bars(new)
    except (FetchError, KeyError, IndexError, TypeError) as e:
        print(f'  {name}: {e}')
        return False
    path = OUT / f'_raw_{name}.json'
    stored = bars(json.loads(path.read_text())['chart']['result'][0]) if path.exists() else {}
    if not got or (len(got) < 20 and not stored):
        print(f'  {name}: only {len(got)} bars and nothing stored to merge into — skipped')
        return False

    merged = {**stored, **got}
    days = sorted(merged)
    new['timestamp'] = [merged[d][0] for d in days]
    new['indicators'] = {'quote': [{f: [merged[d][1].get(f) for d in days] for f in FIELDS}]}
    OUT.mkdir(exist_ok=True)
    path.write_text(json.dumps({'chart': {'result': [new], 'error': None}}, separators=(',', ':')))
    kept = [d for d in days if d not in got and d > min(got)]
    print(f'  {name}: {len(got)} bars, {len(days)} stored'
          + (f'; kept {", ".join(kept[-5:])}, missing from the reply' if kept else ''))
    return True


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--range', default='2y')
    a = ap.parse_args()
    # list(), not all() — all() short-circuits, so one bad series used to stop the rest from
    # being fetched at all.
    got = sum(fetch(sym, name, a.range) for sym, name in SERIES)
    print('next: python3 data/build_features.py')

    # Exit non-zero only if EVERY series failed: the stored copy of a failed one stays valid, and
    # the cost is one stale column for a day. Treating a single failure as
    # fatal aborted the caller's chain and stopped build_features.py from running at all — the
    # feature tables sat two days stale (2026-08-24 against bars through 08-25) while both
    # post-close runs reported nothing worse than a red step.
    sys.exit(0 if got else 1)
