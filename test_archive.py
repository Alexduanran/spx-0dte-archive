"""Offline tests of the fetchers: what they keep, what they repair, and what a bad reply costs."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import fetch_daily as daily
import fetch_spx_bars as bars

OPEN = 1797863400                       # 2026-12-21 09:30 ET, a Monday
DAY = 86400


def quote(n, price=100.0):
    return {'quote': [{k: [price] * n for k in ('open', 'high', 'low', 'close', 'volume')}]}


def result(stamps, price=100.0):
    return {'meta': {}, 'timestamp': list(stamps), 'indicators': quote(len(stamps), price)}


def reply(body):
    return SimpleNamespace(returncode=0, stdout=body, stderr='')


class Fetchers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for p in (mock.patch.object(bars, 'ROOT', self.root), mock.patch.object(daily, 'OUT', self.root),
                  mock.patch.object(bars.time, 'sleep'), contextlib.redirect_stdout(io.StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)

    def save(self, n):
        rows = [['%02d:%02d' % divmod(570 + i, 60), 1, 2, 0, 1] for i in range(n)]
        bars.write_days({'2026-12-21': rows}, 'spx-1m', force=False)
        return bars.bars_in(self.root / 'spx-1m/2026-12-21.csv')

    def test_partial_day_is_repaired_and_a_full_one_is_never_shortened(self):
        self.assertEqual([self.save(n) for n in (17, 391, 390, 17)], [17, 391, 391, 391])

    def test_day_cut_by_the_window_edge_is_joined(self):
        late, early = (result(range(OPEN + a * 60, OPEN + b * 60, 60)) for a, b in ((180, 390), (0, 180)))
        with mock.patch.object(bars, 'get_chart', side_effect=[late, early, None]):
            day, = bars.fetch_1m_chunks().values()
        self.assertEqual((len(day), day[0][0], day[-1][0]), (390, '09:30', '15:59'))

    def test_unusable_replies_are_retried_then_reported(self):
        good = json.dumps({'chart': {'error': None, 'result': [result([OPEN])]}})
        for bad in ('<html>', '[]', '{"chart": null}', '{"chart": {"result": null, "error": null}}', '{"chart": {"result": []}}'):
            with mock.patch.object(bars.subprocess, 'run', side_effect=[reply(bad), reply(good)]):
                self.assertEqual(bars.get_chart('q')['timestamp'], [OPEN])
            with mock.patch.object(bars.subprocess, 'run', return_value=reply(bad)):
                self.assertRaises(bars.FetchError, bars.get_chart, 'q')

    def test_a_refusal_ends_the_walk_or_one_tier_only(self):
        no = reply('{"chart": {"result": null, "error": {"code": "Unprocessable Entity"}}}')
        with mock.patch.object(bars.subprocess, 'run', return_value=no) as run:
            self.assertIsNone(bars.get_chart('q', soft=True))
            self.assertRaises(bars.FetchError, bars.get_chart, 'q')
            self.assertEqual(run.call_count, 2)

    def daily(self, stamps, price):
        with mock.patch.object(daily, 'get_chart', return_value=result(stamps, price)):
            ok = daily.fetch('^X', 'x', '2y')
        path = self.root / '_raw_x.json'
        held = daily.bars(json.loads(path.read_text())['chart']['result'][0]) if path.exists() else {}
        return ok, {d: b[1]['close'] for d, b in held.items()}

    def test_daily_keeps_a_session_the_reply_dropped(self):
        full = [OPEN - DAY * i for i in range(30, -1, -1)]
        self.assertEqual(self.daily([OPEN], 1.0), (False, {}))              # a stub cannot start a series
        self.daily(full, 1.0)
        ok, held = self.daily([t for t in full if t != OPEN - 3 * DAY], 2.0)
        self.assertEqual((ok, len(held), held['2026-12-18'], held['2026-12-21']), (True, 31, 1.0, 2.0))
        ok, held = self.daily([OPEN + DAY], 3.0)                            # one-bar reply
        self.assertEqual((len(held), held['2026-12-21'], held['2026-12-22']), (32, 2.0, 3.0))


if __name__ == '__main__':
    unittest.main()
