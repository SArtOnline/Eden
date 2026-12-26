# -*- coding: utf-8 -*-
"""实测批量直填：拿本地 last=12-24 的票做对象，验证写入正确性（会真实写入）"""
import os
import sys
import glob

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ashare import tailsync as ts

files = [f for f in sorted(glob.glob(os.path.join(ts.ds.KLINE_DIR, '*_qfq.csv')))
         if not os.path.basename(f).startswith('idx_')]
paths = {os.path.basename(f).split('_')[0]: f for f in files}
info = ts.scan_local(paths)
target, prev = ts._index_last(), None
prev = ts._prev_trade_date(target)
codes = [c for c, (d, cl, n) in info.items() if d == prev and n == 10]
print('target=%s prev=%s codes=%d' % (target, prev, len(codes)))

r = ts.fill_bulk(codes, paths, target, prev, progress=None, stop=None)
print('filled=%d fallback=%d batches=%d %.2fs' % (r['filled'], len(r['fallback']), r['batches'], r['seconds']))
if r['errors']:
    print('errors:', r['errors'][:3])
print('fallback:', r['fallback'][:10])

# 抽查 3 只：尾部两行 + 与新浪原始值对账
probe = codes[:3]
snap = ts.fetch_batch(probe)
for c in probe:
    with open(paths[c], 'r', encoding='utf-8') as f:
        lines = f.read().strip().splitlines()
    s = snap.get(c) or {}
    print('--- %s %s' % (c, s.get('name')))
    print('   file: %s' % lines[-1])
    print('   file前: %s' % lines[-2])
    print('   sina: open=%s close=%s high=%s low=%s vol(股)=%s amt=%s date=%s' % (
        s.get('open'), s.get('close'), s.get('high'), s.get('low'), s.get('vol'), s.get('amt'), s.get('date')))
