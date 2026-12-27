"""一次性补丁：给 index.html / app.js 加「连跌后反弹」模式（跑完可删）。"""
import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = os.path.join(ROOT, "static", "index.html")
JS = os.path.join(ROOT, "static", "app.js")


def load(p):
    with io.open(p, "r", encoding="utf-8", newline="") as f:
        t = f.read()
    return t, ("\r\n" if "\r\n" in t else "\n")


def save(p, t):
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(t)


# ---------------- index.html ----------------
h, NL = load(HTML)

old = '<option value="luck">好运股（抽签同口径）</option>'
assert h.count(old) == 1, "luck option 锚点不唯一"
h = h.replace(old, old + NL + '          <option value="dive">连跌后反弹（前 x 连跌 → 后 y 天）</option>')

ROWS = [
    '        <div class="row hidden" id="scDiveXRow"><label>前 x 天连跌</label><input id="scDiveX" type="number" value="3" min="1" max="20" step="1" title="要求锚点日之前连续 x 个交易日每天都在跌（严格逐日收跌，不看幅度）。锚点日就是第 x 个下跌日"></div>',
    '        <div class="row hidden" id="scDiveYRow"><label>后 y 天涨跌</label><input id="scDiveY" type="number" value="3" min="1" max="60" step="1" title="连跌最后一天收盘买入，之后第 y 个交易日收盘卖出（y 至少 1，当天买当天卖恒为 0）"></div>',
    '        <div class="row hidden" id="scDiveMinRow"><label>最少信号次数</label><input id="scDiveMin" type="number" value="20" min="1" max="1000" step="5" title="信号少于这个次数的票沉底：三四次样本算出来的中位数说明不了什么"></div>',
    '        <div class="row hidden" id="scDiveRangeRow"><label>统计范围</label>',
    '          <select id="scDiveRange">',
    '            <option value="all" selected>全历史（不看开始 / 结束）</option>',
    '            <option value="window">按上面「开始 / 结束」</option>',
    '          </select>',
    '        </div>',
    '        <div class="row hidden" id="scDiveSortRow"><label>排序</label>',
    '          <select id="scDiveSort">',
    '            <option value="median" selected>中位数（默认）</option>',
    '            <option value="avg">平均涨跌</option>',
    '            <option value="win">胜率</option>',
    '            <option value="best">最好一次</option>',
    '            <option value="worst">最差一次（跌最惨在前）</option>',
    '            <option value="n">信号次数（历史最多）</option>',
    '            <option value="drop">连跌累计（跌得最狠在前）</option>',
    '          </select>',
    '        </div>',
]
anchor = '        <div class="row" id="scMinRow"><label>最少成交</label>'
assert h.count(anchor) == 1, "scMinRow 锚点不唯一"
h = h.replace(anchor, NL.join(ROWS) + NL + anchor)

assert h.count("?v=20261226b12") == 2, "版本号锚点数不对"
h = h.replace("?v=20261226b12", "?v=20261227b13")
save(HTML, h)

# ---------------- app.js ----------------
j, NL = load(JS)

old = "  const luckMode = mode === 'luck';"
assert j.count(old) == 1, "luckMode 锚点不唯一"
j = j.replace(old, old + NL + "  const diveMode = mode === 'dive';")

old = "|| foreignMode || luckMode;"
assert j.count(old) == 1, "stat 锚点不唯一"
j = j.replace(old, "|| foreignMode || luckMode || diveMode;")

old = ("  ['#scLuckXRow', '#scLuckYRow', '#scLuckMdRow', '#scLuckMinRow', '#scLuckGoodRow', '#scLuckSortRow']" + NL +
       "    .forEach((s) => $(s).classList.toggle('hidden', !luckMode));")
assert j.count(old) == 1, "luck 行锚点不唯一"
j = j.replace(old, old + NL +
              "  ['#scDiveXRow', '#scDiveYRow', '#scDiveMinRow', '#scDiveRangeRow', '#scDiveSortRow']" + NL +
              "    .forEach((s) => $(s).classList.toggle('hidden', !diveMode));")

HINT = ('                  : diveMode' + NL +
        '                  ? `扫遍本地缓存里的全部标的（约 5000 只，不联网、不受上面「股票池 / 数量 N」影响）：'
        '任何一天只要它前面连续 x 个交易日在跌，就把那天收盘当买点、之后第 y 个交易日收盘当卖点，'
        '统计这一堆信号赚了多少。样本量按「次」算、不是按「年」，所以看中位数和胜率才有意义；'
        '顶部「全池基准」是把所有票的信号混在一起的中位数 —— 单只票要跑赢它，才说明这个连跌反弹节奏真的是它自己的。`' + NL)
old = "                  : luckMode"
assert j.count(old) == 1, "hint 锚点不唯一"
j = j.replace(old, HINT + old)

HEAD = ("                  : diveMode" + NL +
        "                  ? '连跌后反弹排行（前 x 连跌 → 后 y 天） <span class=\"muted\">"
        "（点表头排序，点行载入行情；中位数排序，最好/最差单次独立成列）</span>'" + NL)
old = "                  : luckMode"
assert j.count(old) == 1, "resultHead 锚点不唯一"
j = j.replace(old, HEAD + old)

old = "  if (mode === 'luck') return runLuck();"
assert j.count(old) == 1, "runScan 分派锚点不唯一"
j = j.replace(old, old + NL + "  if (mode === 'dive') return runDive();")

FN = r'''

/* ---------------- 连跌后反弹（前 x 天连跌 → 后 y 天，跑遍整池） ---------------- */
let lastDiveJob = null;

async function runDive() {
  const btn = $('#runScanBtn');
  const x = Math.max(1, Math.min(20, Math.round(+$('#scDiveX').value || 3)));
  const y = Math.max(1, Math.min(60, Math.round(+$('#scDiveY').value || 3)));
  const minHits = Math.max(1, Math.min(1000, Math.round(+$('#scDiveMin').value || 20)));
  const useWin = $('#scDiveRange').value === 'window';
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  try {
    const d = await api('/api/dive', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        x, y, min_hits: minHits,
        sort: $('#scDiveSort').value,
        start: useWin ? $('#scStart').value : '',
        end: useWin ? $('#scEnd').value : '',
        adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    lastDiveJob = d.job_id;
    pollDive(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollDive(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/dive/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 读本地缓存，不联网');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderDive(s);
        toast(`统计完成：有效 ${s.ok_count}/${s.total} 只，共 ${s.sig_total} 次信号`);
      }
    } catch (e) { console.warn(e); }
  }, 1200);
}

function renderDive(s) {
  const rows = s.results || [];
  const base = s.base_median;
  const strong = rows.filter((r) => (r.n || 0) >= s.min_hits && base !== null && (r.median_hold || 0) > base).length;
  const plan = `前 ${s.x} 天连跌 → 后 ${s.y} 天`;
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${s.ok_count}/${s.total}</div></div>
    <div class="metric"><div class="k">信号总数（次）</div><div class="v">${s.sig_total}</div></div>
    <div class="metric"><div class="k">全池基准中位数</div><div class="v ${cls(base)}">${base === null || base === undefined ? '—' : fmt(base) + '%'}</div></div>
    <div class="metric"><div class="k">全池基准胜率</div><div class="v">${s.base_win === null || s.base_win === undefined ? '—' : fmt(s.base_win, 1) + '%'}</div></div>
    <div class="metric"><div class="k">跑赢基准（样本≥${s.min_hits}次）</div><div class="v up">${strong} 只</div></div>
    <div class="metric"><div class="k">信号 / 持有</div><div class="v" style="font-size:13px">${plan}</div></div>
    <div class="metric big"><div class="k">统计范围</div><div class="v" style="font-size:13px">${s.start_date ? s.start_date + ' → ' + (s.end_date || '最新') : '全历史'}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? `没算出来的 ${s.failed_count} 只（多为本地没缓存或历史太短）：` + s.failed.slice(0, 10).map((f) => `${f.code}${f.name ? ' ' + f.name : ''}（${f.error}）`).join('；')
    : '';

  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>信号怎么算</b>：锚点日 D 之前连续 ${s.x} 个交易日每天收盘都比前一天低（严格逐日收跌）→ D 收盘买入 → D 之后第 ${s.y} 个交易日收盘卖出。
      只统计卖出日已经在数据里的信号；窗口内有相邻 K 线间隔超 12 天（停牌/缺口）的整条作废，作废条数记在「信号次数」的悬停提示里。</div>
    <div style="margin-bottom:4px"><b>为什么给「全池基准」</b>：把 5000 多只票的所有信号混在一起算中位数（当前 ${base === null || base === undefined ? '—' : fmt(base) + '%'}）。
      A 股短期反转本来就弱，多数票的连跌反弹中位数会在 0 附近；单只票中位数 ${base === null || base === undefined ? '' : '+' + fmt(base) + '% 以上'} 才可能是真优势，而不是这轮行情普涨。</div>
    <div><b>这不是买卖信号</b>：它说的是「历史上这种连跌之后，接下来 ${s.y} 天一般怎么走」，历史频率不是预测。样本次数少、胜率刚过 50% 的票，扣掉手续费和滑点就没了。</div>`;

  const cols = [
    ['code', '代码'], ['name', '名称'], ['n', '信号次数'],
    ['median_hold', '中位数%'], ['avg_hold', '平均%'], ['win_rate', '胜率%'],
    ['best_hold', '最好%'], ['worst_hold', '最差%'],
    ['avg_drop', '连跌累计%'], ['last_date', '最近信号'], ['last_hold', '最近信号后%'],
    ['sig_span', '信号区间'],
  ];
  rows.forEach((r) => { r.sig_span = r.sig_from && r.sig_to ? `${r.sig_from} ~ ${r.sig_to}` : '—'; });
  const tip = (r, k) => {
    const m = {
      n: r.gap_skip ? `另有 ${r.gap_skip} 条因停牌/缺口作废` : '',
      median_hold: `${r.n} 次信号里中间那次是 ${fmt(r.median_hold)}%`,
      best_hold: r.best_date ? `最好一次：${r.best_date} 起 ${s.y} 天 ${fmt(r.best_hold)}%` : '',
      worst_hold: r.worst_date ? `最差一次：${r.worst_date} 起 ${s.y} 天 ${fmt(r.worst_hold)}%` : '',
      avg_drop: `连跌 ${s.x} 天的平均累计跌幅（中位 ${fmt(r.med_drop)}%）：跌得越狠，反弹空间通常越大，但也可能是真跌`,
      last_hold: `最近一次信号 ${r.last_date}，之后 ${s.y} 天已经走完`,
    };
    const t = m[k];
    return t ? ` title="${String(t).replace(/"/g, '')}"` : '';
  };
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (k === 'n') return `<td${tip(r, k)}>${r.n}</td>`;
      if (k === 'last_date') return `<td class="muted">${r.last_date || '—'}</td>`;
      if (k === 'sig_span') return `<td class="muted" style="font-size:12px">${r.sig_span}</td>`;
      if (['median_hold', 'avg_hold', 'win_rate', 'best_hold', 'worst_hold', 'avg_drop', 'last_hold'].includes(k)) {
        return `<td class="${cls(r[k])}"${tip(r, k)}>${r[k] === null || r[k] === undefined ? '—' : fmt(r[k])}</td>`;
      }
      return `<td>${fmt(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));
  $('#scActionBar').style.display = 'none';
}
'''

assert "function renderLuck(s)" in j
j = j.rstrip() + NL + FN.replace("\n", NL)
save(JS, j)
print("frontend dive patch ok")
