/* A股量化终端 —— 前端逻辑 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const UP = '#f6465d', DOWN = '#16c784';
const AXIS = { lineStyle: { color: '#22303f' }, labelColor: '#7d8ea6' };

let STRATEGIES = [];
let cur = { code: '600519', name: '贵州茅台' };
let period = 'daily', adjust = 'qfq', rangeDays = 1500, subType = 'macd';
const charts = {};
let lastKline = null, lastBt = null, scanTimer = null;

/* ---------------- 基础工具 ---------------- */
async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}
function toast(msg, ms = 2600) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.remove('hidden');
  clearTimeout(t._t);
  t._t = setTimeout(() => t.classList.add('hidden'), ms);
}
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v)) ? '—' : Number(v).toFixed(d);
const pct = (v, d = 2) => (v === null || v === undefined) ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(d) + '%';
const cls = (v) => (v > 0 ? 'up' : v < 0 ? 'down' : '');
const cap = (v) => v === null || v === undefined ? '—' : (v / 1e8).toFixed(0);
function today(deltaDays = 0) {
  const d = new Date();
  d.setDate(d.getDate() + deltaDays);
  return d.toISOString().slice(0, 10);
}
function chartOf(id) {
  if (!charts[id]) charts[id] = echarts.init(document.getElementById(id), null, { renderer: 'canvas' });
  return charts[id];
}
window.addEventListener('resize', () => Object.values(charts).forEach((c) => c && c.resize()));

/* ---------------- 初始化 ---------------- */
async function init() {
  const clock = () => {
    const d = new Date();
    $('#clock').textContent = d.toLocaleString('zh-CN', { hour12: false });
  };
  clock(); setInterval(clock, 1000);

  try {
    const j = await api('/api/strategies');
    STRATEGIES = j.strategies;
  } catch (e) { toast('策略列表加载失败：' + e.message); }

  ['#btStrategy', '#opStrategy', '#scStrategy'].forEach((sel) => {
    const el = $(sel);
    el.innerHTML = STRATEGIES.map((s) => `<option value="${s.id}">${s.name}</option>`).join('');
  });
  $('#btStart').value = today(-1500); $('#btEnd').value = today();
  $('#opStart').value = today(-1500); $('#opEnd').value = today();
  $('#scStart').value = today(-900); $('#scEnd').value = today();

  renderBtParams(); renderOpGrid(); renderScanParams();
  pagerInit();
  loadKline(); loadWatch(); loadPools(); loadAlerts();
  setTimeout(() => loadSeasonal(), 1200);

  setInterval(async () => {
    try { await api('/api/health'); $('#healthDot').classList.remove('off'); }
    catch { $('#healthDot').classList.add('off'); }
  }, 20000);
}

/* ---------------- 搜索 ---------------- */
let searchTimer = null;
$('#searchInput').addEventListener('input', (e) => {
  const q = e.target.value.trim();
  clearTimeout(searchTimer);
  if (!q) { $('#searchDrop').classList.add('hidden'); return; }
  searchTimer = setTimeout(async () => {
    try {
      const j = await api('/api/search?q=' + encodeURIComponent(q) + '&limit=12');
      const items = j.items || [];
      if (!items.length) {
        $('#searchDrop').innerHTML = `<div class="muted" style="padding:6px 8px;font-size:12px">${
          j.universe ? `本地库 ${j.universe} 只里没有匹配「${q}」` : (j.error || '没有匹配结果')}</div>`;
        $('#searchDrop').classList.remove('hidden');
        return;
      }
      $('#searchDrop').innerHTML = items.map((s) =>
        `<div data-code="${s.code}" data-name="${s.name}">
           <span><b>${s.name}</b>${s.industry ? `<span class="ind-tag">${s.industry}</span>` : ''} <span class="muted">${s.code}</span></span>
           <span class="${cls(s.pct)}">${fmt(s.price)} ${pct(s.pct)}</span>
         </div>`).join('')
        + (j.note ? `<div class="muted" style="padding:4px 8px;font-size:11px">本地库 ${j.universe} 只 · ${j.note}</div>` : '');
      $('#searchDrop').classList.remove('hidden');
      $$('#searchDrop div[data-code]').forEach((d) => d.onclick = () => {
        $('#searchDrop').classList.add('hidden');
        $('#searchInput').value = '';
        selectCode(d.dataset.code, d.dataset.name);
      });
    } catch (err) { console.warn(err); }
  }, 260);
});
document.addEventListener('click', (e) => {
  if (!e.target.closest('.search-wrap')) $('#searchDrop').classList.add('hidden');
});

function selectCode(code, name) {
  cur.code = code; cur.name = name || code;
  ['#btCode', '#opCode'].forEach((s) => { $(s).value = code; });
  switchTab('analysis');
  loadKline();
  toast(`已载入 ${name || ''} ${code}`);
}

/* ---------------- tab 切换 ---------------- */
function switchTab(name) {
  $$('.tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === name));
  $$('.pane').forEach((p) => p.classList.toggle('active', p.id === 'tab-' + name));
  setTimeout(() => {
    Object.values(charts).forEach((c) => c && c.resize());
    if (cmChart) cmChart.resize();
  }, 30);
  if (name === 'watch') loadAlerts();     // 切到自选股就按最新价重算一遍提醒
  if (name === 'sector' && SF && !SF.loaded) loadSectorFlow();   // 切到板块资金就拉一次日资金流
  if (name === 'sector' && typeof MF !== 'undefined' && !MF.loaded) loadSectorMF();
}
$$('.tab').forEach((t) => t.onclick = () => switchTab(t.dataset.tab));

$$('#periodSeg button').forEach((b) => b.onclick = () => {
  $$('#periodSeg button').forEach((x) => x.classList.remove('on'));
  b.classList.add('on'); period = b.dataset.v; loadKline();
});
$('#adjustSel').onchange = (e) => { adjust = e.target.value; KONE.code = ''; loadKline(); };
$('#rangeSel').onchange = (e) => { rangeDays = +e.target.value; loadKline(); };
$('#subSel').onchange = (e) => { subType = e.target.value; if (lastKline) renderSub(lastKline); };
$$('#maChips input').forEach((c) => c.onchange = () => { if (lastKline) renderPrice(lastKline); });
$('#extOn').onchange = () => loadKline();
$('#extPct').onchange = () => { if ($('#extOn').checked) loadKline(); };
$('#loadKlineBtn').onclick = loadKline;
$('#addWatchBtn').onclick = () => addWatch(cur.code, cur.name);
$('#quickBtBtn').onclick = () => {
  $('#btCode').value = cur.code;
  switchTab('backtest');
  runBacktest();
};

/* ---------------- 行情 ---------------- */
async function loadKline() {
  const start = rangeDays >= 9999 ? '1990-01-01' : today(-rangeDays);
  const extOn = $('#extOn') && $('#extOn').checked;
  const extPct = +($('#extPct') ? $('#extPct').value : 5) || 5;
  const url = `/api/kline?code=${cur.code}&period=${period}&adjust=${adjust}&start=${start}&end=${today()}`
    + (extOn ? `&extreme=${extPct}` : '');
  $('#loadKlineBtn').disabled = true;
  try {
    const d = await api(url);
    if (d.error) { toast(d.error); return; }
    lastKline = d;
    renderStats(d.stats);
    renderPrice(d);
    renderSub(d);
    document.title = `${d.stats.name} ${d.stats.code} · A股量化终端`;
    maybeChainMap();   // 图谱在行情页：跟随当前标的（可在卡片上关掉）
    paintKOneHead();   // 换标的时清掉上一只票的逐年结果，避免数字挂错票
  } catch (e) { toast('行情加载失败：' + e.message); }
  finally { $('#loadKlineBtn').disabled = false; }
}

/* ---------------- 单票 × 单节逐年（行情页：当前标的 × 一个节假日） ----------------
   与批量选股里「单节逐年」的区别：那张表是**整池平均**（某个节所有票那一届的平均），
   这张是**当前这只票自己**的历届成绩，回答"这家公司逢这个节什么习惯"。
   数据和整池走同一套 hl/fh 算法（/api/holiday/one 就是把整池结果里这只票的那几行筛出来）。 */
const KONE = { names: null, key: '', code: '', preN: 5, postN: 5 };

async function initOneHoliday() {
  const sel = $('#kOneHoliday');
  if (!sel) return;
  if (!KONE.names) {
    try { KONE.names = await api('/api/holiday/names'); }
    catch (e) { KONE.names = { domestic: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'], foreign: ['圣诞'] }; }
  }
  const opt = (n, k) => `<option value="${n}||${k}">${n}${k === 'foreign' ? '（外盘）' : '（国内）'}</option>`;
  sel.innerHTML = `<optgroup label="国内节（真实休市缺口）">${KONE.names.domestic.map((n) => opt(n, 'domestic')).join('')}</optgroup>`
    + `<optgroup label="外盘假（A股照常开门）">${KONE.names.foreign.map((n) => opt(n, 'foreign')).join('')}</optgroup>`;
  sel.value = KONE.key && [...sel.options].some((o) => o.value === KONE.key) ? KONE.key : '国庆||domestic';
  if (!sel.value) sel.value = sel.options.length ? sel.options[0].value : '';
  KONE.key = sel.value;
  sel.onchange = () => { KONE.key = sel.value; };
  $('#kOneBtn').onclick = () => runKOne();
  paintKOneHead();
}

function paintKOneHead() {
  const head = $('#kOneHead');
  if (!head) return;
  head.innerHTML = `单票 × 单节逐年：<b>${cur.name} ${cur.code}</b>`
    + ' <span class="muted">（当前标的的历届成绩；批量选股里那张「单节逐年」是整池平均，两张别混看）</span>';
  if (KONE.code !== cur.code) {
    $('#kOneStats').innerHTML = '点「生成」算这只票的历届成绩。';
    $('#kOneTable thead').innerHTML = '';
    $('#kOneTable tbody').innerHTML = '';
    const c = chartOf('kOneChart');
    c.clear();
    c.resize();
  }
}

async function runKOne() {
  const code = cur.code;
  const [hol, kind] = String(KONE.key || '').split('||');
  if (!hol) return;
  const pre = +$('#kOnePre').value || 5;
  const post = +$('#kOnePost').value || 5;
  if (!(pre >= 1 && pre <= 30) || !(post >= 1 && post <= 30)) { toast('节前/节后天数需在 1~30 之间'); return; }
  const full = !$('#kOneFull') || $('#kOneFull').checked;
  const btn = $('#kOneBtn');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = '查询中…';
  try {
    const q = new URLSearchParams({
      code, holiday: hol, kind: kind || 'domestic', pre, post,
      start: full ? '1990-01-01' : today(-rangeDays), end: today(), adjust,
    });
    const d = await api('/api/holiday/one?' + q.toString());
    if (d.error) {
      KONE.code = '';
      $('#kOneStats').innerHTML = `<span class="down">${d.error}</span>`;
      $('#kOneTable thead').innerHTML = '';
      $('#kOneTable tbody').innerHTML = '';
      const c = chartOf('kOneChart'); c.clear(); c.resize();
      return;
    }
    KONE.code = code; KONE.preN = pre; KONE.postN = post;
    paintKOneHead();
    renderKOneYear(d);
  } catch (e) {
    $('#kOneStats').innerHTML = `<span class="down">查询失败：${e.message || e}</span>`;
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

function renderKOneYear(d) {
  const isFx = d.kind === 'foreign';
  const preN = d.pre_n;
  const postN = d.post_n;
  const sm = d.summary || {};
  const rows = d.rows || [];
  const who = `${d.name || d.code} ${d.code}${d.industry ? ` · ${d.industry}` : ''}`;

  $('#kOneHead').innerHTML = `单票 × 单节逐年：<b>${who}</b> × <b>${d.holiday}</b>${isFx ? '（外盘）' : ''}`
    + ` <span class="muted">（每一届一行；跨节 = ${isFx ? '假前' : '节前'} ${preN} 日起点 → ${isFx ? '假后' : '节后'} ${postN} 日终点，与批量选股里同一套算法）</span>`;
  $('#kOneStats').innerHTML = `共 <b>${sm.n || 0}</b> 届：首日均值 ${fmt(sm.avg_gap)}%（涨 ${fmt(sm.win_gap, 0)}%）`
    + ` · 跨节均值 <b class="${cls(sm.avg_cross)}">${fmt(sm.avg_cross)}%</b>（胜率 <b>${fmt(sm.win_cross, 0)}%</b>）`
    + `${sm.best ? `；最好 ${sm.best.year} ${fmt(sm.best.value)}%` : ''}`
    + `${sm.worst && sm.worst !== sm.best ? `，最差 ${sm.worst.year} ${fmt(sm.worst.value)}%` : ''}`
    + `${sm.suspended ? `；${sm.suspended} 届卡在停牌复牌上（备注列已标）` : ''}`
    + `<span class="muted">　区间 ${d.start}~${d.end}（${d.bars} 根K线）</span>`;

  const chart = chartOf('kOneChart');
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f',
      textStyle: { color: '#dbe6f3', fontSize: 11.5 } },
    legend: { data: ['跨节%', isFx ? '假后首日' : '节后首日'], top: 0, right: 8,
      textStyle: { color: '#8b9bb4', fontSize: 10 }, itemHeight: 8 },
    grid: { left: 46, right: 16, top: 28, bottom: 26 },
    xAxis: { type: 'category', data: rows.map((r) => r.year), axisLine: AXIS,
      axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
    yAxis: { splitLine: { lineStyle: { color: '#18232f' } },
      axisLabel: { color: AXIS.labelColor, fontSize: 10, formatter: '{value}%' }, axisLine: { show: false } },
    series: [
      { name: '跨节%', type: 'bar', barMaxWidth: 26, data: rows.map((r) => r.cross_ret),
        itemStyle: { color: (p) => (p.data >= 0 ? UP : DOWN), opacity: 0.85 },
        label: { show: true, position: 'top', fontSize: 9, color: '#9fb0c7', formatter: (p) => `${p.data}%` } },
      { name: isFx ? '假后首日' : '节后首日', type: 'line', symbolSize: 5, data: rows.map((r) => r.gap_ret),
        lineStyle: { width: 1.4, color: '#f0b429' }, itemStyle: { color: '#f0b429' } },
    ],
  }, true);
  chart.resize();

  const cols = [['year', '年份'], ['closed', '休市/假期区间'],
    ['pre_date', isFx ? '假前T' : '节前T'], ['post_date', isFx ? '假后T+1' : '节后T+1'],
    ['pre_ret', `${isFx ? '假前' : '节前'}${preN}日%`]];
  if (isFx) cols.push(['off_ret', '缺位期%']);
  cols.push(['gap_ret', isFx ? '假后首日%' : '节后首日%'], ['post_ret', `${isFx ? '假后' : '节后'}${postN}日%`],
    ['cross_ret', '跨节%'], ['note', '备注']);
  $('#kOneTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const numKeys = ['pre_ret', 'off_ret', 'gap_ret', 'post_ret', 'cross_ret'];
  const draw = (list) => {
    $('#kOneTable tbody').innerHTML = list.map((r, i) => '<tr>' + cols.map(([k]) => {
      if (k === 'year') {
        const extra = [r.markets, r.days ? `${r.days} 天` : '',
          r.a_share_open_days ? `A股开门 ${r.a_share_open_days} 天` : '',
          r.shared_closed ? 'A股同休' : '', r.weekend_only ? '周末' : ''].filter(Boolean).join(' · ');
        return `<td><b>${r.year}</b>${extra ? `<div class="muted small">${extra}</div>` : ''}</td>`;
      }
      if (k === 'closed') return `<td class="muted">${String(r.closed || '').replace(/(\d{4})-/g, '')}</td>`;
      if (numKeys.includes(k)) return `<td class="${cls(r[k])}">${fmt(r[k])}</td>`;
      if (k === 'note') {
        const t = r.note || (r.suspended ? '停牌' : '');
        return `<td class="muted small">${t || '—'}</td>`;
      }
      return `<td class="muted">${r[k] || '—'}</td>`;
    }).join('') + '</tr>').join('');
  };
  draw(rows);
  sortableSub('#kOneTable', rows, cols, draw);
}

/* ---------------- 一键补最新（强制访问数据源，盘中覆盖当天K线） ---------------- */
const SRC_CN = { em: '东方财富', tx: '腾讯财经', ths: '同花顺', sina: '新浪', cache: '本地缓存',
  rebuilt: '本地重建（不复权×分红因子）', healed: '已纠正（原为新浪不复权段）' };

async function refreshLatest(silent = false) {
  const btn = $('#refreshLatestBtn');
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = '补数中…';
  try {
    const r = await api('/api/refresh', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: cur.code, adjust, kind: 'stock' }),
    });
    if (r.error) { toast(r.error); return null; }
    const it = (r.items || [])[0];
    if (!it) {
      const f = (r.failed || [])[0] || {};
      toast('补数失败：' + (f.msg || f.error || '数据源无响应'));
      return null;
    }
    await loadKline();
    const rt = (it.rt_price && Math.abs(it.rt_price - it.last_close) > 1e-6)
      ? `，实时 ${fmt(it.rt_price)}（${pct(it.rt_pct)}）` : '';
    const msg = `已补到 ${it.last_date} 收盘 ${fmt(it.last_close)}（${pct(it.pct)}）${rt}`
      + ` · 新增 ${it.added} 根 / 覆盖 ${it.updated} 根 · ${SRC_CN[it.source] || it.source}`;
    if (!silent) toast(msg, 5200);
    return it;
  } catch (e) {
    toast('补数失败：' + e.message);
    return null;
  } finally {
    btn.disabled = false; btn.textContent = label;
  }
}
$('#refreshLatestBtn').onclick = () => refreshLatest();
initOneHoliday().catch(() => {});   // 行情页「单票 × 单节逐年」的节名下拉

/* ---------------- 补历史（往前回补，不是补最新） ---------------- */
async function backfillSel() {
  const btn = $('#backfillBtn');
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = '补历史中…';
  try {
    const r = await api('/api/backfill', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: cur.code, adjust, kind: 'stock', want_start: '2015-01-01' }),
    });
    if (r.error) { toast(r.error); return null; }
    const it = (r.items || [])[0];
    if (!it) {
      const f = (r.failed || [])[0] || {};
      toast('补历史失败：' + (f.error || '数据源无响应'));
      return null;
    }
    await loadKline();
    if (it.ok === false) { toast('补历史：' + (it.note || '失败'), 5200); return it; }
    const note = it.note ? ` · ${it.note}` : '';
    toast(`历史起点 ${it.before} → ${it.after}，新增 ${it.added} 根（共 ${it.bars} 根，源 ${SRC_CN[it.source] || it.source || '—'}）${note}`, 6000);
    return it;
  } catch (e) {
    toast('补历史失败：' + e.message);
    return null;
  } finally {
    btn.disabled = false; btn.textContent = label;
  }
}
$('#backfillBtn').onclick = () => backfillSel();

async function backfillAll() {
  const btn = $('#backfillAllBtn');
  const hint = $('#bfHint');
  if (btn.dataset.running === '1') { toast('补历史任务还在跑，进度看右边'); return; }
  btn.dataset.running = '1';
  btn.disabled = true; btn.textContent = '任务启动中…';
  try {
    const r = await api('/api/backfill', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope: 'all', adjust, kind: 'stock', want_start: '2015-01-01' }),
    });
    if (r.error) { toast(r.error); return; }
    const jid = r.job_id;
    hint.textContent = `补历史任务 ${jid}：0/${r.total}`;
    toast(`已开始补全部缓存历史：${r.total} 只，后台跑，进度看按钮右边`, 5200);
    const tick = async () => {
      const s = await api('/api/backfill/status?id=' + jid);
      if (s.error) { hint.textContent = s.error; return; }
      const base = `${s.done}/${s.total}，新增 ${s.added} 根，最早 ${s.earliest || '—'}，失败 ${s.fail}`;
      hint.textContent = s.state === 'done' ? `补历史完成：${base}` : `补历史中 ${s.current}：${base}`;
      if (s.state !== 'done') setTimeout(tick, 3000);
      else {
        btn.dataset.running = ''; btn.disabled = false; btn.textContent = '⤒ 补全部缓存历史';
        toast(`补历史完成：${base}`, 6000);
      }
    };
    setTimeout(tick, 2500);
  } catch (e) {
    toast('启动补历史失败：' + e.message);
    btn.dataset.running = ''; btn.disabled = false; btn.textContent = '⤒ 补全部缓存历史';
  }
}
$('#backfillAllBtn').onclick = () => backfillAll();

/* ---------------- 一键补全部缓存的最新（不是补历史） ---------------- */
function rfReset() {
  const btn = $('#refreshAllBtn');
  btn.dataset.running = ''; btn.dataset.job = '';
  btn.disabled = false; btn.textContent = '⟳ 补全部最新';
}

const RF_STAGE = { scan: '扫尾部', bulk: '批量直填', sinak: '新浪日线补多根', slow: '单只补齐' };

function rfLine(s) {
  const nd = s.nodata ? `｜源里没这票 ${s.nodata}` : '';
  const base = `${s.done}/${s.total}｜补到新日期 ${s.advanced} 只（新增 ${s.added} 根）｜源没新数据 ${s.changed}｜无需更新 ${s.skipped}${nd}｜为保历史拦下 ${s.blocked}｜失败 ${s.fail}`;
  const tgt = s.target ? `｜目标 ${s.target}` : '';
  const bk = (s.bulk && s.bulk.filled)
    ? `｜批量直填 ${s.bulk.filled}/${s.bulk.cand}（${s.bulk.seconds}s，${s.bulk.batches} 批）` : '';
  const sk = (s.sinak && s.sinak.filled)
    ? `｜新浪日线 ${s.sinak.filled}/${s.sinak.cand} 只（${s.sinak.rows} 根，${s.sinak.seconds}s，剩 ${s.sinak.left} 只走慢路径）` : '';
  return { base, text: base + tgt + bk + sk };
}

/* 轮询一个补最新任务；页面刷新/切页后也能重新挂上来继续显示进度 */
function rfPoll(jobId) {
  const btn = $('#refreshAllBtn');
  const hint = $('#rfHint');
  let netErr = 0;
  const tick = async () => {
    let s;
    try {
      s = await api('/api/refresh/all/status?id=' + encodeURIComponent(jobId));
      netErr = 0;
    } catch (e) {
      netErr += 1;
      if (netErr >= 3) {           // 连续三次连不上：复位，别让按钮永远卡在"运行中"
        rfReset();
        hint.textContent = '查不到补最新进度（服务可能已重启），已复位；再点一次会跳过已经最新的股票';
        return;
      }
      setTimeout(tick, 4000); return;
    }
    if (s.error) {                 // 服务端明确说没有这个任务：复位按钮，避免卡死
      rfReset();
      hint.textContent = s.error;
      toast(s.error);
      return;
    }
    const { base, text } = rfLine(s);
    if (s.state === 'running') {
      const st = s.stage ? `[${RF_STAGE[s.stage] || s.stage}${s.stage_total ? ` ${s.stage_done || 0}/${s.stage_total}` : ''}] ` : '';
      hint.textContent = `补最新中 ${st}${s.current || ''}（到 ${s.current_last || '—'}）：${text}`;
      setTimeout(tick, 3000); return;
    }
    rfReset();
    if (s.state === 'paused') $('#refreshAllBtn').textContent = '⟳ 继续补最新（续跑余票）';
    const label = { done: '完成', stopped: '已停止', aborted: '已中止', interrupted: '被打断', paused: '已暂停' }[s.state] || s.state;
    const rest = s.state === 'paused' ? '（余票已记盘，再点一次「补全部最新」会先补它们）' : '';
    hint.textContent = `补最新${label}：${text}${rest}`;
    toast(`补最新${label}：${base}` + (s.note ? ` · ${s.note}` : ''), 7000);
    if ((s.samples || []).some((x) => x.code === cur.code)) loadKline();
  };
  tick();
}

async function refreshAll() {
  const btn = $('#refreshAllBtn');
  const hint = $('#rfHint');
  if (btn.dataset.running === '1') {          // 跑的时候再点 = 停止
    try {
      const r = await api('/api/refresh/all', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ stop: true, job_id: btn.dataset.job }),
      });
      toast(r.error || '已请求停止：当前这只跑完就停', 4000);
    } catch (e) { toast('停止失败：' + e.message); }
    return;
  }
  btn.dataset.running = '1';
  btn.disabled = true;
  btn.textContent = '启动中…';
  try {
    const r = await api('/api/refresh/all', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ adjust, kind: 'stock' }),
    });
    if (r.error) { rfReset(); hint.textContent = r.error; toast(r.error); return; }
    btn.dataset.job = r.job_id;
    btn.disabled = false;
    btn.textContent = '■ 停止补最新';
    hint.textContent = `${r.reused ? '已在跑' : '已开始'}：0/${r.total}`;
    if (!r.reused) toast(`已开始补全部缓存的最新：${r.total} 只，已最新的会自动跳过`, 5200);
    rfPoll(r.job_id);
  } catch (e) {
    rfReset();
    hint.textContent = '启动补最新失败：' + e.message;
  }
}
$('#refreshAllBtn').onclick = () => refreshAll();

/* 四个源的实时可用状态：红了＝这个源刚才连续失败被限流/反爬，正在冷却。
   放在补最新按钮旁边，用户一眼能分清「源被封了」和「软件坏了」。 */
async function rfHealth() {
  const el = $('#srcHealth');
  if (!el) return;
  try {
    const h = await api('/api/health');
    const S = h.sources || {};
    const nm = { em: '东财', tx: '腾讯', ths: '同花顺', sina: '新浪' };
    el.innerHTML = '源 ' + ['em', 'tx', 'ths', 'sina'].map((k) => {
      const s = S[k] || {};
      const label = nm[k] || k;
      if (s.available) return `<span style="color:#3fa46a">●${label}</span>`;
      return `<span style="color:#d06565">●${label}冷却 ${Math.ceil(s.cooldown || 0)}s</span>`;
    }).join(' ');
  } catch (e) { /* 静默：状态条拉不到不影响主流程 */ }
}
rfHealth();
setInterval(rfHealth, 30000);

function renderStats(s) {
  const srcName = { em: '东方财富', tx: '腾讯财经', ths: '同花顺', sina: '新浪（不复权）', cache: '本地缓存',
    rebuilt: '本地重建（不复权×分红因子，非源原生前复权）', healed: '已纠正口径（原尾部为新浪不复权）' }[s.source] || s.source;
  const dayChg = (s.day_chg === null || s.day_chg === undefined) ? '' : ` <span style="font-size:12px" class="${cls(s.day_chg)}">${pct(s.day_chg)}</span>`;
  const rows = [
    ['标的', `${s.name} <span class="muted">${s.code}</span>`, ''],
    ['最新价', fmt(s.last) + dayChg, ''],
    ['数据截至', `${s.last_date || s.end}`, ''],
    ['区间涨跌', pct(s.change), cls(s.change)],
    ['区间最高', fmt(s.high), ''],
    ['区间最低', fmt(s.low), ''],
    ['年化波动', fmt(s.vol) + '%', ''],
    ['最大回撤', fmt(s.max_dd) + '%', 'down'],
    ['日均成交额', s.amount_avg === null ? '—' : fmt(s.amount_avg) + '亿', ''],
    ['数据源', `<span style="font-size:13px">${srcName}</span>
      ${s.source_hist ? `<span class="muted" style="font-size:11px">（历史段：${SRC_CN[s.source_hist] || s.source_hist}）</span>` : ''}
      ${s.adjust_note ? `<div class="warn" style="font-size:11px;margin-top:4px;color:#e0a33e">${s.adjust_note}</div>` : ''}`, ''],
  ];
  $('#klineStats').innerHTML = rows.map(([k, v, c]) =>
    `<div class="stat"><div class="k">${k}</div><div class="v ${c}">${v}</div></div>`).join('');
}

function renderPrice(d) {
  const chart = chartOf('priceChart');
  const on = $$('#maChips input:checked').map((x) => x.value);
  const series = [{
    name: 'K线', type: 'candlestick', data: d.candle,
    itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN },
    xAxisIndex: 0, yAxisIndex: 0,
  }];
  const colors = { ma5: '#f0b90b', ma20: '#22d3ee', ma60: '#a855f7', ma120: '#64748b' };
  on.filter((k) => k.startsWith('ma')).forEach((k) => {
    series.push({
      name: k.toUpperCase(), type: 'line', data: d.ma[k], smooth: true,
      showSymbol: false, lineStyle: { width: 1, color: colors[k] }, itemStyle: { color: colors[k] },
    });
  });
  if (on.includes('boll')) {
    [['BOLL上', d.boll.up, '#f97316'], ['BOLL中', d.boll.mid, '#94a3b8'], ['BOLL下', d.boll.low, '#f97316']]
      .forEach(([n, arr, c]) => series.push({
        name: n, type: 'line', data: arr, showSymbol: false, smooth: true,
        lineStyle: { width: 1, color: c, type: n === 'BOLL中' ? 'solid' : 'dashed', opacity: .8 },
        itemStyle: { color: c },
      }));
  }
  series.push({
    name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: d.volume,
    itemStyle: { color: (p) => (p.data[2] === 1 ? UP : DOWN), opacity: .55 },
  });

  // 峰谷标注：峰（上涨段顶）红▼、谷（下跌段底）绿▲，只画已确认的
  if (d.extremes) {
    const pts = (arr, color, rotate) => arr.map((p) => ({
      value: [p.i, p.price], itemStyle: { color }, ext: p,
    }));
    series.push({
      name: `峰 p≥${d.extremes.pct}%`, type: 'scatter', xAxisIndex: 0, yAxisIndex: 0,
      data: pts(d.extremes.peaks, UP, 180), symbol: 'triangle', symbolRotate: 180,
      symbolSize: 9, symbolOffset: [0, -7], label: { show: false }, z: 12,
    });
    series.push({
      name: `谷 p≥${d.extremes.pct}%`, type: 'scatter', xAxisIndex: 0, yAxisIndex: 0,
      data: pts(d.extremes.troughs, DOWN, 0), symbol: 'triangle',
      symbolSize: 9, symbolOffset: [0, 7], label: { show: false }, z: 12,
    });
  }

  chart.setOption({
    animation: false,
    backgroundColor: 'transparent',
    legend: { top: 0, textStyle: { color: '#8b9bb4', fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
    tooltip: {
      trigger: 'axis', axisPointer: { type: 'cross', lineStyle: { color: '#2b3d52' } },
      backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f', textStyle: { color: '#dbe6f3', fontSize: 11.5 },
      formatter: (ps) => {
        const i = ps[0].dataIndex;
        const c = d.candle[i];
        const chg = i > 0 ? ((c[1] / d.candle[i - 1][1] - 1) * 100).toFixed(2) + '%' : '—';
        let s = `<b>${d.dates[i]}</b><br>开 ${fmt(c[0])} 收 ${fmt(c[1])}<br>高 ${fmt(c[3])} 低 ${fmt(c[2])}<br>涨跌 ${chg}`;
        ps.filter((p) => p.seriesType === 'line' && p.data != null).forEach((p) => {
          s += `<br><span style="color:${p.color}">●</span> ${p.seriesName} ${fmt(p.data)}`;
        });
        ps.filter((p) => p.data && p.data.ext).forEach((p) => {
          const e = p.data.ext;
          s += `<br><span style="color:${p.color}">◆</span> ${e.kindName || p.seriesName.split(' ')[0]} ${fmt(e.price)}`
            + `（振幅 ${e.amp == null ? '—' : fmt(e.amp) + '%'}，${e.lag} 个交易日后 ${e.confirm_date} 确认）`;
        });
        return s;
      },
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: [
      { left: 58, right: 22, top: 28, height: '56%' },
      { left: 58, right: 22, top: '70%', height: '17%' },
    ],
    xAxis: [
      { type: 'category', data: d.dates, boundaryGap: true, axisLine: AXIS, axisLabel: { color: AXIS.labelColor, fontSize: 10.5 }, splitLine: { show: false }, axisPointer: { z: 100 } },
      { type: 'category', gridIndex: 1, data: d.dates, axisLine: AXIS, axisLabel: { show: false }, splitLine: { show: false } },
    ],
    yAxis: [
      { scale: true, splitLine: { lineStyle: { color: '#18232f' } }, axisLabel: { color: AXIS.labelColor, fontSize: 10.5 }, axisLine: { show: false } },
      { gridIndex: 1, splitNumber: 2, axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false }, axisLine: { show: false } },
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: 0, end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], height: 16, bottom: 6, start: 0, end: 100, showDataShadow: false, borderColor: '#22303f', fillerColor: 'rgba(59,130,246,.16)', handleStyle: { color: '#3b82f6' }, textStyle: { color: '#7d8ea6', fontSize: 10 } },
    ],
    series,
  }, true);
}

function renderSub(d) {
  const card = $('#subCard');
  if (subType === 'none') { card.classList.add('hidden'); return; }
  card.classList.remove('hidden');
  const chart = chartOf('subChart');
  let series = [], legend = [];
  if (subType === 'macd') {
    series = [
      { name: 'MACD', type: 'bar', data: d.macd.hist, itemStyle: { color: (p) => (p.data >= 0 ? UP : DOWN), opacity: .7 } },
      { name: 'DIF', type: 'line', data: d.macd.dif, showSymbol: false, lineStyle: { width: 1, color: '#f0b90b' } },
      { name: 'DEA', type: 'line', data: d.macd.dea, showSymbol: false, lineStyle: { width: 1, color: '#22d3ee' } },
    ];
    legend = ['MACD', 'DIF', 'DEA'];
  } else if (subType === 'kdj') {
    series = [
      { name: 'K', type: 'line', data: d.kdj.k, showSymbol: false, lineStyle: { width: 1, color: '#f0b90b' } },
      { name: 'D', type: 'line', data: d.kdj.d, showSymbol: false, lineStyle: { width: 1, color: '#22d3ee' } },
      { name: 'J', type: 'line', data: d.kdj.j, showSymbol: false, lineStyle: { width: 1, color: '#a855f7' } },
    ];
    legend = ['K', 'D', 'J'];
  } else {
    series = [
      { name: 'RSI6', type: 'line', data: d.rsi.rsi6, showSymbol: false, lineStyle: { width: 1, color: '#f0b90b' } },
      { name: 'RSI14', type: 'line', data: d.rsi.rsi14, showSymbol: false, lineStyle: { width: 1, color: '#3b82f6' } },
    ];
    legend = ['RSI6', 'RSI14'];
  }
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    legend: { top: 0, textStyle: { color: '#8b9bb4', fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f', textStyle: { color: '#dbe6f3', fontSize: 11.5 } },
    grid: { left: 58, right: 22, top: 26, bottom: 22 },
    xAxis: { type: 'category', data: d.dates, axisLine: AXIS, axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
    yAxis: { scale: true, splitLine: { lineStyle: { color: '#18232f' } }, axisLabel: { color: AXIS.labelColor, fontSize: 10 }, axisLine: { show: false } },
    dataZoom: [{ type: 'inside', start: 0, end: 100 }],
    series,
  }, true);
  // 主图与副图联动缩放：按 group 绑定（echarts.connect 只接受 group 名或实例，不接受元素 id 数组）
  const sub = chartOf('subChart');
  chart.group = 'klsync';
  sub.group = 'klsync';
  echarts.connect('klsync');
}

/* ---------------- 回测 ---------------- */
function paramInputs(container, strategyId, prefix) {
  const s = STRATEGIES.find((x) => x.id === strategyId);
  container.innerHTML = (s?.params || []).map((p) => {
    if (p.type === 'enum') {
      return `<div class="row"><label>${p.label}</label>
        <select data-key="${p.key}" data-type="enum">${(p.options || []).map((o) =>
          `<option value="${o.value}"${o.value === p.default ? ' selected' : ''}>${o.label}</option>`).join('')}</select>
      </div>`;
    }
    return `
    <div class="row"><label>${p.label}</label>
      <input type="number" data-key="${p.key}" data-type="${p.type}"
             value="${p.default}" step="${p.step}" min="${p.min}" max="${p.max}">
    </div>`;
  }).join('') || '<div class="muted" style="padding:4px 0">该策略无可调参数</div>';
}
function readParams(container) {
  const out = {};
  container.querySelectorAll('input[data-key],select[data-key]').forEach((i) => {
    if (i.dataset.type === 'enum') { out[i.dataset.key] = i.value; return; }
    out[i.dataset.key] = i.dataset.type === 'int' ? parseInt(i.value, 10) : parseFloat(i.value);
  });
  return out;
}
function renderBtParams() {
  const id = $('#btStrategy').value;
  paramInputs($('#btParams'), id, 'bt');
  const s = STRATEGIES.find((x) => x.id === id);
  $('#btStrategyDesc').textContent = s ? [s.desc, s.risk_hint].filter(Boolean).join(' ') : '';
}
$('#btStrategy').onchange = renderBtParams;
$('#scStrategy').onchange = () => {
  paramInputs($('#scParams'), $('#scStrategy').value, 'sc');
  $('#scParams').classList.remove('hidden');
};

function renderScanParams() {
  paramInputs($('#scParams'), $('#scStrategy').value, 'sc');
}

async function runBacktest() {
  const btn = $('#runBtBtn');
  btn.disabled = true; btn.textContent = '回测中…';
  const payload = {
    code: $('#btCode').value.trim(),
    strategy: $('#btStrategy').value,
    params: readParams($('#btParams')),
    start: $('#btStart').value, end: $('#btEnd').value,
    cash: +$('#btCash').value,
    commission: +$('#btComm').value, stamp: +$('#btStamp').value,
    slippage: +$('#btSlip').value,
    position_pct: +$('#btPos').value,
    stop_loss: +$('#btSL').value, take_profit: +$('#btTP').value, trail: +$('#btTrail').value,
    respect_limit: $('#btLimit').checked,
    fixed: $('#btFixed').checked,
    adjust,
  };
  try {
    const d = await api('/api/backtest', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    if (d.error) { toast(d.error); return; }
    lastBt = d;
    cur.code = payload.code; cur.name = d.name;
    renderMetrics(d);
    renderNav(d); renderDD(d); renderTradeChart(d); renderYear(d); renderTradeTable(d);
    renderHoliday(d);
    renderScale(d);
    toast(`${d.name} · ${d.strategy_name} 回测完成`);
    if (d.adjust_note) toast('注意：' + d.adjust_note, 6000);
    if (d.warn) toast('⚠ ' + d.warn, 9000);
  } catch (e) { toast('回测失败：' + e.message); }
  finally { btn.disabled = false; btn.textContent = '开始回测'; }
}
$('#runBtBtn').onclick = runBacktest;

function renderMetrics(d) {
  const m = d.metrics;
  const items = [
    ['累计收益', pct(m.total_return), cls(m.total_return), 1],
    ['年化收益', pct(m.cagr), cls(m.cagr)],
    ['最大回撤', fmt(m.max_dd) + '%', 'down'],
    ['夏普比率', fmt(m.sharpe), cls(m.sharpe)],
    ['卡玛比率', fmt(m.calmar), cls(m.calmar)],
    ['年化波动', fmt(m.vol) + '%', ''],
    ['胜率', fmt(m.win_rate) + '%', ''],
    ['盈亏比', fmt(m.profit_factor), ''],
    ['交易次数', m.trades, ''],
    ['平均持仓', fmt(m.avg_hold, 1) + '天', ''],
    ['平均单笔', pct(m.avg_trade_ret), cls(m.avg_trade_ret)],
    ['持仓占比', fmt(m.exposure) + '%', ''],
    ['期末权益', fmt(m.final_equity, 0), ''],
    ['沪深300', m.bench_return !== undefined ? pct(m.bench_return) : '—', cls(m.bench_return)],
    ['超额收益', m.excess !== undefined ? pct(m.excess) : '—', cls(m.excess)],
    ['Beta', m.beta !== undefined ? fmt(m.beta) : '—', ''],
    ['Alpha(年化)', m.alpha !== undefined ? pct(m.alpha) : '—', cls(m.alpha)],
    ['索提诺', fmt(m.sortino), cls(m.sortino)],
    ['单笔最佳', pct(m.best_trade), 'up'],
    ['单笔最差', pct(m.worst_trade), 'down'],
  ];
  $('#btMetrics').innerHTML = items.map(([k, v, c, big]) =>
    `<div class="metric ${big ? 'big' : ''}"><div class="k">${k}</div><div class="v ${c}">${v}</div></div>`).join('')
    + (d.fixed ? `<div class="metric"><div class="k">资金模式</div><div class="v" style="font-size:14px">
        固定资金 · 已平仓 ${fmt(m.realized_pnl, 0)} 元</div></div>` : '')
    + (m.open_position ? `<div class="metric big"><div class="k">当前持仓（未平仓）</div>
        <div class="v">${m.open_position.shares} 股 @ ${fmt(m.open_position.entry_price)}
        浮盈 <span class="${cls(m.open_position.unrealized)}">${pct(m.open_position.unrealized_ret * 100)}</span></div></div>` : '');
}

function renderScale(d) {
  const card = $('#btScaleCard');
  const s = d.scale;
  if (!s) { card.classList.add('hidden'); return; }
  card.classList.remove('hidden');
  if (s.error) {
    $('#btScaleMeta').textContent = '';
    $('#btScaleStats').innerHTML = `<div class="empty">分批明细生成失败：${s.error}</div>`;
    $('#btScaleTable tbody').innerHTML = '';
    $('#btScaleHint').textContent = '';
    return;
  }
  const p = s.params || {};
  const refTxt = p.ref === 'prev' ? '昨收（单日涨幅）' : '持仓均价（浮盈）';
  $('#btScaleMeta').textContent =
    `跌 ${fmt(p.x, 2)}% 且近 ${p.z} 天涨幅 ≤ ${fmt(p.n, 2)}% 加仓 ${fmt(p.m, 1)}%本金 · `
    + `涨 ${fmt(p.y, 2)}%（参照${refTxt}）减仓 ${fmt(p.t, 1)}%持仓 · 总仓位上限 ${fmt(p.max_pos, 0)}%`;

  const stat = (k, v, c = '') => `<div class="metric"><div class="k">${k}</div><div class="v ${c}">${v}</div></div>`;
  $('#btScaleStats').innerHTML = [
    stat('触发信号', s.hits),
    stat('实际加仓', s.adds, 'up'),
    stat('减仓次数', s.cuts, 'down'),
    stat('平仓笔数', (d.metrics || {}).trades || 0),
    stat('不足1手跳过', s.skipped_n || 0),
    stat('当前持仓', s.open_shares ? `${s.open_shares} 股` : '空仓'),
  ].join('');

  const rows = s.events || [];
  const max = 300;
  const emptyTxt = (s.skipped_n && s.need_pct)
    ? `区间内 ${s.skipped_n} 个加仓信号全部没成交：m% 的钱不足 1 手。把「加仓 m%」调到 ≥ ${fmt(s.need_pct.m_min, 1)}%`
      + `（1 手约 ${fmt(s.need_pct.lot_cost, 0)} 元 / 初始资金 ${fmt(s.need_pct.init_cash, 0)} 元），或换低价股。`
    : '区间内没有触发加仓或减仓';
  $('#btScaleTable tbody').innerHTML = rows.slice(0, max).map((e) => `<tr>
      <td>${e.date}</td>
      <td class="${e.action === 'buy' ? 'up' : 'down'}">${e.action === 'buy' ? '加仓' : '减仓'}</td>
      <td>${fmt(e.price, 3)}</td>
      <td>${e.shares}</td>
      <td>${fmt(e.amount, 0)}</td>
      <td>${fmt(e.pct, 1)}%</td>
      <td class="muted">${e.reason}</td>
    </tr>`).join('') || `<tr><td colspan="7" class="empty">${emptyTxt}</td></tr>`;

  const notes = (s.notes || []).slice();
  if (rows.length > max) notes.unshift(`明细共 ${rows.length} 条，只显示前 ${max} 条。`);
  if (s.skipped_n) {
    const sk = (s.skipped || [])[0];
    notes.push(`有 ${s.skipped_n} 次加仓信号因「m% 金额不足 1 手」未成交`
      + (sk ? `（例：${sk.date} 额度 ${fmt(sk.budget, 0)} 元，1 手需 ${fmt(sk.lot_cost, 0)} 元）` : '')
      + '。这是真实下单约束，算法没有偷偷多买——把 m 调大或换低价股即可触发。');
  }
  $('#btScaleHint').innerHTML = notes.map((x) => `<div>· ${x}</div>`).join('');
}

function renderHoliday(d) {
  const card = $('#btHolidayCard');
  const h = d.holiday;
  if (!h) { card.classList.add('hidden'); return; }
  card.classList.remove('hidden');
  if (h.error) {
    $('#btHolidayMeta').textContent = '';
    $('#btHolidayStats').innerHTML = `<div class="empty">节假日明细生成失败：${h.error}</div>`;
    $('#btHolidayTable tbody').innerHTML = '';
    return;
  }
  const s = h.stats || {};
  $('#btHolidayMeta').textContent = `${d.name} · 节前第 ${h.x} 个交易日开盘买 → 节后第 ${h.y} 个交易日开盘卖`
    + ` · ${h.scope_cn || ''}` + (h.calendar_note ? ` · ${h.calendar_note}` : '');
  const best = s.best ? `${s.best.label} ${pct(s.best.ret)}` : '—';
  const worst = s.worst ? `${s.worst.label} ${pct(s.worst.ret)}` : '—';
  const bk = (h.by_kind || []).map((k) => [k.name, `${k.valid} 次 · 胜率 ${fmt(k.win_rate)}% · 均值 ${pct(k.avg)}`]);
  $('#btHolidayStats').innerHTML = [
    ['节假日事件', `${s.events || 0} 个`, '', 1],
    ['有效成交', `${s.valid || 0}（跳过 ${s.skipped || 0}）`, ''],
    ['胜率', fmt(s.win_rate) + '%', ''],
    ['平均单次', pct(s.avg), cls(s.avg)],
    ['中位单次', pct(s.median), cls(s.median)],
    ['平均持有', fmt(s.hold_avg, 1) + '天', ''],
    ['累计（复利）', pct(s.compound), cls(s.compound)],
    ['赚最多的一节', best, 'up'],
    ['亏最惨的一节', worst, 'down'],
  ].concat(bk).map(([k, v, c, big]) =>
    `<div class="metric ${big ? 'big' : ''}"><div class="k">${k}</div><div class="v ${c || ''}" style="font-size:14px">${v}</div></div>`).join('');
  const rows = h.events || [];
  $('#btHolidayTable tbody').innerHTML = rows.map((r) => {
    const ok = r.ret !== null && r.ret !== undefined;
    return `<tr>
      <td>${r.label}<span class="muted" style="font-size:11px"> ${r.name || ''}</span></td>
      <td>${r.kind === 'foreign' ? `<span class="cm-kind k-partner">外盘</span>` : `<span class="cm-kind k-client">国内</span>`}</td>
      <td class="muted" style="font-size:11px">${r.closed || '—'}${r.markets ? `<br>${r.markets}` : ''}</td>
      <td>${r.buy_date || '—'}</td>
      <td>${r.buy_px === null || r.buy_px === undefined ? '—' : fmt(r.buy_px)}</td>
      <td>${r.sell_date || '—'}</td>
      <td>${r.sell_px === null || r.sell_px === undefined ? '—' : fmt(r.sell_px)}</td>
      <td>${r.hold === null || r.hold === undefined ? '—' : r.hold + '天'}</td>
      <td class="${ok ? cls(r.ret) : ''}">${ok ? pct(r.ret) : `<span class="muted">跳过</span>`}</td>
      <td class="muted" style="font-size:11px">${r.note || (r.status === 'ok' ? '—' : (r.status || ''))}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="10"><div class="cm-empty">区间内没有落在窗口内的节假日</div></td></tr>';
  $('#btHolidayHint').innerHTML = (h.notes || []).join('<br>');
}

function renderNav(d) {
  const chart = chartOf('navChart');
  const series = [
    { name: '策略', type: 'line', data: d.nav, showSymbol: false, smooth: false,
      lineStyle: { width: 1.8, color: '#3b82f6' }, areaStyle: { color: 'rgba(59,130,246,.08)' } },
  ];
  if (d.bench_nav) {
    series.push({ name: '沪深300', type: 'line', data: d.bench_nav, showSymbol: false,
      lineStyle: { width: 1.2, color: '#8b9bb4', type: 'dashed' } });
  }
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    legend: { top: 0, textStyle: { color: '#8b9bb4', fontSize: 11 }, itemWidth: 12, itemHeight: 8 },
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f',
      textStyle: { color: '#dbe6f3', fontSize: 11.5 },
      formatter: (ps) => `<b>${ps[0].axisValue}</b><br>` + ps.map((p) =>
        `${p.marker}${p.seriesName} ${fmt(p.data, 3)}`).join('<br>') },
    grid: { left: 56, right: 20, top: 28, bottom: 46 },
    xAxis: { type: 'category', data: d.dates, axisLine: AXIS,
      axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
    yAxis: { scale: true, splitLine: { lineStyle: { color: '#18232f' } },
      axisLabel: { color: AXIS.labelColor, fontSize: 10 }, axisLine: { show: false } },
    dataZoom: [{ type: 'inside' }, { type: 'slider', height: 15, bottom: 8,
      borderColor: '#22303f', fillerColor: 'rgba(59,130,246,.16)', textStyle: { color: '#7d8ea6', fontSize: 10 } }],
    series,
  }, true);
}

function renderDD(d) {
  const chart = chartOf('ddChart');
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f',
      textStyle: { color: '#dbe6f3', fontSize: 11.5 }, formatter: (ps) => `<b>${ps[0].axisValue}</b><br>回撤 ${fmt(ps[0].data)}%` },
    grid: { left: 56, right: 20, top: 14, bottom: 26 },
    xAxis: { type: 'category', data: d.dates, axisLine: AXIS,
      axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
    yAxis: { max: 0, splitLine: { lineStyle: { color: '#18232f' } },
      axisLabel: { color: AXIS.labelColor, fontSize: 10, formatter: '{value}%' }, axisLine: { show: false } },
    series: [{ name: '回撤', type: 'line', data: d.drawdown, showSymbol: false,
      lineStyle: { width: 1, color: '#ef4444' }, areaStyle: { color: 'rgba(239,68,68,.22)' } }],
  }, true);
}

function renderTradeChart(d) {
  const chart = chartOf('tradeChart');
  const buys = d.markers.filter((m) => m.type === 'buy');
  const sells = d.markers.filter((m) => m.type === 'sell');
  const dateIdx = new Map(d.kline.dates.map((x, i) => [x, i]));
  const buyPts = buys.map((b) => ({ value: [dateIdx.get(b.date), b.price], itemStyle: { color: '#22d3ee' } }));
  const sellPts = sells.map((s) => ({ value: [dateIdx.get(s.date), s.price],
    itemStyle: { color: s.ret >= 0 ? UP : DOWN }, ret: s.ret }));
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f',
      textStyle: { color: '#dbe6f3', fontSize: 11.5 } },
    grid: { left: 56, right: 20, top: 16, bottom: 42 },
    xAxis: { type: 'category', data: d.kline.dates, axisLine: AXIS,
      axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
    yAxis: { scale: true, splitLine: { lineStyle: { color: '#18232f' } },
      axisLabel: { color: AXIS.labelColor, fontSize: 10 }, axisLine: { show: false } },
    dataZoom: [{ type: 'inside' }, { type: 'slider', height: 15, bottom: 8,
      borderColor: '#22303f', fillerColor: 'rgba(59,130,246,.16)', textStyle: { color: '#7d8ea6', fontSize: 10 } }],
    series: [
      { name: 'K线', type: 'candlestick', data: d.kline.candle,
        itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN } },
      { name: '买入', type: 'scatter', data: buyPts, symbol: 'triangle', symbolSize: 8,
        label: { show: false } },
      { name: '卖出', type: 'scatter', data: sellPts, symbol: 'triangle', symbolRotate: 180, symbolSize: 8,
        label: { show: true, position: 'top', fontSize: 9, color: '#c9d6e6',
          formatter: (p) => (p.data.ret * 100).toFixed(1) + '%' } },
    ],
  }, true);
}

function renderYear(d) {
  const chart = chartOf('yearChart');
  const y = d.metrics.yearly || {};
  const years = Object.keys(y);
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f',
      textStyle: { color: '#dbe6f3', fontSize: 11.5 }, formatter: (ps) => `${ps[0].axisValue}<br>${fmt(ps[0].data)}%` },
    grid: { left: 44, right: 16, top: 16, bottom: 26 },
    xAxis: { type: 'category', data: years, axisLine: AXIS,
      axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
    yAxis: { splitLine: { lineStyle: { color: '#18232f' } },
      axisLabel: { color: AXIS.labelColor, fontSize: 10, formatter: '{value}%' }, axisLine: { show: false } },
    series: [{ type: 'bar', data: years.map((k) => y[k]),
      itemStyle: { color: (p) => (p.data >= 0 ? UP : DOWN), opacity: .85 },
      label: { show: true, position: 'top', fontSize: 9, color: '#9fb0c7', formatter: (p) => p.data + '%' } }],
  }, true);
}

function renderTradeTable(d) {
  const rows = [...d.trades].reverse().slice(0, 300);
  $('#tradeCount').textContent = `共 ${d.trades.length} 笔（显示最近 ${rows.length} 笔）`;
  $('#tradeTable tbody').innerHTML = rows.map((t) => `
    <tr><td>${t.entry_date}</td><td>${fmt(t.entry_price)}</td>
    <td>${t.exit_date}</td><td>${fmt(t.exit_price)}</td>
    <td>${t.hold_days}</td><td class="${cls(t.ret)}">${pct(t.ret * 100)}</td>
    <td class="${cls(t.pnl)}">${fmt(t.pnl, 0)}</td><td>${t.reason}</td></tr>`).join('')
    || '<tr><td colspan="8" style="text-align:center;color:#8b9bb4">区间内没有产生平仓交易</td></tr>';
}

/* ---------------- 参数寻优 ---------------- */
function renderOpGrid() {
  const id = $('#opStrategy').value;
  const s = STRATEGIES.find((x) => x.id === id);
  const box = $('#opGrid');
  if (!s || !s.params.length) { box.innerHTML = '<div class="muted">该策略无可调参数</div>'; return; }
  const gridables = s.params.filter((p) => p.type !== 'enum');   // 枚举（如涨幅参照）不做网格
  if (!gridables.length) { box.innerHTML = '<div class="muted">该策略没有可用网格搜索的参数</div>'; return; }
  box.innerHTML = gridables.map((p) => {
    const def = Number(p.default);
    const lo = Number(p.min), hi = Number(p.max);
    let start, end;
    if (p.type === 'int') {
      start = Math.max(lo, Math.round(def * 0.5));
      end = Math.min(hi, Math.round(def * 1.6));
      if (end - start < 8) end = Math.min(hi, start + 8);
    } else {
      start = Math.max(lo, +(def * 0.6).toFixed(2));
      end = Math.min(hi, +(def * 1.4).toFixed(2));
      if (end - start < 0.4) end = Math.min(hi, +(start + 0.4).toFixed(2));
    }
    const step = p.type === 'int'
      ? Math.max(1, Math.round((end - start) / 4))
      : Math.max(Number(p.step), +((end - start) / 4).toFixed(2));
    return `<div class="grid-row" data-key="${p.key}" data-type="${p.type}">
      <div class="row" style="grid-template-columns:70px 1fr"><label>${p.label}</label>
        <div style="display:flex;gap:4px">
          <input class="g-start" type="number" value="${start}" step="${p.step}" title="起始值" style="width:33%">
          <input class="g-end" type="number" value="${end}" step="${p.step}" title="结束值" style="width:33%">
          <input class="g-step" type="number" value="${step}" step="${p.step}" title="步长" style="width:33%">
        </div>
      </div></div>`;
  }).join('');
}
$('#opStrategy').onchange = renderOpGrid;

function collectGrid() {
  const keys = [], values = [];
  let truncated = false;
  $$('#opGrid .grid-row').forEach((r) => {
    const type = r.dataset.type;
    let a = parseFloat(r.querySelector('.g-start').value);
    let b = parseFloat(r.querySelector('.g-end').value);
    let st = parseFloat(r.querySelector('.g-step').value);
    if (!(st > 0)) st = 1;
    if (a > b) [a, b] = [b, a];
    const vals = [];
    for (let v = a; v <= b + 1e-9; v += st) {
      if (vals.length >= 12) { truncated = true; break; }
      vals.push(type === 'int' ? Math.round(v) : +v.toFixed(4));
    }
    if (vals.length) { keys.push(r.dataset.key); values.push(vals); }
  });
  const grid = {};
  keys.forEach((k, i) => { grid[k] = values[i]; });
  if (truncated) toast('每个参数最多取 12 个值，超出部分已忽略');
  return { keys, grid, truncated };
}

async function runOptimize() {
  const btn = $('#runOpBtn');
  const { keys, grid } = collectGrid();
  if (!keys.length) { toast('请先设置参数范围'); return; }
  btn.disabled = true; btn.textContent = '寻优中…';
  try {
    const d = await api('/api/optimize', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        code: $('#opCode').value.trim(), strategy: $('#opStrategy').value,
        grid, metric: $('#opMetric').value,
        start: $('#opStart').value, end: $('#opEnd').value,
        cash: +$('#opCash').value, adjust,
        fixed: $('#opFixed').checked,
      }),
    });
    if (d.error) { toast(d.error); return; }
    renderOpBest(d); renderOpChart(d); renderOpTable(d);
    toast(`寻优完成，共 ${d.combos} 组有效组合`);
  } catch (e) { toast('寻优失败：' + e.message); }
  finally { btn.disabled = false; btn.textContent = '开始寻优'; }
}
$('#runOpBtn').onclick = runOptimize;

function renderOpBest(d) {
  const b = d.best;
  if (!b) { $('#opBest').innerHTML = ''; return; }
  const pstr = Object.keys(b).filter((k) => !['total_return', 'cagr', 'sharpe', 'max_dd', 'calmar', 'win_rate', 'trades', 'score'].includes(k))
    .map((k) => `${k}=${b[k]}`).join(' / ');
  $('#opBest').innerHTML = `
    <div class="metric big"><div class="k">最优参数</div><div class="v" style="font-size:14px">${pstr || '—'}</div></div>
    <div class="metric"><div class="k">优化值</div><div class="v ${cls(b.score)}">${fmt(b.score)}</div></div>
    <div class="metric"><div class="k">累计收益</div><div class="v ${cls(b.total_return)}">${pct(b.total_return)}</div></div>
    <div class="metric"><div class="k">年化收益</div><div class="v ${cls(b.cagr)}">${pct(b.cagr)}</div></div>
    <div class="metric"><div class="k">最大回撤</div><div class="v down">${fmt(b.max_dd)}%</div></div>
    <div class="metric"><div class="k">胜率</div><div class="v">${fmt(b.win_rate)}%</div></div>
    <div class="metric"><div class="k">交易次数</div><div class="v">${b.trades}</div></div>`;
}

function renderOpChart(d) {
  const chart = chartOf('opChart');
  const keys = d.keys, rows = d.rows;
  const metric = $('#opMetric').selectedOptions[0].textContent;
  $('#opHeatTitle').textContent = `（${metric}，${d.strategy_name}）`;
  if (!rows.length) { chart.clear(); return; }

  if (keys.length >= 2) {
    const kx = keys[0], ky = keys[1];
    const xs = [...new Set(rows.map((r) => r[kx]))].sort((a, b) => a - b);
    const ys = [...new Set(rows.map((r) => r[ky]))].sort((a, b) => a - b);
    const agg = {};
    rows.forEach((r) => {
      const key = r[kx] + '|' + r[ky];
      (agg[key] = agg[key] || []).push(r.score ?? 0);
    });
    const data = [];
    xs.forEach((x, i) => ys.forEach((y, j) => {
      const arr = agg[x + '|' + y];
      if (arr) data.push([i, j, +(arr.reduce((a, b) => a + b, 0) / arr.length).toFixed(3)]);
    }));
    const vals = data.map((x) => x[2]);
    chart.setOption({
      animation: false, backgroundColor: 'transparent',
      tooltip: { backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f', textStyle: { color: '#dbe6f3', fontSize: 11.5 },
        formatter: (p) => `${kx}=${xs[p.data[0]]}, ${ky}=${ys[p.data[1]]}<br>${metric} ${p.data[2]}` },
      grid: { left: 62, right: 84, top: 16, bottom: 48 },
      xAxis: { type: 'category', data: xs, name: kx, nameTextStyle: { color: '#7d8ea6' },
        axisLine: AXIS, axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitArea: { show: true } },
      yAxis: { type: 'category', data: ys, name: ky, nameTextStyle: { color: '#7d8ea6' },
        axisLine: AXIS, axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitArea: { show: true } },
      visualMap: { min: Math.min(...vals), max: Math.max(...vals), calculable: true, orient: 'vertical',
        right: 8, top: 'middle', textStyle: { color: '#7d8ea6', fontSize: 10 },
        inRange: { color: ['#0f2a3f', '#155e75', '#0ea5e9', '#22d3ee', '#fde68a', '#f59e0b'] } },
      series: [{ type: 'heatmap', data, label: { show: true, fontSize: 9, color: '#0b1220' },
        emphasis: { itemStyle: { borderColor: '#fff', borderWidth: 1 } } }],
    }, true);
  } else if (keys.length === 1) {
    const kx = keys[0];
    const sorted = [...rows].sort((a, b) => a[kx] - b[kx]);
    chart.setOption({
      animation: false, backgroundColor: 'transparent',
      tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f',
        textStyle: { color: '#dbe6f3', fontSize: 11.5 } },
      grid: { left: 56, right: 24, top: 20, bottom: 36 },
      xAxis: { type: 'category', data: sorted.map((r) => r[kx]), name: kx, nameTextStyle: { color: '#7d8ea6' },
        axisLine: AXIS, axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
      yAxis: { splitLine: { lineStyle: { color: '#18232f' } }, axisLabel: { color: AXIS.labelColor, fontSize: 10 }, axisLine: { show: false } },
      series: [{ name: metric, type: 'line', data: sorted.map((r) => r.score), showSymbol: true, symbolSize: 5,
        lineStyle: { color: '#22d3ee', width: 1.6 }, itemStyle: { color: '#22d3ee' },
        areaStyle: { color: 'rgba(34,211,238,.10)' } }],
    }, true);
  } else {
    chart.clear();
  }
}

function renderOpTable(d) {
  const cols = [...d.keys, 'total_return', 'cagr', 'sharpe', 'max_dd', 'calmar', 'win_rate', 'trades'];
  const head = ['#', ...cols.map((c) => ({
    total_return: '累计%', cagr: '年化%', sharpe: '夏普', max_dd: '回撤%',
    calmar: '卡玛', win_rate: '胜率%', trades: '交易',
  }[c] || c))];
  $('#opTable thead').innerHTML = '<tr>' + head.map((h) => `<th>${h}</th>`).join('') + '</tr>';
  $('#opTable tbody').innerHTML = d.rows.slice(0, 60).map((r, i) =>
    `<tr><td>${i + 1}</td>` + cols.map((c) => {
      const v = r[c];
      const isPct = ['total_return', 'cagr', 'max_dd', 'win_rate'].includes(c);
      const c2 = ['total_return', 'cagr', 'sharpe', 'calmar', 'win_rate'].includes(c) ? cls(v) : '';
      return `<td class="${c2}">${isPct ? fmt(v) : (c === 'trades' ? v : fmt(v))}</td>`;
    }).join('') + '</tr>').join('');
}

/* ---------------- 批量扫描 ---------------- */
$('#scSource').onchange = (e) => {
  const v = e.target.value;
  $('#scPoolRow').classList.toggle('hidden', v !== 'pool');
  $('#scBoardRow').classList.toggle('hidden', v !== 'pool');
  $('#scCodesRow').classList.toggle('hidden', v !== 'manual');
};

$('#scMode').onchange = (e) => {
  const mode = e.target.value;
  const swing = mode === 'swing';
  const extreme = mode === 'extreme';
  const streak = mode === 'streak';
  const volMode = mode === 'vol';
  const profit = mode === 'profit';
  const lossMode = mode === 'loss';
  const nearMode = mode === 'nearhigh';
  const legsMode = mode === 'legs';
  const holidayMode = mode === 'holiday';
  const hitMode = mode === 'holiday_hit';
  const sensMode = mode === 'holiday_sens';
  const foreignMode = mode === 'foreign';
  const luckMode = mode === 'luck';
  const diveMode = mode === 'dive';
  const stat = swing || extreme || streak || volMode || profit || lossMode || nearMode || legsMode || holidayMode || hitMode || sensMode || foreignMode || luckMode || diveMode;
  ['#scStrategyRow', '#scParams', '#scMinRow'].forEach((s) => $(s).classList.toggle('hidden', stat));
  ['#scUpRow', '#scDownRow', '#scSortRow'].forEach((s) => $(s).classList.toggle('hidden', !swing));
  ['#scExtPctRow', '#scExtSortRow'].forEach((s) => $(s).classList.toggle('hidden', !extreme));
  ['#scStreakRecentRow', '#scStreakSortRow'].forEach((s) => $(s).classList.toggle('hidden', !streak));
  ['#scVolThrRow', '#scVolSortRow'].forEach((s) => $(s).classList.toggle('hidden', !volMode));
  ['#scProfitPctRow', '#scProfitCostRow', '#scProfitSortRow'].forEach((s) => $(s).classList.toggle('hidden', !profit));
  ['#scLossDropRow', '#scLossSortRow'].forEach((s) => $(s).classList.toggle('hidden', !lossMode));
  ['#scNearRow', '#scNearRiseRow', '#scNearSortRow'].forEach((s) => $(s).classList.toggle('hidden', !nearMode));
  ['#scLegsXRow', '#scLegsYRow', '#scLegsZRow', '#scLegsSortRow'].forEach((s) => $(s).classList.toggle('hidden', !legsMode));
  $('#scHolidayRow').classList.toggle('hidden', !(holidayMode || foreignMode || hitMode || sensMode));
  $('#scHolidayFxRow').classList.toggle('hidden', !(holidayMode || hitMode || sensMode));
  ['#scHitUpRow', '#scHitDownRow', '#scHitSortRow'].forEach((s) => $(s).classList.toggle('hidden', !hitMode));
  ['#scSensUpRow', '#scSensDownRow', '#scSensMinRow', '#scSensSortRow'].forEach((s) => $(s).classList.toggle('hidden', !sensMode));
  $('#scForeignRow').classList.toggle('hidden', !foreignMode);
  ['#scLuckXRow', '#scLuckYRow', '#scLuckMdRow', '#scLuckMinRow', '#scLuckGoodRow', '#scLuckSortRow']
    .forEach((s) => $(s).classList.toggle('hidden', !luckMode));
  ['#scDiveXRow', '#scDiveDropRow', '#scDiveYRow', '#scDiveMinRow', '#scDiveOverlapRow', '#scDiveRangeRow', '#scDiveSortRow']
    .forEach((s) => $(s).classList.toggle('hidden', !diveMode));
  $('#runScanBtn').textContent = stat ? '开始统计' : '开始扫描';
  $('#scHint').textContent = swing
    ? '统计区间内每日涨跌幅：分别数出「单日涨幅 ≥ x%」和「单日跌幅 ≥ y%」的天数，按次数排名。'
    : extreme
      ? `把走势切成一段段上涨/下跌：从极值反转 p% 才算一段结束，数出上涨段的顶（峰）与下跌段的底（谷）。极值日与确认日分开记录，确认日一定更晚。`
      : streak
        ? `按天切「连涨/连跌」：连续同向的几天算一段，统计段数、平均与最长天数、长度分布；另按近期窗口单算一遍，并用「当前连续」看谁正在走。`
        : volMode
          ? `波动日 = 当日振幅 ≥ x% 或 涨跌幅 ≥ x%（取或，一天算一次）；波动频率 = 波动日 ÷ 交易日。再看日均振幅 / ATR% / 年化波动率判断「晃多大」。`
          : profit
            ? `两种口径同屏：①完美波段 = 谷买峰卖（事后知道顶底，做不到，只是上界）；②确认交易 = 从谷反弹 p% 的确认日收盘进、从峰回落 p% 的确认日收盘出，扣双边成本。两者之差就是「事后诸葛亮」值多少钱。`
            : lossMode
              ? `找区间内跌得最惨的：区间跌幅（首尾）是账户口径，最大回撤是「中途最痛」——先腰斩再反弹回来的票首尾可能没亏，但回撤照样 −60%。另给最惨单日 / 最惨一周 / 最长连跌 / 下跌日占比 / 当前距高点。`
              : nearMode
                ? `反过来找「位置高」的：末日收盘距区间最高收盘的跌幅 ≤ y%（贴着新高、没怎么回撤），或距区间最低收盘的涨幅 ≥ x%（已经从底部弹起来）。两条是「或」不是「且」，所以一定要看「区间位置%」——同样是 +50%，位置 95% 是贴着新高，位置 12% 是从地板弹到半山腰。`
                : legsMode
                  ? `数「一整段」而不是「一天」：把走势切成一次次上涨、一次次下跌，从上一个拐点回抽/反弹不到 z% 的小反复直接并进上一段（例：0 → +5% → +4% → +6%，那 1 个点的回抽不到 z%，合并成「一次涨到 +6%」）。段振幅 ≥ x% 记一次「达标涨」，跌幅 ≥ y% 记一次「达标跌」。拐点要等反转 z% 之后才能确认（列表里给了平均滞后天数「确认滞后」），属事后描述口径、不是能实时下单的信号。`
                  : holidayMode
                ? `按真实休市缺口找出每个节假日（不依赖写死的放假表），勾上「含外盘假日」还会把美股/英股/德股/法股休市那几天一起并进来（A 股照常开门，多一段「缺位期」）。每节给节前 N 日、节后首日（含假期跳空的真实定价）、节后 N 日、跨节合计四段涨幅，并在同一张表里排出该节涨最好 / 跌最惨的股票。`
                : hitMode
                  ? `数「节假日到底动了没有」：把每只票在每个节上的跨节涨跌拿出来，分别数 ≥ +x% 和 ≤ −y% 的次数与频率。同一套 analyze，和节假日涨跌表的数字一一对得上；样本越少的票次数越虚，所以频率和参与节数同屏给。`
                  : sensMode
                  ? `换个问题：它有多容易被节假日拉动。主指标「敏感度」= 平均 |跨节涨跌|%（不分方向），另给「首日敏感度」= 平均 |节后首日跳空|%；再配胜率（跨节>0 的比例）、±x%/y% 命中率、总市值。敏感度高但胜率 50% ≈ 抛硬币，只是硬币抛得高；命中率高但敏感度低 ≈ 动是动了，赚不回手续费。`
                  : diveMode
                  ? `扫遍本地缓存里的全部标的（约 5000 只，不联网、不受上面「股票池 / 数量 N」影响）：任何一天只要它前面连续 x 个交易日在跌，就把那天收盘当买点、之后第 y 个交易日收盘当卖点，统计这一堆信号赚了多少。样本量按「次」算、不是按「年」，所以看中位数和胜率才有意义；顶部「全池基准」是把所有票的信号混在一起的中位数 —— 单只票要跑赢它，才说明这个连跌反弹节奏真的是它自己的。`
                  : luckMode
                  ? `把「抽签」跑遍本地缓存里的全部标的（约 5000 只，不联网、不受上面「股票池 / 数量 N」影响）：每年取最接近今天（或你填的月日）的交易日做锚点，锚点前 x 天买入、后 y 天卖出，只算卖出日已在历史上的年份（当年单列）。按中位数排，不按均值 —— 均值会被一年暴涨拉飞。`
                  : foreignMode
                  ? `外盘（美/英/德/法）休市时 A 股照常开门，所以不叫"节后跳空"：假前 N 日 → 外盘缺位期（A 股自己在没外盘指引时怎么走）→ 假后首日 → 假后 N 日 → 跨节合计，五段。日期按复活节算法 + 各国替代日规则逐日算，不写死放假表。`
                  : '首次扫描需要下载历史数据，之后走本地缓存会快很多。';
  $('#scResultHead').innerHTML = swing
    ? '涨跌频率排行 <span class="muted">（点表头排序，点行载入行情）</span>'
    : extreme
      ? '峰谷极值频率排行 <span class="muted">（点表头排序，点行在行情页看峰谷标注）</span>'
      : streak
        ? '连涨连跌统计 <span class="muted">（点表头排序，点行载入行情）</span>'
        : volMode
          ? '波动频率排行 <span class="muted">（点表头排序，点行载入行情）</span>'
          : profit
            ? '波段收益排行 <span class="muted">（点表头排序，点行载入行情）</span>'
            : lossMode
              ? '跌幅排行（跌最惨） <span class="muted">（点表头排序，点行载入行情）</span>'
              : nearMode
                ? '近高点 / 远离底部 <span class="muted">（点表头排序，点行载入行情；dd = 距高点跌幅，rise = 距低点涨幅）</span>'
                : legsMode
                  ? '波段腿排行（涨够 x% / 跌够 y%） <span class="muted">（点表头排序，点行载入行情；悬停「最大涨/跌段」看起止日）</span>'
                  : holidayMode
                ? '每只票 × 每个节假日 <span class="muted">（点表头排序，点行载入行情；上方是列表汇总）</span>'
                : hitMode
                  ? '节假日 ±x% 命中排行 <span class="muted">（点表头排序，点行载入行情）</span>'
                  : sensMode
                  ? '节假日敏感度排行 <span class="muted">（点表头排序，点行载入行情；敏感度 = 平均 |跨节|%）</span>'
                  : diveMode
                  ? '连跌后反弹排行（x 连跌超 n% → 后 y 天） <span class="muted">（点表头排序，点行载入行情；中位数排序，最好/最差单次独立成列）</span>'
                  : luckMode
                  ? '好运股排行（抽签同口径） <span class="muted">（点表头排序，点行载入行情；中位数排序，最强/最弱单年独立成列）</span>'
                  : foreignMode
                  ? '每只票 × 每个外盘假日 <span class="muted">（点表头排序，点行载入行情；上方是列表汇总）</span>'
                  : '扫描结果 <span class="muted">（点表头排序，点行载入回测）</span>';
  $('#scTable thead').innerHTML = ''; $('#scTable tbody').innerHTML = '';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  $('#scSubCard').style.display = 'none';
  $('#scSubCard2').style.display = 'none';
  $('#scYearCard').style.display = 'none';
  $('#scSubTable thead').innerHTML = ''; $('#scSubTable tbody').innerHTML = '';
  $('#scSubTable2 thead').innerHTML = ''; $('#scSubTable2 tbody').innerHTML = '';
  $('#scYearTable thead').innerHTML = ''; $('#scYearTable tbody').innerHTML = '';
  RANK_STATE.overall = []; RANK_STATE.agg = []; RANK_STATE.foreign = false;
  pagerOf('#scTable').filter = '';   // 新跑一轮：链位筛选回到「全部」
  $('#scStageBar').classList.add('hidden');
};

async function runScan() {
  const mode = $('#scMode').value;
  const cc = $('#chainCard');
  if (cc) { cc.classList.add('hidden'); cc.innerHTML = ''; }   // 新跑一轮先收掉上一轮的链路汇总
  const lf = $('#scLuckFilter');
  if (lf && mode !== 'luck') { lf.classList.add('hidden'); luckState = null; }
  if (mode === 'swing') return runSwing();
  if (mode === 'extreme') return runExtreme();
  if (mode === 'streak') return runStreak();
  if (mode === 'vol') return runVol();
  if (mode === 'profit') return runProfit();
  if (mode === 'loss') return runLoss();
  if (mode === 'nearhigh') return runNear();
  if (mode === 'legs') return runLegs();
  if (mode === 'holiday') return runHoliday();
  if (mode === 'holiday_hit') return runHits();
  if (mode === 'holiday_sens') return runSens();
  if (mode === 'foreign') return runForeign();
  if (mode === 'luck') return runLuck();
  if (mode === 'dive') return runDive();
  const btn = $('#runScanBtn');
  btn.disabled = true; btn.textContent = '扫描中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  try {
    const d = await api('/api/scan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        strategy: $('#scStrategy').value,
        params: readParams($('#scParams')),
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        adjust, min_trades: +$('#scMinTrades').value,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始扫描'; return; }
    pollScan(d.job_id, d.total);
  } catch (e) {
    toast('扫描失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始扫描';
  }
}
$('#runScanBtn').onclick = runScan;

function pollScan(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/scan/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 数据多时首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始扫描';
        renderScanResult(s);
        toast(`扫描完成：${s.results.length} 只成功，${s.failed_count} 只失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderScanResult(s) {
  const minT = +$('#scMinTrades').value || 0;
  const rows = s.results.filter((r) => r.trades >= minT);
  const failed = s.failed_count || 0;
  const avg = rows.length ? rows.reduce((a, r) => a + r.sharpe, 0) / rows.length : 0;
  const pos = rows.filter((r) => r.total_return > 0).length;
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">扫描成功</div><div class="v">${s.results.length}/${s.total}</div></div>
    <div class="metric"><div class="k">取数失败</div><div class="v ${failed ? 'down' : ''}">${failed}</div></div>
    <div class="metric"><div class="k">正收益占比</div><div class="v up">${rows.length ? ((pos / rows.length) * 100).toFixed(1) : 0}%</div></div>
    <div class="metric"><div class="k">平均夏普</div><div class="v ${cls(avg)}">${fmt(avg)}</div></div>
    <div class="metric"><div class="k">策略</div><div class="v" style="font-size:13px">${s.strategy}</div></div>
    <div class="metric big"><div class="k">参数</div><div class="v" style="font-size:13px">${Object.entries(s.params).map(([k, v]) => `${k}=${v}`).join(' / ') || '默认'}</div></div>`;

  const fails = s.failed || [];
  $('#scFailed').innerHTML = fails.length
    ? `取数失败的标的（可重试）：` + fails.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码', 0], ['name', '名称', 0], ['last', '最新价', 0],
    ['total_return', '累计%', 1], ['cagr', '年化%', 1], ['sharpe', '夏普', 1],
    ['max_dd', '回撤%', 1], ['calmar', '卡玛', 1], ['win_rate', '胜率%', 1],
    ['trades', '交易', 0], ['exposure', '持仓%', 0],
  ];
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const body = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k, , isPct]) => {
      let v = r[k];
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      const c = ['total_return', 'cagr', 'sharpe', 'calmar', 'win_rate'].includes(k) ? cls(v) : '';
      return `<td class="${c}">${k === 'trades' ? v : fmt(v)}</td>`;
    }).join('') + '</tr>').join('');
  $('#scTable tbody').innerHTML = body;
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => {
    $('#btCode').value = tr.dataset.code;
    switchTab('backtest');
    runBacktest();
  });
  makeSortable('#scTable', rows, cols, (r) => {
    $('#btCode').value = r.code;
    switchTab('backtest');
    runBacktest();
  });
}

/* ---------------- 涨跌频率排行 ---------------- */
async function runSwing() {
  const btn = $('#runScanBtn');
  const up = +$('#scUpPct').value, down = +$('#scDownPct').value;
  if (!(up > 0 && down > 0)) { toast('上涨/下跌阈值必须大于 0'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = '';
  try {
    const d = await api('/api/swing', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        up_pct: up, down_pct: down, sort: $('#scSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollSwing(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollSwing(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/swing/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderSwingResult(s);
        toast(`统计完成：${s.results.length} 只成功，${s.failed_count} 只失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderSwingResult(s) {
  const rows = s.results;
  const avg = rows.length ? rows.reduce((a, r) => a + r.total_freq, 0) / rows.length : 0;
  const top = rows[0];
  const days = rows.length ? rows[0].days : 0;
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">样本天数</div><div class="v">${days}</div></div>
    <div class="metric"><div class="k">取数失败</div><div class="v ${s.failed_count ? 'down' : ''}">${s.failed_count}</div></div>
    <div class="metric"><div class="k">平均触发频率</div><div class="v">${avg.toFixed(2)}%</div></div>
    <div class="metric"><div class="k">最高合计次数</div><div class="v up">${top ? `${top.total} 次` : '-'}</div></div>
    <div class="metric"><div class="k">条件</div><div class="v" style="font-size:13px">单日 ≥ +${s.up_pct}% / ≤ −${s.down_pct}%</div></div>
    <div class="metric big"><div class="k">区间</div><div class="v" style="font-size:13px">${s.start_date} ~ ${s.end_date}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['up', '涨x%次数'], ['up_freq', '涨频率%'],
    ['down', '跌y%次数'], ['down_freq', '跌频率%'],
    ['total', '合计次数'], ['total_freq', '合计频率%'],
    ['range_ret', '区间涨跌%'], ['days', '交易日'],
  ];
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (k === 'range_ret') return `<td class="${cls(r.range_ret)}">${fmt(r.range_ret)}</td>`;
      return `<td>${fmt(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));
}

/* ---------------- 结果表分页 ---------------- */
// 「名称 + 所属行业 + 产业链三段」：industry / stage 都由后端随行对象下发
const STAGE_CLS = { '原材料': 'st-raw', '生产': 'st-make', '销售或服务': 'st-sell' };
function nameWithInd(r, bold) {
  const n = bold ? `<b>${r.name}</b>` : `${r.name}`;
  const ind = (r && r.industry) ? `<span class="ind-tag" title="所属行业">${r.industry}</span>` : '';
  const stage = (r && r.stage) ? `<span class="stage-tag ${STAGE_CLS[r.stage] || ''}" title="产业链环节">${r.stage}</span>` : '';
  return n + ind + stage;
}

/* 产业链三段 × 区间涨跌只数汇总（只在该模式「一行一只票」时统计；节假日明细一行一节，不统计） */
const CHAIN_RET_KEYS = ['ret', 'total_return', 'range_ret', 'hold_ret', 'real_ret', 'cross_avg'];
const CHAIN_RET_LABEL = {
  ret: '区间涨跌', total_return: '全周期收益', range_ret: '区间涨跌',
  hold_ret: '持仓收益', real_ret: '可实现收益', cross_avg: '跨节均值',
};
function updateChain(rows, cols) {
  const box = $('#chainCard');
  if (!box) return;
  const list = rows || [];
  const codes = new Set(list.map((r) => r.code));
  const keys = new Set((cols || []).map((c) => c[0]));
  const rk = CHAIN_RET_KEYS.find((k) => keys.has(k) && list.some((r) => typeof r[k] === 'number'));
  if (!list.length || codes.size !== list.length || !rk) { box.classList.add('hidden'); box.innerHTML = ''; return; }
  const order = ['原材料', '生产', '销售或服务'];
  const agg = {};
  order.forEach((s) => { agg[s] = { up: 0, down: 0, flat: 0, na: 0, n: 0 }; });
  const other = { up: 0, down: 0, flat: 0, na: 0, n: 0 };
  list.forEach((r) => {
    const b = agg[r.stage] || other;
    b.n += 1;
    const v = r[rk];
    if (typeof v !== 'number') b.na += 1;
    else if (v > 0) b.up += 1;
    else if (v < 0) b.down += 1;
    else b.flat += 1;
  });
  const card = (title, b, cls) => {
    const rated = b.n - b.na;
    const pct = rated ? Math.round((b.up / rated) * 100) : null;
    return `<div class="chain-item ${cls}">
      <div class="chain-h">${title}<span class="chain-n">${b.n} 只</span></div>
      <div class="chain-nums"><span class="up">涨 ${b.up}</span><span class="dn">跌 ${b.down}</span>${b.flat ? `<span class="fl">平 ${b.flat}</span>` : ''}${b.na ? `<span class="fl">无数据 ${b.na}</span>` : ''}</div>
      <div class="chain-sub">${pct === null ? '—' : `上涨占比 ${pct}%`}</div>
    </div>`;
  };
  let html = `<div class="chain-title">产业链三段 · ${CHAIN_RET_LABEL[rk] || '区间涨跌'}（涨/跌只数，共 ${list.length} 只）</div><div class="chain-row">` +
    order.map((s) => card(s, agg[s], STAGE_CLS[s])).join('') +
    ((other.n) ? card('未分类', other, '') : '') + '</div>';
  box.innerHTML = html;
  box.classList.remove('hidden');
}


// 渲染器照旧把「全部行」写进 tbody，这里抓成 HTML 数组后只画当前页；
// 排序（表头点击）与翻页都走同一条路，所以不会再有「只显示前 300 行」的截断。
const PAGERS = {};
function pagerOf(sel) {
  return PAGERS[sel] || (PAGERS[sel] = { rows: [], page: 1, size: 100, onRow: null, total: 0, filter: '' });
}
function pagerCapture(sel = '#scTable', onRow) {
  const P = pagerOf(sel);
  if (onRow) P.onRow = onRow;
  // 存 {html, stage}：html 保留整行（事件委托 + 行内数据都不丢），stage 供「只看某一链位」筛选
  P.rows = $$(sel + ' tbody tr').map((tr) => ({
    html: tr.outerHTML,
    stage: (tr.dataset && tr.dataset.stage) || '',
  }));
  P.total = P.rows.length;
  P.page = 1;
  paintStageBar(sel);
  pagerPaint(sel);
}

/* 「只看某项标签」：按链位（原材料 / 生产 / 销售或服务）过滤，纯前端，不用重跑扫描 */
function pagerView(sel) {
  const P = pagerOf(sel);
  return P.filter ? P.rows.filter((r) => r.stage === P.filter) : P.rows;
}

function paintStageBar(sel = '#scTable') {
  const bar = $('#scStageBar');
  if (!bar || sel !== '#scTable') return;
  const P = pagerOf(sel);
  const counts = { '': P.rows.length, '原材料': 0, '生产': 0, '销售或服务': 0 };
  let tagged = 0;
  P.rows.forEach((r) => {
    if (r.stage in counts) { counts[r.stage] += 1; tagged += 1; }
  });
  if (!tagged) { bar.classList.add('hidden'); P.filter = ''; return; }
  $$('#scStageBar .stage-btn').forEach((b) => {
    const st = b.dataset.stage || '';
    const n = st ? (counts[st] || 0) : counts[''];
    b.querySelector('i').textContent = String(n);
    b.classList.toggle('active', st === P.filter);
    b.classList.toggle('empty', st !== '' && n === 0);
  });
  bar.classList.remove('hidden');
}
function pagerPaint(sel = '#scTable') {
  const P = pagerOf(sel);
  const shown = pagerView(sel);
  const total = shown.length;
  const size = P.size > 0 ? P.size : Math.max(total, 1);
  const pages = Math.max(1, Math.ceil(total / size));
  P.page = Math.min(Math.max(1, P.page), pages);
  const start = (P.page - 1) * size;
  const view = shown.slice(start, start + size).map((r) => (typeof r === 'string' ? r : r.html));
  $(sel + ' tbody').innerHTML = view.join('');
  if (sel !== '#scTable') return;
  const bar = $('#scPager');
  if (!bar) return;
  bar.classList.toggle('hidden', total === 0);
  bar.classList.toggle('multi', pages > 1);
  const scope = P.filter ? `（只看 ${P.filter}）` : '';
  $('#scPgInfo').textContent = total
    ? `共 ${total} 行${scope} · 显示第 ${start + 1}–${start + view.length} 行 · 第 ${P.page}/${pages} 页`
    : (P.filter ? `只看 ${P.filter}：0 行` : '无数据');
  $('#scPgFirst').disabled = P.page <= 1;
  $('#scPgPrev').disabled = P.page <= 1;
  $('#scPgNext').disabled = P.page >= pages;
  $('#scPgLast').disabled = P.page >= pages;
  $('#scPgJump').max = pages;
  const sizeSel = $('#scPgSize');
  if (sizeSel && +sizeSel.value !== P.size) sizeSel.value = String(P.size);
}

function pagerInit() {
  const tbody = $('#scTable tbody');
  if (tbody) {
    // 事件委托：翻页会重建 tbody，逐行 onclick 会丢，这里绑一次就够
    tbody.onclick = (e) => {
      const tr = e.target.closest('tr');
      if (!tr || !tr.dataset || !tr.dataset.code) return;
      const P = pagerOf('#scTable');
      if (P.onRow) P.onRow({ code: tr.dataset.code, name: tr.dataset.name });
      else selectCode(tr.dataset.code, tr.dataset.name);
    };
  }
  const go = (delta) => { const P = pagerOf('#scTable'); P.page += delta; pagerPaint(); };
  if ($('#scPgFirst')) {
    $('#scPgFirst').onclick = () => { pagerOf('#scTable').page = 1; pagerPaint(); };
    $('#scPgPrev').onclick = () => go(-1);
    $('#scPgNext').onclick = () => go(1);
    $('#scPgLast').onclick = () => { const P = pagerOf('#scTable'); P.page = 1e9; pagerPaint(); };
    $('#scPgSize').onchange = (e) => {
      const P = pagerOf('#scTable');
      P.size = +e.target.value || 0;
      P.page = 1;
      pagerPaint();
    };
    $('#scPgGo').onclick = () => {
      const P = pagerOf('#scTable');
      const n = +$('#scPgJump').value;
      if (n >= 1) { P.page = n; pagerPaint(); }
    };
    $('#scPgJump').onkeydown = (e) => { if (e.key === 'Enter') $('#scPgGo').click(); };
  }
  // 「只看某一链位」：全部 / 原材料 / 生产 / 销售或服务
  $$('#scStageBar .stage-btn').forEach((b) => {
    b.onclick = () => {
      const P = pagerOf('#scTable');
      P.filter = b.dataset.stage || '';
      P.page = 1;
      paintStageBar();
      pagerPaint();
    };
  });
}

function makeSortable(tableSel, rows, cols, onRow) {
  const table = $(tableSel);
  if (tableSel === '#scTable') updateChain(rows, cols);
  table.querySelectorAll('th').forEach((th, idx) => {
    th.onclick = () => {
      const key = cols[idx][0];
      const numeric = typeof rows[0]?.[key] === 'number';
      const sorted = [...rows].sort((a, b) => numeric ? (b[key] ?? -1e9) - (a[key] ?? -1e9)
        : String(a[key]).localeCompare(String(b[key])));
      table.querySelectorAll('th').forEach((x) => x.classList.remove('sorted-asc', 'sorted-desc'));
      th.classList.add('sorted-desc');
      table.querySelector('tbody').innerHTML = sorted.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
        cols.map(([k]) => {
          if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
          if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
          const c = ['total_return', 'cagr', 'sharpe', 'calmar', 'win_rate', 'range_ret', 'cur_days'].includes(k) ? cls(r[k]) : '';
          const val = r[k];
          if (typeof val === 'string') return `<td>${val}</td>`;
          return `<td class="${c}">${typeof val === 'number' && Number.isInteger(val) ? val : fmt(val)}</td>`;
        }).join('') + '</tr>').join('');
      table.querySelectorAll('tbody tr').forEach((tr) => tr.onclick = () => {
        if (onRow) { onRow({ code: tr.dataset.code, name: tr.dataset.name }); return; }
        $('#btCode').value = tr.dataset.code; switchTab('backtest'); runBacktest();
      });
      pagerCapture(tableSel, onRow);
    };
  });
  pagerCapture(tableSel, onRow);
}

/* ---------------- 峰谷极值频率排行 ---------------- */
async function runExtreme() {
  const btn = $('#runScanBtn');
  const pct = +$('#scExtPct').value;
  if (!(pct >= 0.5 && pct <= 50)) { toast('反转幅度需在 0.5%~50% 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = '';
  try {
    const d = await api('/api/extremes', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        swing_pct: pct, sort: $('#scExtSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollExtreme(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollExtreme(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/extremes/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderExtremeResult(s);
        toast(`统计完成：${s.results.length} 只成功，${s.failed_count} 只失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderExtremeResult(s) {
  const rows = s.results;
  const sum = (k) => rows.reduce((a, r) => a + (r[k] || 0), 0);
  const tot = sum('total');
  const pk = sum('peaks');
  const tr = sum('troughs');
  const avgYear = rows.length ? rows.reduce((a, r) => a + r.per_year, 0) / rows.length : 0;
  const top = rows[0];
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">反转阈值</div><div class="v">${s.swing_pct}%</div></div>
    <div class="metric"><div class="k">峰（上涨极大值）</div><div class="v up">${pk}</div></div>
    <div class="metric"><div class="k">谷（下跌极小值）</div><div class="v down">${tr}</div></div>
    <div class="metric"><div class="k">极值合计</div><div class="v">${tot}</div></div>
    <div class="metric"><div class="k">平均 次/年</div><div class="v">${avgYear.toFixed(1)}</div></div>
    <div class="metric big"><div class="k">区间</div><div class="v" style="font-size:13px">${s.start_date} ~ ${s.end_date}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['peaks', '峰次数'], ['troughs', '谷次数'], ['total', '极值合计'],
    ['freq_pct', '频率%'], ['per_year', '次/年'],
    ['avg_up_amp', '均峰幅%'], ['avg_down_amp', '均谷幅%'],
    ['avg_up_leg', '涨段天'], ['avg_down_leg', '跌段天'],
    ['avg_lag', '确认滞后'], ['range_ret', '区间涨跌%'], ['days', '交易日'],
  ];
  // 计数类整数不要显示成 44.00，非整数的均值保留 2 位
  const cell = (v) => (typeof v === 'number' && Number.isInteger(v) ? String(v) : fmt(v));
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (k === 'range_ret') return `<td class="${cls(r.range_ret)}">${fmt(r.range_ret)}</td>`;
      return `<td>${cell(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => openExtremes(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => openExtremes(r.code, r.name));
}

/* ---------------- 连涨连跌统计 ---------------- */
async function runStreak() {
  const btn = $('#runScanBtn');
  const rn = +$('#scStreakRecent').value;
  if (!(rn >= 5 && rn <= 500)) { toast('近期窗口需在 5~500 个交易日之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  try {
    const d = await api('/api/streak', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        recent_n: rn, sort: $('#scStreakSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollStreak(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollStreak(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/streak/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderStreakResult(s);
        toast(`统计完成：${s.results.length} 只成功，${s.failed_count} 只失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderStreakResult(s) {
  const rows = s.results;
  const avg = (k) => (rows.length ? rows.reduce((a, r) => a + (r[k] || 0), 0) / rows.length : 0);
  rows.forEach((r) => { r.recent_runs = r.recent_up_runs + r.recent_down_runs; });
  const upNow = rows.filter((r) => r.cur_days > 0).length;
  const dnNow = rows.filter((r) => r.cur_days < 0).length;
  const rn = rows.length ? rows[0].recent_n : s.recent_n;
  const days = rows.length ? rows[0].days : 0;
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">样本天数</div><div class="v">${days}</div></div>
    <div class="metric"><div class="k">平均连涨天</div><div class="v">${avg('avg_up_len').toFixed(2)}</div></div>
    <div class="metric"><div class="k">平均连跌天</div><div class="v">${avg('avg_down_len').toFixed(2)}</div></div>
    <div class="metric"><div class="k">上涨日占比</div><div class="v up">${avg('up_share').toFixed(1)}%</div></div>
    <div class="metric"><div class="k">当前连涨/连跌</div><div class="v">${upNow} / ${dnNow} 只</div></div>
    <div class="metric big"><div class="k">近期窗口</div><div class="v" style="font-size:13px">最近 ${rn} 个交易日（${rows.length ? rows[0].recent_start : '—'} 起）</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['up_runs', '连涨段'], ['down_runs', '连跌段'], ['runs', '合计段'],
    ['avg_up_len', '均涨天'], ['avg_down_len', '均跌天'],
    ['max_up_len', '最长涨'], ['max_down_len', '最长跌'],
    ['recent_runs', `近${rn}日段`], ['cur_days', '当前连续'],
    ['up_share', '涨日占比%'], ['range_ret', '区间涨跌%'], ['days', '交易日'],
  ];
  const cell = (v) => (typeof v === 'number' && Number.isInteger(v) ? String(v) : fmt(v));
  const cellCls = (k, v) => {
    if (k === 'cur_days') return v > 0 ? 'up' : v < 0 ? 'down' : '';
    if (k === 'range_ret') return cls(v);
    return '';
  };
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (k === 'cur_days') {
        const v = r.cur_days;
        const txt = v === 0 ? '平' : (v > 0 ? `+${v}` : `${v}`);
        return `<td class="${cellCls(k, v)}">${txt}</td>`;
      }
      return `<td class="${cellCls(k, r[k])}">${cell(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));

  // 明细：当前连击榜 / 最长记录 / 段长分布（列表排序看不出来的那部分）
  const cur = rows.filter((r) => r.cur_days !== 0)
    .sort((a, b) => Math.abs(b.cur_days) - Math.abs(a.cur_days)).slice(0, 8);
  const longUp = [...rows].filter((r) => r.max_up_len > 0)
    .sort((a, b) => b.max_up_len - a.max_up_len).slice(0, 3);
  const longDn = [...rows].filter((r) => r.max_down_len > 0)
    .sort((a, b) => b.max_down_len - a.max_down_len).slice(0, 3);
  const bucketSum = (dir) => ['1天', '2天', '3天', '4天', '5天+'].map((b) => {
    const c = rows.reduce((a, r) => {
      const it = (dir === 'up' ? r.dist_up : r.dist_down).find((x) => x.bucket === b);
      return a + (it ? it.count : 0);
    }, 0);
    const tot = rows.reduce((a, r) => a + (dir === 'up' ? r.up_runs : r.down_runs), 0);
    return `${b} ${c}次(${tot ? ((c / tot) * 100).toFixed(0) : 0}%)`;
  }).join(' · ');
  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>当前正在连续</b>（${cur.length ? '按天数排序' : '全部刚断'}）：
      ${cur.length ? cur.map((r) => `${r.code} ${r.name} ${r.cur_days > 0 ? '连涨' : '连跌'}${Math.abs(r.cur_days)}天 `
        + `<span class="${r.cur_gain > 0 ? 'up' : 'down'}">${r.cur_gain > 0 ? '+' : ''}${r.cur_gain}%</span>`
        + `（${r.cur ? r.cur.start_date : ''}起）`).join('；') : '—'}</div>
    <div style="margin-bottom:4px"><b>最长连涨</b>：${longUp.map((r) => `${r.name} ${r.max_up_len}天 ${r.max_up_gain}%（${r.max_up_when}）`).join('；') || '—'}</div>
    <div style="margin-bottom:4px"><b>最长连跌</b>：${longDn.map((r) => `${r.name} ${r.max_down_len}天 ${r.max_down_gain}%（${r.max_down_when}）`).join('；') || '—'}</div>
    <div><b>连涨段长分布</b>：${bucketSum('up')}</div>
    <div><b>连跌段长分布</b>：${bucketSum('down')}</div>`;
}

/* ---------------- 波动频率排行 ---------------- */
async function runVol() {
  const btn = $('#runScanBtn');
  const thr = +$('#scVolThr').value;
  if (!(thr >= 0.1 && thr <= 30)) { toast('波动阈值需在 0.1%~30% 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  try {
    const d = await api('/api/vol', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        thr, sort: $('#scVolSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollVol(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollVol(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/vol/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderVolResult(s);
        toast(`统计完成：${s.results.length} 只成功，${s.failed_count} 只失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderVolResult(s) {
  const rows = s.results;
  const avg = (k) => (rows.length ? rows.reduce((a, r) => a + (r[k] || 0), 0) / rows.length : 0);
  const days = rows.length ? rows[0].days : 0;
  const top = rows[0];
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">样本天数</div><div class="v">${days}</div></div>
    <div class="metric"><div class="k">波动阈值</div><div class="v">${s.thr}%</div></div>
    <div class="metric"><div class="k">平均波动频率</div><div class="v">${avg('freq_pct').toFixed(1)}%</div></div>
    <div class="metric"><div class="k">平均日均振幅</div><div class="v">${avg('amp_avg').toFixed(2)}%</div></div>
    <div class="metric"><div class="k">平均年化波动</div><div class="v">${avg('ann_vol').toFixed(1)}%</div></div>
    <div class="metric big"><div class="k">最频繁</div><div class="v" style="font-size:13px">${top ? `${top.name} ${top.freq_pct}%（${top.vol_days}/${top.days} 天）` : '—'}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['vol_days', '波动日'], ['freq_pct', `频率%(≥${s.thr}%)`],
    ['amp_avg', '日均振幅%'], ['atr_pct', 'ATR%'], ['ann_vol', '年化波动%'],
    ['amp_max', '最大振幅%'], ['amp_max_date', '最晃日'],
    ['big_up', '最大涨%'], ['big_down', '最大跌%'],
    ['range_ret', '区间涨跌%'],
  ];
  const cell = (v) => (typeof v === 'string' ? v
    : (typeof v === 'number' && Number.isInteger(v) ? String(v) : fmt(v)));
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (k === 'range_ret') return `<td class="${cls(r.range_ret)}">${fmt(r.range_ret)}</td>`;
      if (k === 'big_up') return `<td class="up">${fmt(r.big_up)}</td>`;
      if (k === 'big_down') return `<td class="down">${fmt(r.big_down)}</td>`;
      return `<td>${cell(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));

  // 频率 vs 幅度：最频繁的 5 只和振幅最大的 5 只往往不是同一批，分开列便于识别
  const byAmp = [...rows].sort((a, b) => b.amp_avg - a.amp_avg).slice(0, 5);
  const byFreq = rows.slice(0, 5);
  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>频率最高</b>：${byFreq.map((r) => `${r.name} ${r.freq_pct}%（日均振幅 ${r.amp_avg}%）`).join('；') || '—'}</div>
    <div><b>振幅最大</b>：${byAmp.map((r) => `${r.name} 日均 ${r.amp_avg}%（频率 ${r.freq_pct}%）`).join('；') || '—'}</div>`;
}

/* ---------------- 波段收益排行 ---------------- */
async function runProfit() {
  const btn = $('#runScanBtn');
  const pct = +$('#scProfitPct').value;
  const cost = +$('#scProfitCost').value;
  if (!(pct >= 0.5 && pct <= 50)) { toast('反转幅度需在 0.5%~50% 之间'); return; }
  if (!(cost >= 0 && cost <= 3)) { toast('双边成本需在 0%~3% 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  try {
    const d = await api('/api/profit', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        pct, cost, sort: $('#scProfitSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollProfit(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollProfit(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/profit/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderProfitResult(s);
        toast(`统计完成：${s.results.length} 只成功，${s.failed_count} 只失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderProfitResult(s) {
  const rows = s.results;
  rows.forEach((r) => { r.ideal_mult = +(r.ideal_ret / 100 + 1).toFixed(1); });
  const avg = (k) => {
    const v = rows.map((r) => r[k]).filter((x) => x !== null && x !== undefined);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : 0;
  };
  const top = rows[0];
  const beat = rows.filter((r) => r.edge > 0).length;
  const neg = rows.filter((r) => r.real_ret < 0).length;
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">反转阈值 / 成本</div><div class="v" style="font-size:15px">${s.pct}% / ${s.cost}%</div></div>
    <div class="metric"><div class="k">平均可实现</div><div class="v ${cls(avg('real_ret'))}">${fmt(avg('real_ret'))}%</div></div>
    <div class="metric"><div class="k">平均完美上界</div><div class="v">×${fmt(avg('ideal_mult'), 0)}</div></div>
    <div class="metric"><div class="k">平均买入持有</div><div class="v ${cls(avg('hold_ret'))}">${fmt(avg('hold_ret'))}%</div></div>
    <div class="metric"><div class="k">跑赢持有</div><div class="v">${beat} / ${rows.length} 只</div></div>
    <div class="metric big"><div class="k">最好一只</div><div class="v" style="font-size:13px">${top ? `${top.name} 可实现 ${top.real_ret}%` : '—'}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['legs', '上涨段'], ['avg_leg', '均段幅%'],
    ['ideal_mult', '完美上界×'], ['real_ret', '可实现%'],
    ['trades', '交易笔数'], ['avg_trade', '单笔均净%'], ['win_rate', '胜率%'],
    ['avg_hold', '均持天'],
    ['hold_ret', '买入持有%'], ['edge', '超额%'],
  ];
  const cell = (v) => (typeof v === 'string' ? v
    : (typeof v === 'number' && Number.isInteger(v) ? String(v) : fmt(v)));
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') {
        const flag = r.open_pos ? '<span class="muted" title="区间末仍持仓，未卖出">*</span>' : '';
        return `<td>${nameWithInd(r)}${flag}</td>`;
      }
      if (['real_ret', 'edge', 'hold_ret'].includes(k)) {
        return `<td class="${cls(r[k])}">${fmt(r[k])}</td>`;
      }
      if (k === 'ideal_mult') return `<td class="muted">×${fmt(r[k], 1)}</td>`;
      return `<td>${cell(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));

  const openCnt = rows.filter((r) => r.open_pos).length;
  const zero = rows.filter((r) => (r.trades || 0) === 0).length;
  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>「完美上界」列是做梦值</b>：它假设你在每个谷当天买入、每个峰当天卖出，
      平均做到 ×${fmt(avg('ideal_mult'), 0)}；而按「反弹 p% 确认才买、回落 p% 确认才卖」只能做到
      ${fmt(avg('real_ret'))}%（平均持有 ${fmt(avg('hold_ret'))}%）。<b>这两列不要横向比大小</b>，
      它只用来量"事后诸葛亮"能值多少。</div>
    <div><b>可实现为负</b>：${neg} 只——p% 追踪在震荡市里会被反复打脸；
      <b>跑赢买入持有</b>：${beat}/${rows.length} 只。未平仓 ${openCnt} 只（名称带 *，按末收盘计浮盈），
      区间内一次完整回合都没走完的 ${zero} 只。</div>`;
}

/* ---------------- 跌幅排行（跌最惨）+ 排除后剩余 ---------------- */
let lastLossJob = null;
let lastLossRows = [];
let lastLossFiltered = 0;

async function runLoss() {
  const btn = $('#runScanBtn');
  const drop = +$('#scLossDrop').value || 0;
  if (!(drop >= 0 && drop <= 95)) { toast('跌幅门槛需在 0%~95% 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  try {
    const d = await api('/api/loss', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        min_drop: drop, sort: $('#scLossSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    lastLossJob = d.job_id;
    pollLoss(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollLoss(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/loss/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderLossResult(s);
        toast(`统计完成：${s.results.length} 只上榜，${s.failed_count} 只取数失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderLossResult(s) {
  const rows = s.results;
  lastLossRows = rows;
  lastLossFiltered = s.filtered_out || 0;
  const avg = (k) => (rows.length ? rows.reduce((a, r) => a + (r[k] || 0), 0) / rows.length : 0);
  const top = rows[0];
  const negRet = rows.filter((r) => r.ret < 0).length;
  const worseDd = rows.filter((r) => r.max_dd < r.ret - 5).length; // 回撤明显比首尾更惨
  const still = rows.filter((r) => r.cur_dd <= -20).length;
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">上榜标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">跌幅门槛</div><div class="v">${s.min_drop ? '≥' + s.min_drop + '%' : '不过滤'}</div></div>
    <div class="metric"><div class="k">平均区间涨跌</div><div class="v ${cls(avg('ret'))}">${fmt(avg('ret'))}%</div></div>
    <div class="metric"><div class="k">平均最大回撤</div><div class="v ${cls(avg('max_dd'))}">${fmt(avg('max_dd'))}%</div></div>
    <div class="metric"><div class="k">首尾还亏着</div><div class="v">${negRet} 只</div></div>
    <div class="metric"><div class="k">回撤比首尾更惨</div><div class="v">${worseDd} 只</div></div>
    <div class="metric big"><div class="k">最惨一只</div><div class="v" style="font-size:13px">${top ? `${top.name} ${top.ret}%（回撤 ${top.max_dd}%）` : '—'}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['ret', '区间跌幅%'], ['max_dd', '最大回撤%'],
    ['cur_dd', '现距高点%'], ['worst_day', '最惨单日%'],
    ['worst_week5', '最惨一周%'], ['max_consec_down', '最长连跌'],
    ['consec_down_chg', '连跌跌幅%'], ['down_ratio', '下跌日占比%'],
    ['dd_days', '回撤天数'],
  ];
  const tip = (r, k) => {
    const m = { max_dd: `${r.dd_peak_date} → ${r.dd_trough_date}`,
      worst_day: r.worst_day_date, worst_week5: r.worst_week5_date,
      ret: `${r.start} → ${r.end}`, cur_dd: `区间最高 ${r.high}（${r.high_date}）` };
    return m[k] ? ` title="${m[k]}"` : '';
  };
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (['ret', 'max_dd', 'cur_dd', 'worst_day', 'worst_week5', 'consec_down_chg'].includes(k)) {
        return `<td class="${cls(r[k])}"${tip(r, k)}>${fmt(r[k])}</td>`;
      }
      if (k === 'max_consec_down' || k === 'dd_days') return `<td>${r[k]}</td>`;
      return `<td>${fmt(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));

  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>两个跌幅别混着看</b>：区间跌幅是首尾两点（跟你账户对得上），
      最大回撤是中途最痛那一刀——有 ${worseDd} 只回撤比首尾跌幅深 5 个点以上，说明它中途被砸得更狠、
      后来又爬回来一部分；只是首尾没亏，不代表没被折磨过。</div>
    <div><b>现在还在坑里</b>（现距区间高点 ≤ −20%）：${still} 只。榜上有 ${s.filtered_out || 0}
      只因未达门槛被筛掉，${s.failed_count || 0} 只取数失败（不计入）。悬停「区间/回撤/单日/5日」列可看具体日期。</div>`;

  // 排除前者：把榜上的剔掉，剩下的落盘成「排除后剩余」股票池，任意模式都能接着用
  const total = rows.length + (s.filtered_out || 0);
  const nBox = $('#scExcludeN');
  if (nBox.value === '0' || +nBox.value > rows.length) nBox.value = rows.length;
  $('#scExcludeHint').textContent = rows.length
    ? `剩余 ${total - rows.length} 只（本轮有效 ${total} 只 − 榜上 ${rows.length} 只）`
    : '';
  if (rows.length && total > rows.length) {
    $('#scActionBar').style.display = '';
    $('#scExcludeBtn').disabled = false;
  } else {
    $('#scActionBar').style.display = rows.length ? '' : 'none';
    $('#scExcludeBtn').disabled = true;
    if (rows.length) $('#scExcludeHint').textContent = '这一池的票全在榜上，没有剩余可继续——把「只看跌幅 ≥ x%」设个门槛再跑';
  }
}

/* ---------------- 近高点 / 远离底部 ---------------- */
async function runNear() {
  const btn = $('#runScanBtn');
  const rise = +$('#scNearRise').value || 0;
  const dd = +$('#scNearDd').value || 0;
  if (!(rise >= 0 && rise <= 500)) { toast('距低点涨幅需在 0~500% 之间'); return; }
  if (!(dd >= 0 && dd <= 95)) { toast('距高点跌幅需在 0~95% 之间'); return; }
  if (!rise && !dd) { toast('两条门槛都给 0 等于不过滤，至少填一条'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  try {
    const d = await api('/api/nearhigh', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        up_pct: rise, down_pct: dd, sort: $('#scNearSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollNear(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollNear(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/nearhigh/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderNear(s);
        toast(`统计完成：${s.results.length} 只入选（${s.filtered_out} 只没同时满足任一条）`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderNear(s) {
  const rows = s.results || [];
  const up = s.up_pct, dn = s.down_pct;
  const nearHigh = rows.filter((r) => dn > 0 && r.dd <= dn).length;
  const offLow = rows.filter((r) => up > 0 && r.rise >= up).length;
  const onlyHigh = rows.filter((r) => dn > 0 && r.dd <= dn && !(up > 0 && r.rise >= up)).length;
  const onlyLow = rows.filter((r) => up > 0 && r.rise >= up && !(dn > 0 && r.dd <= dn)).length;
  const both = rows.length - onlyHigh - onlyLow;
  const avg = (k) => (rows.length ? rows.reduce((a, r) => a + (r[k] || 0), 0) / rows.length : 0);
  const newHigh = rows.filter((r) => r.dd <= 0.005).length;
  const top = rows[0];
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">入选标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">门槛</div><div class="v" style="font-size:13px">dd ≤ ${dn}% 或 rise ≥ ${up}%</div></div>
    <div class="metric"><div class="k">贴上沿（dd）</div><div class="v">${nearHigh} 只</div></div>
    <div class="metric"><div class="k">离底（rise）</div><div class="v">${offLow} 只</div></div>
    <div class="metric"><div class="k">两条都中（窄区间）</div><div class="v">${both} 只</div></div>
    <div class="metric"><div class="k">末日即区间最高</div><div class="v">${newHigh} 只</div></div>
    <div class="metric"><div class="k">平均区间位置</div><div class="v">${fmt(avg('pos'))}%</div></div>
    <div class="metric big"><div class="k">排第一</div><div class="v" style="font-size:13px">${top ? `${top.name}（dd ${top.dd}% / rise ${top.rise}% / 位置 ${top.pos}%）` : '—'}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['dd', '距高点跌幅%'], ['rise', '距低点涨幅%'], ['pos', '区间位置%'],
    ['ret', '区间涨跌%'], ['high', '区间最高'], ['low', '区间最低'],
    ['days_since_high', '距高点天数'], ['days_since_low', '距低点天数'],
  ];
  const tip = (r, k) => {
    const m = { high: r.high_date, low: r.low_date, dd: `区间最高 ${r.high}（${r.high_date}）`,
      rise: `区间最低 ${r.low}（${r.low_date}）`, ret: `${r.start} → ${r.end}`,
      pos: `位置 =（末 − 低）÷（高 − 低）；0 = 趴在最低，100 = 站在最高` };
    return m[k] ? ` title="${m[k]}"` : '';
  };
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) => `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const cell = (r, k) => {
    if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
    if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
    if (k === 'days_since_high' || k === 'days_since_low') return `<td>${r[k]}</td>`;
    if (k === 'dd') return `<td class="${r.dd <= 5 ? 'up' : ''}"${tip(r, k)}>${fmt(r.dd)}</td>`;
    if (k === 'rise') return `<td class="${r.rise >= 0 ? 'up' : 'down'}"${tip(r, k)}>${fmt(r.rise)}</td>`;
    if (k === 'pos' || k === 'ret') return `<td class="${cls(r[k])}"${tip(r, k)}>${fmt(r[k])}</td>`;
    return `<td${tip(r, k)}>${fmt(r[k])}</td>`;
  };
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => cell(r, k)).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));

  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>两条门槛是「或」</b>：只贴新高 ${onlyHigh} 只（dd ≤ ${dn}%，但距低点涨幅不到 ${up}%）、
      只离底 ${onlyLow} 只（rise ≥ ${up}%，但距高点还跌着超过 ${dn}%）、两条都中 ${both} 只（区间很窄，高点和低点离得近，位置% 才分得清）。</div>
    <div><b>只看 rise 会骗人</b>：从地板反弹 50% 的票，可能仍比区间高点低 70% —— 位置% 12% 就是这种「半山腰」。
      想只留贴着新高的，把「距低点涨幅 ≥ x%」填 0，只看 dd；想只留从底部起来的，把 dd 填 0。
      全部用收盘价算，与回测 / 跌幅排行同源；悬停「距高点 / 距低点 / 区间最高」可看极值日期。
      ${s.filtered_out || 0} 只没满足任一条被筛掉，${s.failed_count || 0} 只取数失败（不计入）。</div>`;
}

/* ---------------- 波段腿排行（涨够 x% / 跌够 y%） ---------------- */
let lastLegsJob = null;

async function runLegs() {
  const btn = $('#runScanBtn');
  const x = +$('#scLegsX').value, y = +$('#scLegsY').value, z = +$('#scLegsZ').value;
  if (!(x > 0 && x <= 500)) { toast('「涨够 x%」需在 0.1%~500% 之间'); return; }
  if (!(y > 0 && y <= 500)) { toast('「跌够 y%」需在 0.1%~500% 之间'); return; }
  if (!(z > 0 && z <= 90)) { toast('「合并阈值 z%」需在 0.1%~90% 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  try {
    const d = await api('/api/legs', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        x, y, z, sort: $('#scLegsSort').value, adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    lastLegsJob = d.job_id;
    pollLegs(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollLegs(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/legs/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderLegs(s);
        toast(`统计完成：${s.results.length} 只上榜，${s.filtered_out || 0} 只无达标段，${s.failed_count} 只取数失败`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderLegs(s) {
  const rows = s.results || [];
  rows.forEach((r) => { r.cur_ret = r.cur ? r.cur.ret : 0; });
  const sum = (k) => rows.reduce((a, r) => a + (r[k] || 0), 0);
  const avg = (k) => (rows.length ? sum(k) / rows.length : 0);
  const top = rows[0];
  const lagAvg = avg('avg_lag');
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">上榜标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">达标涨段（≥${s.x}%）</div><div class="v">${sum('up_hit')} 次</div></div>
    <div class="metric"><div class="k">达标跌段（≥${s.y}%）</div><div class="v">${sum('down_hit')} 次</div></div>
    <div class="metric"><div class="k">平均每只合计</div><div class="v">${fmt(avg('hit_total'), 2)} 次</div></div>
    <div class="metric"><div class="k">合并阈值 z</div><div class="v">&lt;${s.z}% 的小反复已并入上一段</div></div>
    <div class="metric"><div class="k">平均确认滞后</div><div class="v">${fmt(lagAvg, 1)} 天</div></div>
    <div class="metric big"><div class="k">段数最多一只</div><div class="v" style="font-size:13px">${top ? `${top.name} ${top.hit_total} 次（涨 ${top.up_hit} / 跌 ${top.down_hit}）` : '—'}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  const cols = [
    ['code', '代码'], ['name', '名称'], ['last', '最新价'],
    ['up_hit', `达标涨次数`], ['down_hit', '达标跌次数'], ['hit_total', '合计'],
    ['max_up', '最大涨段%'], ['max_down', '最大跌段%'],
    ['avg_up', '涨段均值%'], ['avg_down', '跌段均值%'],
    ['range_ret', '区间涨跌%'], ['cur_ret', '当前段%'], ['legs', '总段数'],
  ];
  const tip = (r, k) => {
    const m = {
      max_up: (r.top_up || []).map((l) => `${l.from}→${l.to} ${l.ret > 0 ? '+' : ''}${l.ret}%（${l.days}天）`).slice(0, 3).join('；'),
      avg_up: (r.top_up || []).map((l) => `${l.from}→${l.to} ${l.ret > 0 ? '+' : ''}${l.ret}%`).slice(0, 3).join('；'),
      max_down: (r.top_down || []).map((l) => `${l.from}→${l.to} ${l.ret}%（${l.days}天）`).slice(0, 3).join('；'),
      avg_down: (r.top_down || []).map((l) => `${l.from}→${l.to} ${l.ret}%`).slice(0, 3).join('；'),
      cur_ret: r.cur ? `从 ${r.cur.from_date}（${r.cur.from_px}）起 ${r.cur.dir}，${r.cur.days} 个交易日（未完成，不计入次数）` : '',
      legs: `${r.up_legs || 0} 段涨 / ${r.down_legs || 0} 段跌；平均确认滞后 ${fmt(r.avg_lag, 1)} 天`,
      range_ret: `${r.start} → ${r.end}`,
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
      if (k === 'up_hit' || k === 'down_hit') return `<td><b>${r[k]}</b></td>`;
      if (k === 'hit_total') return `<td><b>${r[k]}</b></td>`;
      if (k === 'legs') return `<td${tip(r, k)}>${r[k]}</td>`;
      if (['max_up', 'max_down', 'avg_up', 'avg_down', 'range_ret', 'cur_ret'].includes(k)) {
        return `<td class="${cls(r[k])}"${tip(r, k)}>${fmt(r[k])}</td>`;
      }
      return `<td>${fmt(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));

  const more = rows.filter((r) => r.up_hit > r.down_hit).length;
  const less = rows.filter((r) => r.down_hit > r.up_hit).length;
  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>切段口径</b>：从上一个拐点回抽（或反弹）不到 ${s.z}% 的小反复，直接并进上一段 —— 你说的
      「0 → +5% → +4% → +6%」在这里就是 <b>一次涨到 +6%</b>，不是三次。判据是<b>相对上一个拐点的百分比</b>，
      所以 10 元的票和 1000 元的票同一把尺子。</div>
    <div style="margin-bottom:4px"><b>只数已确认的段</b>：最后一段还差 ${s.z}% 的反转才成立，所以单列「当前段%（未完成）」，
      不进次数。想让它进榜就把 z 调小，或者把「结束」往后挪几天。</div>
    <div style="margin-bottom:4px"><b>达标涨 &gt; 达标跌</b> 的 ${more} 只：涨得比跌得利索，波段上更适合「拿着等一根大阳」；
      <b>达标跌 &gt; 达标涨</b> 的 ${less} 只：砸得比拉得狠，适合「跌够 y% 再捡」。数字一样不代表节奏一样 ——
      看「涨段均值 / 跌段均值」谁大，就知道它是慢牛还是快熊。</div>
    <div><b>另一个诚实的口径</b>：拐点要等反转 ${s.z}% 才确认，平均滞后 ${fmt(lagAvg, 1)} 个交易日，
      所以「最大涨段」这类极值幅度是<b>事后复盘</b>才能写下的数，不是能实时抓到的信号；
      要可执行版本请看「波段收益排行」的「确认交易」。本次 ${s.filtered_out || 0} 只没有一段达标（或样本不足）被筛掉，
      ${s.failed_count || 0} 只取数失败（不计入）。</div>`;
  $('#scActionBar').style.display = 'none';   // 这个模式一行一票、没有「排除前者」语义
}

$('#scExcludeN').oninput = () => {
  const rows = lastLossRows;
  const n = +$('#scExcludeN').value || 0;
  const total = rows.length + (lastLossFiltered || 0);
  $('#scExcludeHint').textContent = `剩余 ${total - Math.min(n, rows.length)} 只（本轮有效 ${total} 只 − 排除 ${Math.min(n, rows.length)} 只）`;
  $('#scExcludeBtn').disabled = !(rows.length && total > Math.min(n, rows.length));
};

$('#scExcludeBtn').onclick = async () => {
  if (!lastLossJob) { toast('先跑一次跌幅排行'); return; }
  const btn = $('#scExcludeBtn');
  btn.disabled = true;
  try {
    const r = await api('/api/pools/remainder', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'loss', id: lastLossJob, top_n: +$('#scExcludeN').value || 0 }),
    });
    if (r.error) { toast(r.error); return; }
    await loadPools();
    $('#scSource').value = 'pool:remainder';
    $('#scSource').dispatchEvent(new Event('change', { bubbles: true }));
    toast(`已排除 ${r.excluded} 只，剩余 ${r.remain} 只存为「排除后剩余」股票池；换个模式点开始即可`, 5200);
  } catch (e) {
    toast('排除失败：' + e.message);
  } finally {
    btn.disabled = false;
  }
};

async function loadPools() {
  try {
    const d = await api('/api/pools');
    const sel = $('#scSource');
    $$('#scSource option[data-pool]').forEach((o) => o.remove());
    const cur = sel.value;
    (d.items || []).forEach((p) => {
      const o = document.createElement('option');
      o.value = 'pool:' + p.key;
      o.dataset.pool = p.key;
      o.textContent = `${p.name}（${p.count} 只）`;
      o.title = p.note || '';
      sel.appendChild(o);
    });
    if (cur) sel.value = cur;
  } catch (e) { console.warn(e); }
}

/* 自绘渲染的表格排序（对象字段按 .value 比），点击表头复用同一个渲染函数 */
function sortableSub(tableSel, rows, cols, draw) {
  const table = $(tableSel);
  const val = (v) => (v && typeof v === 'object' ? v.value : v);
  table.querySelectorAll('th').forEach((th, idx) => {
    th.onclick = () => {
      const key = cols[idx][0];
      const numeric = rows.length > 0 && typeof val(rows[0][key]) === 'number';
      const sorted = [...rows].sort((a, b) => (numeric
        ? (val(b[key]) ?? -1e9) - (val(a[key]) ?? -1e9)
        : String(a[key] ?? '').localeCompare(String(b[key] ?? ''))));
      draw(sorted);
      if (tableSel === '#scTable') pagerCapture('#scTable');
    };
  });
  if (tableSel === '#scTable') pagerCapture('#scTable');
}

/* ---------------- 节假日涨跌 ---------------- */
async function runHoliday() {
  const btn = $('#runScanBtn');
  const pre = +$('#scHolidayPre').value || 5;
  const post = +$('#scHolidayPost').value || 5;
  if (!(pre >= 1 && pre <= 30) || !(post >= 1 && post <= 30)) { toast('节前/节后天数需在 1~30 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none'; $('#scSubCard').style.display = 'none'; $('#scYearCard').style.display = 'none';
  try {
    const d = await api('/api/holiday', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        pre_n: pre, post_n: post, adjust,
        include_foreign: $('#scHolidayForeign') ? $('#scHolidayForeign').checked : true,
        markets: $('#scHolidayFxMarkets')
          ? ({ all: ['美', '英', '德', '法'], us: ['美'], eu: ['英', '德', '法'] })[$('#scHolidayFxMarkets').value] || null
          : null,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollHoliday(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollHoliday(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/holiday/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderHolidayResult(s);
        toast(`统计完成：${s.per_stock.length} 只，覆盖 ${s.agg.length} 个节假日`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderHolidayResult(s) {
  renderHolidayLike(s, 'mixed');
}

/* ---- 外盘节假日 ---- */
async function runForeign() {
  const btn = $('#runScanBtn');
  const pre = +$('#scHolidayPre').value || 5;
  const post = +$('#scHolidayPost').value || 5;
  if (!(pre >= 1 && pre <= 30) || !(post >= 1 && post <= 30)) { toast('节前/节后天数需在 1~30 之间'); return; }
  const markets = $$('.scFm').filter((x) => x.checked).map((x) => x.value);
  if (!markets.length) { toast('至少选一个对照市场'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  $('#scSubCard').style.display = 'none'; $('#scSubCard2').style.display = 'none'; $('#scYearCard').style.display = 'none';
  try {
    const d = await api('/api/foreign', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        pre_n: pre, post_n: post, adjust, markets,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollForeign(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollForeign(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/foreign/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderHolidayLike(s, 'fx');
        toast(`统计完成：${s.per_stock.length} 只，覆盖 ${s.agg.length} 个外盘假日`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

/* ---- 节假日 ±x% 命中排行 ---- */
async function runHits() {
  const btn = $('#runScanBtn');
  const pre = +$('#scHolidayPre').value || 5;
  const post = +$('#scHolidayPost').value || 5;
  const up = +$('#scHitUp').value || 3;
  const down = +$('#scHitDown').value || 3;
  if (!(pre >= 1 && pre <= 30) || !(post >= 1 && post <= 30)) { toast('节前/节后天数需在 1~30 之间'); return; }
  if (!(up > 0 && up <= 50) || !(down > 0 && down <= 50)) { toast('涨跌幅阈值需在 0.1~50 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  $('#scSubCard').style.display = 'none'; $('#scSubCard2').style.display = 'none'; $('#scYearCard').style.display = 'none';
  try {
    const d = await api('/api/holiday_hits', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        pre_n: pre, post_n: post, up_pct: up, down_pct: down,
        sort: $('#scHitSort').value, adjust,
        include_foreign: $('#scHolidayForeign') ? $('#scHolidayForeign').checked : false,
        markets: $('#scHolidayFxMarkets')
          ? ({ all: ['美', '英', '德', '法'], us: ['美'], eu: ['英', '德', '法'] })[$('#scHolidayFxMarkets').value] || null
          : null,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollHits(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollHits(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/holiday_hits/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderHits(s);
        toast(`统计完成：${s.rows.length} 只，覆盖 ${s.event_count} 个节假日事件`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderHits(s) {
  const rows = s.rows || [];
  const ov = s.overview || {};
  const up = s.up_pct, down = s.down_pct;
  RANK_STATE.overall = []; RANK_STATE.agg = [];
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">节假日事件</div><div class="v">${s.event_count || 0}</div></div>
    <div class="metric"><div class="k">票 × 节样本</div><div class="v">${s.samples || 0}</div></div>
    <div class="metric"><div class="k">阈值</div><div class="v" style="font-size:15px">+${up}% / −${down}%</div></div>
    <div class="metric"><div class="k">上涨命中（合计）</div><div class="v up">${ov.up_hits || 0}</div></div>
    <div class="metric"><div class="k">下跌命中（合计）</div><div class="v down">${ov.down_hits || 0}</div></div>
    <div class="metric"><div class="k">命中率中位数</div><div class="v">${fmt(ov.med_freq)}%</div></div>`;
  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';
  $('#scExtra').innerHTML = `<div style="margin-bottom:4px"><b>怎么读</b>：一个「节假日事件」= 一只票在一个节上的那段跨节涨跌（节前 ${s.pre_n} 日起点 → 节后 ${s.post_n} 日终点），和「节假日涨跌」表的数字完全同源。
    <b>次数</b>告诉你它到底动不动，<b>频率</b>要跟<b>参与节数</b>一起看——只参与 2 个节的票，频率 100% 也可能只是 2 中 2。</div>
    <div><b>国内 / 外盘</b>分开数：勾了「含外盘假日」时，外盘休市那几天 A 股照常开门，也会被算成一个事件（类型列在明细里能分辨）。样本不足 2 个节的票只给数不给结论。排序可用左侧下拉换。</div>`;

  const cols = [
    ['#', '名次'], ['code', '代码'], ['name', '名称'], ['n', '参与节数'],
    ['up_hits', `涨≥+${up}%`], ['up_freq', '涨频率%'],
    ['down_hits', `跌≤−${down}%`], ['down_freq', '跌频率%'],
    ['total_hits', '命中合计'], ['total_freq', '命中率%'], ['cross_avg', '平均跨节%'],
    ['max_ret', '最强单节'], ['min_ret', '最弱单节'], ['split', '国内 / 外盘'],
  ];
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) => `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const cell = (r, k) => {
    if (k === '#') return r.__i;
    if (k === 'code') return `<span class="muted">${r.code}</span>`;
    if (k === 'name') return nameWithInd(r, true);
    if (k === 'n') return r.n;
    if (k === 'up_hits') return `<b class="up">${r.up_hits}</b>`;
    if (k === 'down_hits') return `<b class="down">${r.down_hits}</b>`;
    if (k === 'up_freq' || k === 'down_freq' || k === 'total_freq') return fmt(r[k]);
    if (k === 'total_hits') return `${r.total_hits} / ${r.n}`;
    if (k === 'cross_avg') return `<span class="${cls(r.cross_avg)}">${fmt(r.cross_avg)}</span>`;
    if (k === 'max_ret') return `<span class="up">${fmt(r.max_ret)}</span><div class="muted small">${r.max_label}</div>`;
    if (k === 'min_ret') return `<span class="down">${fmt(r.min_ret)}</span><div class="muted small">${r.min_label}</div>`;
    if (k === 'split') return `<span class="muted small">涨 ${r.up_dom}/${r.up_fx} · 跌 ${r.down_dom}/${r.down_fx}</span>`;
    return r[k];
  };
  const draw = (list) => {
    $('#scTable tbody').innerHTML = list.map((r, i) => {
      const x = { ...r, __i: i + 1 };
      return `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}" style="cursor:pointer">`
        + cols.map(([k]) => `<td>${cell(x, k)}</td>`).join('')
        + '</tr>';
    }).join('');
    $$('#scTable tbody tr').forEach((tr) => { tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name); });
  };
  draw(rows);
  sortableSub('#scTable', rows, cols, draw);
  $('#scResultHead').innerHTML = `节假日 ±x% 命中排行 <span class="muted">（点表头排序，点行载入行情；阈值 +${up}% / −${down}%）</span>`;
}

/* ---- 节假日敏感度排行（敏感度 / 胜率 / 市值） ---- */
async function runSens() {
  const btn = $('#runScanBtn');
  const pre = +$('#scHolidayPre').value || 5;
  const post = +$('#scHolidayPost').value || 5;
  const up = +$('#scSensUp').value || 3;
  const down = +$('#scSensDown').value || 3;
  const minN = +$('#scSensMin').value || 5;
  if (!(pre >= 1 && pre <= 30) || !(post >= 1 && post <= 30)) { toast('节前/节后天数需在 1~30 之间'); return; }
  if (!(up > 0 && up <= 50) || !(down > 0 && down <= 50)) { toast('涨跌幅阈值需在 0.1~50 之间'); return; }
  if (!(minN >= 1 && minN <= 60)) { toast('最少参与节数需在 1~60 之间'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  $('#scSubCard').style.display = 'none'; $('#scSubCard2').style.display = 'none'; $('#scYearCard').style.display = 'none';
  try {
    const d = await api('/api/holiday_sens', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        start: $('#scStart').value, end: $('#scEnd').value,
        pre_n: pre, post_n: post, up_pct: up, down_pct: down, min_n: minN,
        sort: $('#scSensSort').value, adjust,
        include_foreign: $('#scHolidayForeign') ? $('#scHolidayForeign').checked : false,
        markets: $('#scHolidayFxMarkets')
          ? ({ all: ['美', '英', '德', '法'], us: ['美'], eu: ['英', '德', '法'] })[$('#scHolidayFxMarkets').value] || null
          : null,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    pollSens(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollSens(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/holiday_sens/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 首次较慢');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderSens(s);
        toast(`统计完成：${s.rows.length} 只入选（${s.skipped || 0} 只因节数不足被筛掉）`);
      }
    } catch (e) { console.warn(e); }
  }, 1500);
}

function renderSens(s) {
  const rows = s.rows || [];
  const ov = s.overview || {};
  const up = s.up_pct, down = s.down_pct, minN = s.min_n;
  RANK_STATE.overall = []; RANK_STATE.agg = []; RANK_STATE.title = '节假日';
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">入选标的</div><div class="v">${rows.length}</div></div>
    <div class="metric"><div class="k">节假日事件</div><div class="v">${s.event_count || 0}</div></div>
    <div class="metric"><div class="k">票 × 节样本</div><div class="v">${s.samples || 0}</div></div>
    <div class="metric"><div class="k">阈值 / 最少节数</div><div class="v" style="font-size:14px">+${up}% / −${down}% · 最少 ${minN} 节</div></div>
    <div class="metric"><div class="k">敏感度中位（|跨节|%）</div><div class="v">${fmt(ov.med_sens)}</div></div>
    <div class="metric"><div class="k">胜率中位</div><div class="v">${fmt(ov.med_win)}%</div></div>
    <div class="metric"><div class="k">入选总市值（亿）</div><div class="v">${fmt(ov.mcap_sum, 0)}</div></div>`;
  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';
  $('#scExtra').innerHTML = `<div style="margin-bottom:4px"><b>怎么读</b>：<b>敏感度</b>= 平均 |跨节涨跌|%（不分方向，节前 ${s.pre_n} 日 → 节后 ${s.post_n} 日，和「节假日涨跌」同源）；<b>首日敏感度</b>= 平均 |节后首日跳空|%，衡量"假期消息一次性定价"那一下有多狠。
    <b>胜率</b>= 跨节为正的比例，回答方向偏不偏；<b>涨/跌命中</b>= 跨节 ≥ +${up}% / ≤ −${down}% 的次数。</div>
    <div>三条必须一起看：敏感度高 + 胜率≈50% → 只是波动大，方向靠赌；命中率高 + 敏感度低 → 每次都动，但动的那点钱可能不够手续费；市值是尺子不是理由——小市值更容易被节假日情绪拉动，也更容易在缺流动性时被砸。
    参与节数 &lt; ${minN} 的股票直接不进榜（${s.skipped || 0} 只被筛掉）：2 个节的平均绝对涨幅能轻易排第一，那是噪声。总市值取自全市场快照，取不到就留空、不猜。</div>`;

  const cols = [
    ['#', '名次'], ['code', '代码'], ['name', '名称'], ['mcap', '总市值亿'],
    ['n', '节数'], ['sens', '敏感度%'], ['sens_gap', '首日%'],
    ['win', '胜率%'], ['hits', '涨/跌命中'], ['hit_freq', '命中率%'],
    ['avg', '平均%'], ['max_ret', '最强单节'], ['min_ret', '最弱单节'], ['split', '内/外盘'],
  ];
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) => `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const cell = (r, k) => {
    if (k === '#') return r.__i;
    if (k === 'code') return `<span class="muted">${r.code}</span>`;
    if (k === 'name') return nameWithInd(r, true);
    if (k === 'mcap') return r.mcap == null ? '<span class="muted">—</span>' : fmt(r.mcap, 0);
    if (k === 'n') return r.n;
    if (k === 'sens') return `<b>${fmt(r.sens)}</b>`;
    if (k === 'sens_gap') return fmt(r.sens_gap);
    if (k === 'win') return `<span class="${r.win >= 50 ? 'up' : 'down'}">${fmt(r.win)}</span>`;
    if (k === 'hits') return `<span class="up">${r.up_hits}</span> / <span class="down">${r.down_hits}</span>`;
    if (k === 'hit_freq') return fmt(r.hit_freq);
    if (k === 'avg') return `<span class="${cls(r.avg)}">${fmt(r.avg)}</span>`;
    if (k === 'max_ret') return `<span class="up">${fmt(r.max_ret)}</span><div class="muted small">${r.max_label}</div>`;
    if (k === 'min_ret') return `<span class="down">${fmt(r.min_ret)}</span><div class="muted small">${r.min_label}</div>`;
    if (k === 'split') return `<span class="muted small">涨 ${r.up_dom}/${r.up_fx} · 跌 ${r.down_dom}/${r.down_fx}</span>`;
    return r[k];
  };
  const draw = (list) => {
    $('#scTable tbody').innerHTML = list.map((r, i) => {
      const x = { ...r, __i: i + 1 };
      return `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}" style="cursor:pointer">`
        + cols.map(([k]) => `<td>${cell(x, k)}</td>`).join('')
        + '</tr>';
    }).join('');
    $$('#scTable tbody tr').forEach((tr) => { tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name); });
  };
  draw(rows);
  sortableSub('#scTable', rows, cols, draw);
  $('#scResultHead').innerHTML = `节假日敏感度排行 <span class="muted">（点表头排序，点行载入行情；涨 +${up}% / 跌 −${down}%，≥${minN} 节）</span>`;
}

const RANK_STATE = { overall: [], agg: [], title: '节假日', preN: 5, postN: 5 };

const KIND_LABEL = { domestic: '国内', foreign: '外盘' };

/* 节假日（国内 + 可选外盘）共用渲染：mode = 'mixed' | 'fx'
   mixed：国内休市缺口 + 外盘休市日并在一张表里，用「类型」列区分 */
function renderHolidayLike(s, mode) {
  const isFxOnly = mode === 'fx';
  const stocks = s.per_stock || [];
  const agg = s.agg || [];
  const overall = s.overall || [];
  const preN = s.pre_n;
  const postN = s.post_n;
  const fxAgg = agg.filter((r) => r.kind === 'foreign');
  const domAgg = agg.filter((r) => r.kind !== 'foreign');
  const hasFx = fxAgg.length > 0;
  const title = isFxOnly ? '外盘假日' : '节假日';
  RANK_STATE.overall = overall; RANK_STATE.agg = agg;
  RANK_STATE.title = title; RANK_STATE.preN = preN; RANK_STATE.postN = postN;

  const avg = (arr, k) => {
    const v = arr.map((r) => r[k]).filter((x) => x !== null && x !== undefined);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : 0;
  };
  const sorted = [...agg].filter((r) => r.cross_avg !== null).sort((a, b) => b.cross_avg - a.cross_avg);
  const best = sorted[0];
  const worst = sorted[sorted.length - 1];
  const gapUp = agg.filter((r) => r.gap_up >= 50).length;

  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${stocks.length}</div></div>
    <div class="metric"><div class="k">国内节 / 外盘假</div><div class="v">${domAgg.length} / ${fxAgg.length} 个</div></div>
    <div class="metric"><div class="k">节前 / 节后窗口</div><div class="v" style="font-size:15px">${preN} 日 / ${postN} 日</div></div>
    <div class="metric"><div class="k">首日均值</div><div class="v ${cls(avg(agg, 'gap_avg'))}">${fmt(avg(agg, 'gap_avg'))}%</div></div>
    ${hasFx ? `<div class="metric"><div class="k">外盘缺位期均值</div><div class="v ${cls(avg(fxAgg, 'off_avg'))}">${fmt(avg(fxAgg, 'off_avg'))}%</div></div>` : ''}
    <div class="metric"><div class="k">跨节均值</div><div class="v ${cls(avg(agg, 'cross_avg'))}">${fmt(avg(agg, 'cross_avg'))}%</div></div>
    <div class="metric"><div class="k">首日过半上涨的</div><div class="v">${gapUp} / ${agg.length}</div></div>
    <div class="metric big"><div class="k">最强 / 最弱（跨节均值）</div><div class="v" style="font-size:12px">${best ? `${best.label} ${best.cross_avg}%` : '—'} / ${worst ? `${worst.label} ${worst.cross_avg}%` : '—'}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? '取数失败的标的：' + s.failed.slice(0, 12).map((f) => `${f.code} ${f.name}（${f.error}）`).join('；')
    : '';

  /* ---- 汇总表：每行一个节假日（国内/外盘同表），点行看该节全部股票排名 ---- */
  const acols = [
    ['label', '节假日'], ['kind', '类型'], ['stocks', '股票数'],
    ['pre_avg', `节前${preN}日%`], ['gap_avg', '首日均值%'], ['gap_up', '首日上涨%'],
    ['post_avg', `节后${postN}日%`], ['cross_avg', '跨节均值%'], ['cross_up', '跨节上涨%'],
    ['cross_best', '涨最好 3 只'], ['cross_worst', '跌最惨 3 只'],
  ];
  const top3 = (r, desc) => {
    const list = (r.rank || []).filter((x) => x.cross_ret !== null && x.cross_ret !== undefined);
    const pick = desc ? list.slice(0, 3) : list.slice(-3).reverse();
    if (!pick.length) return '—';
    return pick.map((x) => `<div class="rk-line"><span class="muted">${x.name || x.code}</span> <span class="${cls(x.cross_ret)}">${fmt(x.cross_ret)}%</span></div>`).join('');
  };
  $('#scSubHead').innerHTML = isFxOnly
    ? `外盘假日汇总 <span class="muted">（${stocks.length} 只票在每个外盘假日上的平均；点行看该假日全部股票排名）</span>`
    : `节假日汇总 <span class="muted">（${stocks.length} 只票在每个节假日上的平均，国内休市 + 外盘休市同表；点行看该节全部股票排名）</span>`;
  $('#scSubTable thead').innerHTML = '<tr>' + acols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';

  const drawSub = (list) => {
    $('#scSubTable tbody').innerHTML = list.map((r) => `<tr data-label="${r.label}" data-closed="${r.closed}" style="cursor:pointer">` + acols.map(([k]) => {
      if (k === 'label') {
        const extra = [];
        if (r.closed) extra.push(String(r.closed).replace(/(\d{4})-/g, ''));
        if (r.markets) extra.push(r.markets);
        if (r.days) extra.push(`${r.days} 天`);
        if (r.suspended) extra.push(`停牌 ${r.suspended} 只`);
        if (r.shared) extra.push('A股同休');
        if (r.weekend) extra.push('周末');
        return `<td><b>${r.label}</b><div class="muted small">${extra.join(' · ')}</div></td>`;
      }
      if (k === 'kind') {
        const fx = r.kind === 'foreign';
        return `<td class="${fx ? '' : 'muted'}">${KIND_LABEL[r.kind] || '国内'}</td>`;
      }
      if (k === 'closed') return `<td class="muted" title="${r.closed}">${String(r.closed || '').replace(/(\d{4})-/g, '')}</td>`;
      if (k === 'stocks') return `<td>${r.stocks}</td>`;
      if (['pre_avg', 'off_avg', 'gap_avg', 'post_avg', 'cross_avg'].includes(k)) {
        return `<td class="${cls(r[k])}">${fmt(r[k])}</td>`;
      }
      if (['gap_up', 'cross_up'].includes(k)) return `<td>${fmt(r[k], 0)}%</td>`;
      if (k === 'cross_best') return `<td class="rk-cell">${top3(r, true)}</td>`;
      if (k === 'cross_worst') return `<td class="rk-cell">${top3(r, false)}</td>`;
      return `<td>${r[k]}</td>`;
    }).join('') + '</tr>').join('');
    $$('#scSubTable tbody tr').forEach((tr) => {
      tr.onclick = () => renderRankFor(tr.dataset.label, tr.dataset.closed);
    });
  };
  drawSub(agg);
  sortableSub('#scSubTable', agg, acols, drawSub);
  $('#scSubCard').style.display = '';

  /* ---- 单节逐年：挑一个节假日，看它每一年（每一届）的涨跌 ---- */
  renderYearCard(agg, preN, postN);




  /* ---- 排行卡：默认个股总排行；下拉/点汇总行看某一节的全部股票排名 ---- */
  const sel = $('#scRankSel');
  sel.innerHTML = '<option value="">个股总排行（跨全部节）</option>' + agg.map((r) =>
    `<option value="${r.label}||${r.closed}">${r.label}（${KIND_LABEL[r.kind] || '国内'}）</option>`).join('');
  sel.style.display = agg.length ? '' : 'none';
  sel.onchange = () => {
    if (!sel.value) { renderRankAll(); return; }
    const [lab, closed] = sel.value.split('||');
    renderRankFor(lab, closed);
  };
  renderRankAll();

  /* ---- 明细表：每只票 × 每个节假日 ---- */
  const rows = [];
  stocks.forEach((st) => {
    (st.holidays || []).forEach((h) => {
      // 顺序：h 里也有 name（节名），放前面，别覆盖股票名
      rows.push({ ...h, code: st.code, name: st.name, industry: st.industry || '', stage: st.stage || '' });
    });
  });
  const cols = [['code', '代码'], ['name', '名称'], ['kind', '类型'], ['label', '节假日'],
    ['closed', '休市/假期区间'], ['pre_date', '节前T'], ['post_date', '节后T+1'],
    ['pre_ret', `节前${preN}日%`], ['gap_ret', '首日%']];
  if (hasFx) cols.push(['off_ret', '缺位期%']);
  cols.push(['post_ret', `节后${postN}日%`], ['cross_ret', '跨节%']);
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const numKeys = ['pre_ret', 'off_ret', 'gap_ret', 'post_ret', 'cross_ret'];
  const drawDetail = (list) => {
    $('#scTable tbody').innerHTML = list.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
      cols.map(([k]) => {
        if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
        if (k === 'name') {
          const flag = r.suspended ? `<span class="muted" title="${r.note || ''}">*</span>` : '';
          return `<td>${nameWithInd(r)}${flag}</td>`;
        }
        if (k === 'kind') return `<td class="${r.kind === 'foreign' ? '' : 'muted'}">${KIND_LABEL[r.kind] || '国内'}</td>`;
        if (k === 'label') return `<td>${r.label}</td>`;
        if (k === 'closed') return `<td class="muted">${r[k] || ''}</td>`;
        if (numKeys.includes(k)) return `<td class="${cls(r[k])}">${fmt(r[k])}</td>`;
        return `<td class="muted">${r[k] || ''}</td>`;
      }).join('') + '</tr>').join('');
    $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  };
  drawDetail(rows);
  sortableSub('#scTable', rows, cols, drawDetail);

  const miss = (stocks[0] && stocks[0].missing) || [];
  $('#scExtra').innerHTML = isFxOnly
    ? `<div style="margin-bottom:4px"><b>五段怎么用</b>：外盘休假时 A 股没停，所以<b>没有"节后跳空"</b>——<b>缺位期</b>是外盘缺位那几天 A 股自己走出来的累计涨跌，<b>假后首日</b>是外盘复市后 A 股第一个交易日的单日涨跌（参照它自己的前一交易日），<b>跨节合计</b> = 假前 ${preN} 日起点 → 假后 ${postN} 日终点。</div>
      <div>共识别 ${agg.length} 个外盘假日事件${miss.length ? `；样本不足没算的：${miss.slice(0, 3).join('；')}` : ''}；对照市场 ${(s.markets || []).join('/')}。</div>`
    : `<div style="margin-bottom:4px"><b>四段怎么用</b>：<b>首日</b> = 节前最后收盘 → 节后首日收盘，是把假期所有消息一次性定价的真实值（含跳空），不是模拟；<b>跨节合计</b> = 节前 ${preN} 日的起点 → 节后 ${postN} 日的终点，这才是"过节持仓"实际拿到的钱；只盯首日会漏掉节后几天的延续或反杀。</div>
      <div><b>国内节</b>来自真实休市缺口（相邻交易日之间丢了工作日才算，周末不算），2026 这类年份也不会错；<b>外盘假</b>（美/英/德/法休市）时 A 股照常开门，所以多一段<b>缺位期</b>——没有外盘指引那几天，A 股自己怎么走。共 ${domAgg.length} 个国内节 + ${fxAgg.length} 个外盘假${miss.length ? `；样本不足没算的：${miss.slice(0, 3).join('；')}` : ''}。</div>`;
}

/* 单节逐年：选一个节假日（同名国内/外盘分开算），把它每一届的涨跌排成一条时间线。
   数据全部来自同一个 job 的 agg（每行本来就是"某个节 × 某一年"），所以和上面的汇总表、
   下面的排行表数字一定对得上，不存在第二套口径。 */
const YEAR_STATE = { key: '' };

function renderYearCard(agg, preN, postN) {
  const card = $('#scYearCard');
  const sel = $('#scYearName');
  if (!card || !sel) return;
  // 用「label 去掉年份」当分组键：同一节的每一届归一组；
  // 外盘「劳动节」这种同一年有两个日期（5/1 德法、9 月美国）的，label 自带 ·MM/DD，会各自成组，不会被并成一届。
  const gname = (r) => String(r.label || '').replace(/^\d{4}\s*/, '');
  const keyOf = (r) => `${gname(r)}||${r.kind || 'domestic'}`;
  const pool = (agg || []).filter((r) => gname(r) && r.pre_date);
  if (!pool.length) { card.style.display = 'none'; return; }

  const cnt = {};
  const keyMeta = new Map();
  pool.forEach((r) => {
    const k = keyOf(r);
    cnt[k] = (cnt[k] || 0) + 1;
    if (!keyMeta.has(k)) keyMeta.set(k, { key: k, name: gname(r), kind: r.kind || 'domestic' });
  });
  const keys = [...keyMeta.values()];
  const ord = (k) => {
    if (k.kind === 'foreign') return 100;
    const i = HOLIDAY_ORDER.indexOf(k.name);
    return i < 0 ? 50 : i;
  };
  keys.sort((a, b) => (ord(a) - ord(b)) || (cnt[b.key] - cnt[a.key]));
  if (!YEAR_STATE.key || !cnt[YEAR_STATE.key]) YEAR_STATE.key = keys[0].key;

  sel.innerHTML = keys.map((k) =>
    `<option value="${k.key}">${k.name}${k.kind === 'foreign' ? '（外盘）' : '（国内）'} · ${cnt[k.key]} 届</option>`).join('');
  sel.value = YEAR_STATE.key;
  sel.onchange = () => { YEAR_STATE.key = sel.value; paint(); };
  card.style.display = '';
  paint();

  function paint() {
    const [name, kind] = YEAR_STATE.key.split('||');
    const isFx = kind === 'foreign';
    const list = pool.filter((r) => keyOf(r) === YEAR_STATE.key)
      .map((r) => ({ ...r, year: String(r.year || String(r.pre_date || '').slice(0, 4)) }))
      .sort((a, b) => a.year.localeCompare(b.year));
    const n = list.length;
    const of = (k) => list.map((r) => r[k]).filter((x) => x !== null && x !== undefined);
    const avgOf = (k) => { const v = of(k); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
    const upY = of('cross_avg').filter((x) => x > 0).length;
    const downY = of('cross_avg').filter((x) => x < 0).length;
    const byCross = list.filter((r) => r.cross_avg !== null && r.cross_avg !== undefined)
      .sort((a, b) => b.cross_avg - a.cross_avg);
    const bestY = byCross[0];
    const worstY = byCross[byCross.length - 1];

    $('#scYearHead').innerHTML = `单节逐年：<b>${name}</b>${isFx ? '·外盘' : ''}`
      + ` <span class="muted">（每年一行；跨节 = ${isFx ? '假前' : '节前'} ${preN} 日起点 → ${isFx ? '假后' : '节后'} ${postN} 日终点，与上下两张表同源；点行看该年全部股票排名）</span>`;
    $('#scYearStats').innerHTML = `共 <b>${n}</b> 届：<b class="up">涨 ${upY}</b> / <b class="down">跌 ${downY}</b>`
      + `${n - upY - downY > 0 ? ` / 平 ${n - upY - downY}` : ''}，届胜率 <b>${fmt(n ? (upY / n) * 100 : 0, 0)}%</b>；`
      + `年均 首日 ${fmt(avgOf('gap_avg'))}% · 跨节 ${fmt(avgOf('cross_avg'))}%`
      + `${bestY ? `；最好 ${bestY.year} ${fmt(bestY.cross_avg)}%` : ''}`
      + `${worstY && worstY !== bestY ? `，最差 ${worstY.year} ${fmt(worstY.cross_avg)}%` : ''}`;

    const chart = chartOf('scYearChart');
    chart.setOption({
      animation: false, backgroundColor: 'transparent',
      tooltip: { trigger: 'axis', backgroundColor: 'rgba(15,22,33,.94)', borderColor: '#22303f',
        textStyle: { color: '#dbe6f3', fontSize: 11.5 } },
      legend: { data: ['跨节均值', isFx ? '假后首日' : '节后首日'], top: 0, right: 8,
        textStyle: { color: '#8b9bb4', fontSize: 10 }, itemHeight: 8 },
      grid: { left: 46, right: 16, top: 28, bottom: 26 },
      xAxis: { type: 'category', data: list.map((r) => r.year), axisLine: AXIS,
        axisLabel: { color: AXIS.labelColor, fontSize: 10 }, splitLine: { show: false } },
      yAxis: { splitLine: { lineStyle: { color: '#18232f' } },
        axisLabel: { color: AXIS.labelColor, fontSize: 10, formatter: '{value}%' }, axisLine: { show: false } },
      series: [
        { name: '跨节均值', type: 'bar', barMaxWidth: 26, data: list.map((r) => r.cross_avg),
          itemStyle: { color: (p) => (p.data >= 0 ? UP : DOWN), opacity: 0.85 },
          label: { show: true, position: 'top', fontSize: 9, color: '#9fb0c7', formatter: (p) => `${p.data}%` } },
        { name: isFx ? '假后首日' : '节后首日', type: 'line', symbolSize: 5, data: list.map((r) => r.gap_avg),
          lineStyle: { width: 1.4, color: '#f0b429' }, itemStyle: { color: '#f0b429' } },
      ],
    }, true);
    chart.resize();

    const cols = [['year', '年份'], ['closed', '休市/假期区间'], ['stocks', '股票数'],
      ['pre_avg', `${isFx ? '假前' : '节前'}${preN}日%`],
      ['gap_avg', isFx ? '假后首日%' : '节后首日%'], ['gap_up', '首日上涨%'],
      ['post_avg', `${isFx ? '假后' : '节后'}${postN}日%`], ['cross_avg', '跨节均值%'],
      ['cross_up', '跨节上涨%'], ['cross_best', '涨最好 3 只'], ['cross_worst', '跌最惨 3 只']];
    const top3 = (r, desc) => {
      const arr = (r.rank || []).filter((x) => x.cross_ret !== null && x.cross_ret !== undefined);
      const pick = desc ? arr.slice(0, 3) : arr.slice(-3).reverse();
      if (!pick.length) return '—';
      return pick.map((x) => `<div class="rk-line"><span class="muted">${x.name || x.code}</span> <span class="${cls(x.cross_ret)}">${fmt(x.cross_ret)}%</span></div>`).join('');
    };
    $('#scYearTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
      `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
    const drawYear = (arr) => {
      $('#scYearTable tbody').innerHTML = arr.map((r) => `<tr data-label="${r.label}" data-closed="${r.closed}" style="cursor:pointer">`
        + cols.map(([k]) => {
          if (k === 'year') {
            const extra = [r.markets, r.days ? `${r.days} 天` : '', r.suspended ? `停牌 ${r.suspended} 只` : '',
              r.shared ? 'A股同休' : '', r.weekend ? '周末' : ''].filter(Boolean).join(' · ');
            return `<td><b>${r.year}</b>${extra ? `<div class="muted small">${extra}</div>` : ''}</td>`;
          }
          if (k === 'closed') return `<td class="muted">${String(r.closed || '').replace(/(\d{4})-/g, '')}</td>`;
          if (k === 'stocks') return `<td>${r.stocks}</td>`;
          if (['pre_avg', 'gap_avg', 'post_avg', 'cross_avg'].includes(k)) {
            return `<td class="${cls(r[k])}">${fmt(r[k])}</td>`;
          }
          if (['gap_up', 'cross_up'].includes(k)) return `<td>${fmt(r[k], 0)}%</td>`;
          if (k === 'cross_best') return `<td class="rk-cell">${top3(r, true)}</td>`;
          if (k === 'cross_worst') return `<td class="rk-cell">${top3(r, false)}</td>`;
          return `<td>${r[k]}</td>`;
        }).join('') + '</tr>').join('');
      $$('#scYearTable tbody tr').forEach((tr) => {
        tr.onclick = () => renderRankFor(tr.dataset.label, tr.dataset.closed);
      });
    };
    drawYear(list);
    sortableSub('#scYearTable', list, cols, drawYear);
  }
}



function renderRankAll() {
  const overall = RANK_STATE.overall || [];
  const title = RANK_STATE.title || '节假日';
  const sel = $('#scRankSel');
  if (sel) sel.value = '';
  $('#scSub2Back').style.display = 'none';
  $('#scSub2Head').innerHTML = `${title}收益排行 <span class="muted">（跨全部${title}合计，涨最好 → 跌最惨；最好/最差各给前 3 个节，用来看稳不稳）</span>`;
  const cols = [
    ['#', '名次'], ['code', '代码'], ['name', '名称'], ['n', '参与数'],
    ['cross_avg', '跨节均值%'], ['cross_med', '中位数%'], ['win_rate', '胜率%'],
    ['cross_sum', '累计%（简单相加）'], ['best3', '最好前 3 个节'], ['worst3', '最差前 3 个节'],
  ];
  $('#scSubTable2 thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const chips = (arr) => {
    if (!arr || !arr.length) return '—';
    return arr.map((h) => `<div class="rk-line"><span class="muted">${h.label}</span> <span class="${cls(h.value)}">${fmt(h.value)}%</span></div>`).join('');
  };
  const draw = (list) => {
    $('#scSubTable2 tbody').innerHTML = list.map((r, i) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}" style="cursor:pointer">` + cols.map(([k]) => {
      if (k === '#') return `<td>${i + 1}</td>`;
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (k === 'n') return `<td>${r.n}</td>`;
      if (['cross_avg', 'cross_med', 'cross_sum'].includes(k)) return `<td class="${cls(r[k])}">${fmt(r[k])}</td>`;
      if (k === 'win_rate') return `<td>${fmt(r[k], 0)}%</td>`;
      if (k === 'best3' || k === 'worst3') return `<td class="rk-cell">${chips(r[k])}</td>`;
      return `<td>${r[k]}</td>`;
    }).join('') + '</tr>').join('');
    $$('#scSubTable2 tbody tr').forEach((tr) => { tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name); });
  };
  draw(overall);
  sortableSub('#scSubTable2', overall, cols, draw);
  $('#scSubCard2').style.display = overall.length ? '' : 'none';
}

/* 排行卡：某一节 / 某个外盘假日的全部股票排名（涨最好在最上，跌最惨在最下） */
function renderRankFor(label, closed) {
  const item = (RANK_STATE.agg || []).find((r) => r.label === label && (!closed || r.closed === closed));
  if (!item || !item.rank) { toast('该节没有可用的个股排名'); return; }
  const isFx = item.kind === 'foreign';
  const sel = $('#scRankSel');
  if (sel) sel.value = `${item.label}||${item.closed}`;
  $('#scSub2Back').style.display = '';
  $('#scSub2Head').innerHTML = `${item.label} 全部股票排名 <span class="muted">（${String(item.closed || '').replace(/(\d{4})-/g, '')}${item.markets ? ` · ${item.markets}` : ''} · ${KIND_LABEL[item.kind] || '国内'}，按跨节收益从高到低；点行载入行情）</span>`;
  const cols = isFx
    ? [['#', '名次'], ['code', '代码'], ['name', '名称'], ['pre_ret', '假前%'], ['off_ret', '缺位期%'],
      ['gap_ret', '假后首日%'], ['post_ret', '假后%'], ['cross_ret', '跨节%']]
    : [['#', '名次'], ['code', '代码'], ['name', '名称'], ['pre_ret', '节前%'],
      ['gap_ret', '节后首日%'], ['post_ret', '节后%'], ['cross_ret', '跨节%']];
  $('#scSubTable2 thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  const draw = (list) => {
    $('#scSubTable2 tbody').innerHTML = list.map((r, i) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}" style="cursor:pointer">` + cols.map(([k]) => {
      if (k === '#') return `<td>${i + 1}</td>`;
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') {
        const flag = r.suspended ? `<span class="muted" title="${r.note || ''}">*</span>` : '';
        return `<td>${nameWithInd(r)}${flag}</td>`;
      }
      return `<td class="${cls(r[k])}">${fmt(r[k])}</td>`;
    }).join('') + '</tr>').join('');
    $$('#scSubTable2 tbody tr').forEach((tr) => { tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name); });
  };
  draw(item.rank);
  sortableSub('#scSubTable2', item.rank, cols, draw);
  $('#scSubCard2').style.display = '';
  $('#scSubCard2').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}
/* 点到某只票：切回行情页并打开峰谷标注 */
function openExtremes(code, name) {
  $('#extOn').checked = true;
  $('#extPct').value = $('#scExtPct').value;
  selectCode(code, name);
}


/* ---------------- 买卖提醒（自选股 × 节假日画像） ---------------- */
let ALERT = { items: [], upcoming: [], summary: {}, profile_meta: {}, profile_codes: [] };
const HOLIDAY_ORDER = ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'];

function sigChip(x) {
  if (!x) return '<span class="sig none">无</span>';
  if (x.kind === 'buy') return '<span class="sig buy">买入</span>';
  if (x.kind === 'sell') return '<span class="sig sell">卖出</span>';
  return '<span class="sig watch">观察</span>';
}

function holidayNearText(a) {
  const up = (a.upcoming || [])[0];
  if (!up) return '—';
  return `${up.name} ${up.pre_date} 前 ${up.dte ?? '?'} 个交易日`;
}

async function loadAlerts() {
  try {
    const a = await api('/api/alerts');
    ALERT = a;
    renderAlerts(a);
    renderProfile(a);
  } catch (e) { console.warn(e); }
}

function renderAlerts(a) {
  const s = a.summary || {};
  const meta = a.profile_meta || {};
  const hasProf = (a.profile_codes || []).length > 0;
  $('#alertSummary').innerHTML = `
    <div class="metric"><div class="k">自选标的</div><div class="v">${s.count || 0}</div></div>
    <div class="metric"><div class="k">买入提醒</div><div class="v up">${s.buy || 0}</div></div>
    <div class="metric"><div class="k">卖出提醒</div><div class="v down">${s.sell || 0}</div></div>
    <div class="metric"><div class="k">无信号</div><div class="v">${s.none || 0}</div></div>
    <div class="metric"><div class="k">最近可算的节</div><div class="v" style="font-size:12px">${holidayNearText(a)}</div></div>
    <div class="metric"><div class="k">节假日画像</div><div class="v" style="font-size:12px">${hasProf ? `${(meta.generated_at || '').slice(5, 16)} · ${(a.profile_codes || []).length} 只` : '未生成'}</div></div>`;
  $('#alertHint').innerHTML = `<b>两条通道分开看</b>：① 价格通道 = 现价对「限价买入 ≤ / 目标卖出 ≥」，价格是新浪实时（失败回落本地快照，会标出来）；② 节假日通道 = 该票在某节的历史跨节均值与胜率（同节名跨年份），<b>且已进入节前 N 个交易日</b>才给方向。
    <br>未来日期只算<b>元旦 / 劳动节 / 国庆</b>三个（月日固定）；春节 / 端午 / 中秋随农历变动，不猜日期，画像照常统计。交易日按跳过周末估算（调休会差 1~2 天）。样本不足 2 届的节一律不给方向。
    <div style="margin-top:4px" class="muted">${(a.fixed_note || '')}</div>`;

  const items = a.items || [];
  $('#alertTable tbody').innerHTML = items.map((it) => {
    const r = it.rule || {};
    const hs = it.holiday_signal;
    const why = [];
    if (it.price_signal) why.push(`<div>· ${it.price_signal.why}</div>`);
    if (hs) {
      if (hs.state === 'out_of_window') {
        why.push(`<div>· 距 ${hs.holiday}（${hs.pre_date}）还有 <b>${hs.dte}</b> 个交易日（估），窗口 ${hs.window} 日 → 未进入；历史 ${hs.n} 届均值 ${fmt(hs.avg)}% / 胜率 ${fmt(hs.win, 0)}%</div>`);
      } else if (hs.state === 'no_history') {
        why.push(`<div>· ${hs.holiday} 历史样本不足（${hs.n} 届）→ 不给方向</div>`);
      } else if (hs.why) {
        why.push(`<div>· ${hs.why}</div>`);
      }
    } else {
      why.push('<div class="muted">· 还没有节假日画像，点右上「生成/更新节假日画像」</div>');
    }
    const src = it.price_src === 'sina_rt' ? '' : '<div class="muted small">快照</div>';
    return `<tr data-code="${it.code}" data-name="${it.name}">
      <td class="code-cell" data-code="${it.code}" data-name="${it.name}">${it.code}</td>
      <td>${nameWithInd(it, true)}</td>
      <td>${fmt(it.price)}${src}</td>
      <td class="${cls(it.pct)}">${pct(it.pct)}</td>
      <td><input class="cell-in a-buy" type="number" step="0.01" value="${r.buy_price ?? ''}" placeholder="—"></td>
      <td><input class="cell-in a-sell" type="number" step="0.01" value="${r.sell_price ?? ''}" placeholder="—"></td>
      <td><input class="cell-in a-thr" type="number" step="0.5" value="${r.holiday_thr ?? 3}"></td>
      <td><input class="cell-in a-win" type="number" step="1" value="${r.window ?? 5}"></td>
      <td>${sigChip(it.kind ? { kind: it.kind } : null)}</td>
      <td class="why-line">${why.join('')}</td>
      <td style="white-space:nowrap">
        <button class="btn ghost small a-save">保存</button>
        <button class="btn small a-del">清除</button>
      </td>
    </tr>`;
  }).join('') || '<tr><td colspan="11" style="text-align:center;color:#8b9bb4">自选股为空，先在行情页加几只</td></tr>';

  $$('#alertTable .code-cell').forEach((td) => td.onclick = () => selectCode(td.dataset.code, td.dataset.name));
  $$('#alertTable .a-save').forEach((b) => b.onclick = (e) => {
    e.stopPropagation();
    const tr = b.closest('tr');
    saveAlertRule(tr.dataset.code, tr);
  });
  $$('#alertTable .a-del').forEach((b) => b.onclick = async (e) => {
    e.stopPropagation();
    const code = b.closest('tr').dataset.code;
    const r = await api('/api/alerts', { method: 'DELETE', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }) });
    if (r.error) { toast(r.error); return; }
    toast('已清除 ' + code + ' 的提醒');
    loadAlerts();
  });
  const buy = items.filter((x) => x.kind === 'buy').length;
  const sell = items.filter((x) => x.kind === 'sell').length;
  if (buy || sell) toast(`提醒：${buy} 只可买 / ${sell} 只该卖`, 4200);
}

function renderProfile(a) {
  const meta = a.profile_meta || {};
  const codes = a.profile_codes || [];
  const card = $('#alertProfileCard');
  if (!codes.length) { card.style.display = 'none'; return; }
  card.style.display = '';
  $('#alertProfileMeta').innerHTML = `（生成于 ${meta.generated_at || '—'}；区间 ${(meta.params || {}).start || '—'} ~ ${(meta.params || {}).end || '—'}，节前/后 ${(meta.params || {}).pre_n} / ${(meta.params || {}).post_n} 日；${codes.length} 只）`;
  const head = ['代码', '名称', ...HOLIDAY_ORDER];
  $('#alertProfileTable thead').innerHTML = '<tr>' + head.map((h) => `<th>${h}</th>`).join('') + '</tr>';
  $('#alertProfileTable tbody').innerHTML = a.items.map((it) => {
    const prof = (a.profile || {})[it.code] || {};
    const cells = HOLIDAY_ORDER.map((h) => {
      const p = prof[h];
      if (!p) return '<td class="muted">—</td>';
      return `<td class="prof-cell"><b>${p.n}</b> 次 <span class="${cls(p.avg)}">${fmt(p.avg)}%</span><div class="muted">胜 ${fmt(p.win, 0)}%</div></td>`;
    }).join('');
    return `<tr data-code="${it.code}" data-name="${it.name}"><td class="code-cell">${it.code}</td><td>${it.name}</td>${cells}</tr>`;
  }).join('');
  $$('#alertProfileTable .code-cell').forEach((td) => td.onclick = () => {
    const tr = td.closest('tr');
    selectCode(tr.dataset.code, tr.dataset.name);
  });
}

async function saveAlertRule(code, tr) {
  const g = (s) => tr.querySelector(s).value;
  const body = { code, buy_price: g('.a-buy'), sell_price: g('.a-sell'),
    holiday_thr: g('.a-thr'), window: g('.a-win'), enabled: true };
  const r = await api('/api/alerts', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body) });
  if (r.error) { toast('保存失败：' + r.error); return; }
  toast('已保存 ' + code + ' 的提醒');
  loadAlerts();
}

async function buildAlertProfile() {
  const btn = $('#alertProfileBtn');
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = '生成中…';
  try {
    const r = await api('/api/alerts/profile', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}) });
    if (r.error) { toast('画像生成失败：' + r.error); return; }
    toast(`节假日画像已生成：${r.stocks} 只（${r.generated_at}）${(r.failed || []).length ? ` / ${r.failed.length} 只失败` : ''}`, 4600);
    await loadAlerts();
  } catch (e) {
    toast('画像生成失败：' + e.message);
  } finally {
    btn.disabled = false; btn.textContent = label;
  }
}

$('#alertCheckBtn').onclick = () => { loadAlerts(); toast('已按最新实时价重新检查'); };
$('#alertProfileBtn').onclick = buildAlertProfile;

async function loadWatch() {
  try {
    const w = await api('/api/watchlist');
    const codes = w.items.map((x) => x.code);
    let quotes = {};
    if (codes.length) {
      const q = await api('/api/quote?codes=' + codes.join(','));
      (q.items || []).forEach((x) => { quotes[x.code] = x; });
    }
    $('#watchTable tbody').innerHTML = w.items.map((it) => {
      const q = quotes[it.code] || {};
      return `<tr>
        <td class="code-cell" data-code="${it.code}" data-name="${it.name}">${it.code}</td>
        <td>${it.name}</td>
        <td>${fmt(q.price)}</td>
        <td class="${cls(q.pct)}">${pct(q.pct)}</td>
        <td>${cap(q.mktcap)}</td>
        <td>${fmt(q.pe)}</td>
        <td>${fmt(q.pb)}</td>
        <td>${q.industry || '—'}</td>
        <td>${q.stage ? `<span class="stage-tag ${STAGE_CLS[q.stage] || ''}">${q.stage}</span>` : '—'}</td>
        <td><button class="btn ghost small" data-probe="${it.code}" data-name="${it.name}" title="按批量选股那批策略，看这只票历史上触发后未来 n 天怎么走">体检</button>
            <button class="btn ghost small" data-chain="${it.code}" data-name="${it.name}" title="跳到行情页看它在原材料/生产/销售或服务里的关联图谱">关系链</button>
            <button class="btn small" data-del="${it.code}">移除</button></td>
      </tr>`;
    }).join('') || '<tr><td colspan="10" style="text-align:center;color:#8b9bb4">还没有自选股，用顶部搜索框选中标的后点“加入自选”</td></tr>';

    // 图谱下拉：当前标的 + 自选股（图谱已挪到「行情分析」页）
    refreshCmCodeOptions();

    $$('#watchTable .code-cell').forEach((td) => td.onclick = () => selectCode(td.dataset.code, td.dataset.name));
    $$('#watchTable [data-chain]').forEach((b) => b.onclick = (e) => {
      e.stopPropagation();
      // 跳到行情页看图：selectCode 会 loadKline → maybeChainMap 自动重建图谱
      selectCode(b.dataset.chain, b.dataset.name || b.dataset.chain);
      setTimeout(() => runChainMap(b.dataset.chain, { quiet: true }), 300);
    });
    $$('#watchTable [data-probe]').forEach((b) => b.onclick = (e) => {
      e.stopPropagation();
      $('#probeCode').value = b.dataset.probe;
      loadProbe(b.dataset.probe);
      const card = document.getElementById('probeCard');
      if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    $$('#watchTable [data-del]').forEach((b) => b.onclick = async (e) => {
      e.stopPropagation();
      await api('/api/watchlist', { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: b.dataset.del }) });
      loadWatch();
    });
  } catch (e) { console.warn(e); }
}
async function refreshWatchAll() {
  const btn = $('#refreshWatchBtn');
  const label = btn.textContent;
  try {
    const w = await api('/api/watchlist');
    const codes = w.items.map((x) => x.code);
    if (!codes.length) { toast('自选股为空'); return; }
    btn.disabled = true; btn.textContent = '补数中…';
    let ok = 0, fail = 0, lastDate = '';
    for (let i = 0; i < codes.length; i += 30) {
      const chunk = codes.slice(i, i + 30);
      const r = await api('/api/refresh', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ codes: chunk.join(','), adjust }),
      });
      ok += (r.items || []).length;
      fail += (r.failed || []).length + (r.error ? chunk.length : 0);
      (r.items || []).forEach((x) => { if (x.last_date > lastDate) lastDate = x.last_date; });
    }
    await loadWatch();
    if (codes.includes(cur.code)) await loadKline();
    toast(`自选股已补齐：${ok} 只成功${fail ? ` / ${fail} 只失败` : ''}，最新交易日 ${lastDate || '—'}`, 5200);
  } catch (e) {
    toast('补数失败：' + e.message);
  } finally {
    btn.disabled = false; btn.textContent = label;
  }
}
$('#refreshWatchBtn').onclick = refreshWatchAll;

/* ---------------- 自选股抽签：前 x 天买入 → 后 y 天卖出 ---------------- */
const SEASONAL_SIGNS = [
  ['ss', '上上签', 'up'], ['s', '上签', 'up'], ['sj', '小吉', 'up'], ['mid', '中签', 'muted'],
  ['xj', '小凶', 'down'], ['x', '下签', 'down'], ['xx', '下下签', 'down'], ['na', '样本不足', 'muted'],
];
let SEASONAL_ROWS = [];
let seasonalPick = '';

function signTag(s) {
  if (!s) return '—';
  const cls = s.tone === 'up' ? 'sg-up' : (s.tone === 'down' ? 'sg-down' : 'sg-mid');
  return `<span class="sign-tag ${cls}" title="${(s.advice || '').replace(/"/g, '&quot;')}">${s.label}</span>`;
}

const signPct = (v) => (v == null ? '<span class="muted">—</span>' : `<span class="${cls(v)}">${v > 0 ? '+' : ''}${v}%</span>`);

function renderSeasonalDetail(code) {
  const box = $('#seasonalDetail');
  const r = SEASONAL_ROWS.find((x) => x.code === code);
  if (!r) { box.innerHTML = ''; return; }
  if (!r.ok) {
    box.innerHTML = `<div class="hint" style="margin-top:10px">${r.name}（${r.code}）：${r.msg || '算不了'}</div>`;
    return;
  }
  const rows = (r.rows || []).slice().reverse();
  box.innerHTML = `
    <div class="card-head" style="margin-top:14px;font-size:13px">
      ${r.name}（${r.code}）· 逐年在 ${String(r.month).padStart(2, '0')}-${String(r.day).padStart(2, '0')} 附近
      <b>${r.plan}</b>
      <span class="muted">样本 ${r.n} 年 · 中位数 ${r.median_hold > 0 ? '+' : ''}${r.median_hold}%
      · 最好 ${r.best.year} 年 ${r.best.hold > 0 ? '+' : ''}${r.best.hold}% · 最差 ${r.worst.year} 年 ${r.worst.hold > 0 ? '+' : ''}${r.worst.hold}%</span>
    </div>
    <div class="table-wrap"><table class="tbl-compact"><thead><tr>
      <th>年份</th><th>锚点</th><th>买入日</th><th>卖出日</th><th>买→锚</th><th>锚→卖</th><th>持有收益</th>
    </tr></thead><tbody>${rows.map((y) => `<tr>
      <td>${y.year}</td><td>${y.anchor}</td><td>${y.buy_date}</td><td>${y.sell_date}</td>
      <td class="${cls(y.seg1)}">${y.seg1 > 0 ? '+' : ''}${y.seg1}%</td>
      <td class="${cls(y.seg2)}">${y.seg2 > 0 ? '+' : ''}${y.seg2}%</td>
      <td class="${cls(y.hold)}"><b>${y.hold > 0 ? '+' : ''}${y.hold}%</b></td>
    </tr>`).join('')}</tbody></table></div>
    ${r.live ? `<div class="hint" style="margin-top:8px">
      今年（${r.live.year}）锚点 ${r.live.anchor}，买入日 ${r.live.buy_date}
      （买入收盘 ${r.live.buy_close == null ? '—' : r.live.buy_close}）
      ${r.live.sell_date ? `，卖出日 ${r.live.sell_date}` : '，卖出日还没到'}；
      这笔持仓已走 ${r.live.so_far == null ? '—' : (r.live.so_far > 0 ? '+' : '') + r.live.so_far + '%'}
      （${r.live.bars_done}/${r.live.bars_need} 根 K 线，没走完的年份不算进上面的统计）。
      ${r.actual ? `按抽签同一套阈值（±0.5 / ±1.5 / ±3%），今年这一段现在是 <b>${r.actual.label}</b>（${
    r.actual.done ? '窗口已走完' : '窗口没走完，进行中'}）${
    r.hit && r.hit.dir === true ? '，历史签的方向兑现了'
      : r.hit && r.hit.beat === true ? `，方向判定没过，但实际 ${r.actual.ret > 0 ? '+' : ''}${r.actual.ret}% 已经 ≥ 这个窗口的历史预测 ${r.avg_hold > 0 ? '+' : ''}${r.avg_hold}%，按「实际比预测更好也算命中」的口径算命中`
        : r.hit && r.hit.all === false ? '，历史签的预判没兑现'
          : ''}${r.hit && r.hit.same ? '，且与历史签同档' : ''}。` : ''}</div>` : ''}
    <div class="hint" style="margin-top:6px;color:#8b9bb4">${r.note || ''}</div>`;
}

async function loadSeasonal() {
  const btn = $('#seasonalBtn');
  const x = Math.max(0, Math.min(parseInt($('#seasonalX').value || '0', 10) || 0, 20));
  const y = Math.max(0, Math.min(parseInt($('#seasonalY').value || '3', 10) || 0, 20));
  const md = ($('#seasonalMd').value || '').trim();
  if (x + y === 0) { toast('x 和 y 不能同时为 0（同一天买同一天卖，收益恒等于 0）'); return; }
  btn.disabled = true; btn.textContent = '统计中…';
  try {
    const r = await api(`/api/seasonal?x=${x}&y=${y}${md ? '&md=' + encodeURIComponent(md) : ''}`);
    SEASONAL_ROWS = r.items || [];
    $('#seasonalMdNow').textContent = `今天 ${r.md} · 只算 ${r.year} 年之前`;
    const stale = r.data_last && r.data_last !== r.today
      ? ` · <b style="color:#e0b34d">本地 K 线最新到 ${r.data_last}</b>（${r.clock} 时还没补今天，x=0 的买入日会落在 ${r.data_last}；要点右上角「⟳ 补最新数据」）`
      : (r.data_last ? ` · 本地 K 线已到 ${r.data_last}` : '');
    $('#seasonalMeta').innerHTML = `（${r.md} 附近：前 ${r.x} 天买、后 ${r.y} 天卖；${r.ok_count}/${SEASONAL_ROWS.length} 只有完整历史样本${stale}）`;

    if (!SEASONAL_ROWS.length) {
      $('#seasonalSummary').innerHTML = `<div class="empty">${r.error || '自选股是空的'}</div>`;
      $('#seasonalTable tbody').innerHTML = '';
      $('#seasonalDetail').innerHTML = '';
      return;
    }

    const cnt = {};
    SEASONAL_ROWS.forEach((it) => { const k = it.ok ? it.sign.key : 'na'; cnt[k] = (cnt[k] || 0) + 1; });
    // 今年兑现：只统计历史签有方向、且今年这一段已有实际涨跌（窗口走完或已走若干根）的票
    // 命中口径（用户 2026-12-31 定）：方向对 或 实际收益 ≥ 历史预测值（这个窗口的历史均值）——「实际比预测更好」也算命中
    const judged = SEASONAL_ROWS.filter((it) => it.ok && it.hit && it.hit.all !== null && it.hit.all !== undefined);
    const hitN = judged.filter((it) => it.hit.all).length;
    const dirN = judged.filter((it) => it.hit.dir).length;
    const beatOnlyN = judged.filter((it) => it.hit.beat && !it.hit.dir).length;
    const sameN = judged.filter((it) => it.hit.same).length;
    const doneN = judged.filter((it) => it.actual && it.actual.done).length;
    const pctOf = (a, b) => (b ? `${a}/${b}（${(a / b * 100).toFixed(1)}%）` : '—');
    $('#seasonalSummary').innerHTML = SEASONAL_SIGNS.map(([k, label, tone]) =>
      `<div class="metric"><div class="k">${label}</div>
       <div class="v ${tone === 'up' ? 'up' : (tone === 'down' ? 'down' : '')}">${cnt[k] || 0}</div></div>`).join('')
      + `<div class="metric big"><div class="k">今年兑现率（方向对 或 优于预测）</div>
         <div class="v ${judged.length ? (hitN / judged.length >= 0.5 ? 'up' : 'down') : ''}" style="font-size:15px"
              title="命中＝①方向对（历史偏多→今年为正；偏空→为负；中签→|收益|&lt;0.5%）或 ②实际收益 ≥ 历史预测值（这个窗口的历史均值），即「实际比预测更好」。分母＝历史签有方向且今年已有实际涨跌的票">
           ${pctOf(hitN, judged.length)}</div>
         <div class="muted" style="font-size:11px;line-height:1.5">方向对 ${dirN} 只 · 其中靠「优于预测」补上 ${beatOnlyN} 只</div></div>`
      + `<div class="metric big"><div class="k">今年同签命中</div>
         <div class="v" style="font-size:15px" title="今年这一段翻译出来的签，与历史签同档（同一把尺子量两次，最严）">${pctOf(sameN, judged.length)}</div></div>`
      + `<div class="metric"><div class="k">其中窗口已走完</div><div class="v">${doneN} 只</div></div>`
      + `<div class="metric big"><div class="k">口径提醒</div>
         <div class="v" style="font-size:11.5px;font-weight:400;line-height:1.5">${judged.length
    ? `今年这一段里 ${doneN} 只已走完整个窗口、${judged.length - doneN} 只只走了一部分（进行中的签会随行情变）。签只统计卖出日已走完的年份；当年单列。历史频率 ≠ 预测。`
    : '今年这个窗口还没走出任何一根 K 线（买入日就是最新交易日），谈不上验证 —— 把「按哪个月日」填成已经走完 y 个交易日的日期（比如上个交易周），再点「算一下」就能看到今年的实际签与命中率。'}</div></div>`;

    $('#seasonalTable tbody').innerHTML = SEASONAL_ROWS.map((it) => {
      if (!it.ok) {
        return `<tr><td class="code-cell" data-code="${it.code}" data-name="${it.name}">${it.code}</td>
          <td>${it.name}</td><td colspan="10" style="color:#8b9bb4">${it.msg || '算不了'}</td></tr>`;
      }
      const live = it.live && it.live.so_far != null
        ? (it.live.bars_done === 0
          ? `<span class="muted">买入日 ${it.live.buy_date}，${it.live.bars_need} 根未走</span>`
          : `<span class="${cls(it.live.so_far)}">${it.live.so_far > 0 ? '+' : ''}${it.live.so_far}%</span>
             <span class="muted" style="font-size:11px">（${it.live.bars_done}/${it.live.bars_need}${
  !it.live.done && it.live.bars_done >= it.live.bars_need ? '，今日未收盘则为盘中价' : ''}）</span>`)
        : '<span class="muted">—</span>';
      const why = [it.sign.advice, it.sign.warn].filter(Boolean).join(' ').replace(/</g, '&lt;');
      const a = it.actual, hit = it.hit || {};
      const actCell = a
        ? (a.pending
          ? `<div title="买入日 ${a.buy_date} 就是最新交易日，这一段还没有任何涨跌（0/${a.bars_need} 根），谈不上验证">
               <span class="muted">未开走</span>
               <div class="muted" style="font-size:11px">买入 ${a.buy_date}</div></div>`
          : `<div style="min-width:104px;line-height:1.45" title="历史签 ${it.sign.label} / 今年这一段 ${a.ret > 0 ? '+' : ''}${a.ret}%（${a.done ? '窗口已走完' : '进行中 ' + a.bars_done + '/' + a.bars_need}）→ 实际签 ${a.label}">
             <div style="white-space:nowrap">${signTag(a)}<span class="${cls(a.ret)}" style="margin-left:4px;font-size:12px">${a.ret > 0 ? '+' : ''}${a.ret}%</span></div>
             <div style="font-size:11px;white-space:nowrap" class="muted">${a.done ? '已走完' : `进行中 ${a.bars_done}/${a.bars_need}`}${
  hit.dir === true ? ' <span class="up">✓ 兑现</span>'
    : hit.beat === true ? ` <span class="up" title="方向判定没过，但实际收益 ${a.ret > 0 ? '+' : ''}${a.ret}% ≥ 历史预测值 ${it.avg_hold > 0 ? '+' : ''}${it.avg_hold}%：实际比预测更好，算命中">✓ 优于预测</span>`
      : hit.all === false ? ` <span class="down">✗ ${it.sign.key === 'mid' ? '偏离' : '反了'}</span>` : ''}</div>
           </div>`)
        : '<span class="muted">—</span>';
      return `<tr class="seasonal-row" data-code="${it.code}">
        <td class="code-cell" data-code="${it.code}" data-name="${it.name}">${it.code}</td>
        <td>${it.name}</td>
        <td>${signTag(it.sign)}</td>
        <td>${it.n}${(it.gap_skip || []).length ? `<span class="muted" style="font-size:11px" title="${it.gap_skip.join('、')} 年因停牌/数据缺口被排除"> −${it.gap_skip.length}</span>` : ''}</td>
        <td>${signPct(it.avg_seg1)}</td>
        <td>${signPct(it.avg_seg2)}</td>
        <td>${signPct(it.avg_hold)}</td>
        <td>${it.win_rate}%<span class="muted" style="font-size:11px"> ${it.up_years}赚/${it.down_years}亏</span></td>
        <td>${signPct(it.median_hold)}</td>
        <td>${live}</td>
        <td>${actCell}</td>
        <td style="font-size:11.5px;color:#a8b5c7;line-height:1.5;max-width:330px">${why}</td>
      </tr>`;
    }).join('');

    $$('#seasonalTable .code-cell').forEach((td) => td.onclick = (e) => {
      e.stopPropagation();
      seasonalPick = td.dataset.code;
      selectCode(td.dataset.code, td.dataset.name);
    });
    $$('#seasonalTable tr.seasonal-row').forEach((tr) => tr.onclick = () => {
      seasonalPick = tr.dataset.code;
      $$('#seasonalTable tr.seasonal-row').forEach((x2) => x2.classList.toggle('picked', x2 === tr));
      renderSeasonalDetail(tr.dataset.code);
    });
    if (seasonalPick && SEASONAL_ROWS.some((x2) => x2.code === seasonalPick)) renderSeasonalDetail(seasonalPick);
    else $('#seasonalDetail').innerHTML = '';
  } catch (e) {
    toast('抽签统计失败：' + e.message);
  } finally {
    btn.disabled = false; btn.textContent = '算一下';
  }
}
$('#seasonalBtn').onclick = loadSeasonal;

/* ---------------- 策略体检：未来 n 天最好 / 最坏走势 ---------------- */
let probeChartRef = null;

async function loadProbe(codeArg) {
  const btn = $('#probeBtn');
  const code = String(codeArg || $('#probeCode').value || cur.code || '').trim();
  if (!code) { toast('先在顶部搜索或自选股里选一只票'); return; }
  const n = Math.max(1, Math.min(60, Math.round(+$('#probeN').value || 10)));
  const md = $('#probeMd').value.trim();
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = '体检中…';
  $('#probeInfo').textContent = '读本地缓存…';
  try {
    const url = `/api/probe?code=${encodeURIComponent(code)}&n=${n}&adjust=${adjust}`
      + (md ? `&md=${encodeURIComponent(md)}` : '');
    const r = await api(url);
    if (r.error) { toast(r.error); $('#probeInfo').textContent = ''; return; }
    renderProbe(r);
    $('#probeInfo').textContent = `${r.name || ''} ${r.code} · K 线 ${r.date_from} ~ ${r.date_to}`;
    if (r.code) $('#probeCode').value = r.code;
  } catch (e) {
    toast('体检失败：' + e.message);
  } finally {
    btn.disabled = false; btn.textContent = label;
  }
}

function renderProbe(r) {
  const q = r.quant || {};
  const hasQ = q.p50 !== undefined && q.p50 !== null;
  const trig = r.triggered || [];
  $('#probeSummary').innerHTML = `
    <div class="metric big"><div class="k">标的</div><div class="v" style="font-size:14px">${r.name ? nameWithInd(r) : r.code}</div></div>
    <div class="metric"><div class="k">未来</div><div class="v">${r.n} 个交易日</div></div>
    <div class="metric"><div class="k">全部事件样本</div><div class="v">${r.total_events}</div></div>
    <div class="metric"><div class="k">混合中位数</div><div class="v ${cls(hasQ ? q.p50 : null)}">${hasQ ? pct(q.p50) : '—'}</div></div>
    <div class="metric"><div class="k">混合区间 p10～p90</div><div class="v" style="font-size:12.5px">${hasQ ? pct(q.p10) + ' ~ ' + pct(q.p90) : '—'}</div></div>
    <div class="metric"><div class="k">胜率 / 仍跌</div><div class="v" style="font-size:12.5px">${r.win === null ? '—' : fmt(r.win, 1) + '%'} / <span class="down">${r.down_rate === null ? '—' : fmt(r.down_rate, 1) + '%'}</span></div></div>
    <div class="metric"><div class="k">历史最好</div><div class="v up">${r.best ? '+' + fmt(r.best.pct) + '%' : '—'}</div></div>
    <div class="metric"><div class="k">历史最坏</div><div class="v down">${r.worst ? fmt(r.worst.pct) + '%' : '—'}</div></div>
    <div class="metric"><div class="k">当前触发</div><div class="v ${trig.length ? 'up' : ''}">${trig.length} 条</div></div>`;

  const rows = r.rows || [];
  $('#probeTable tbody').innerHTML = rows.map((row) => {
    if (!row.ok) {
      return `<tr><td>${row.label}<div class="muted" style="font-size:11px">${row.mode}</div></td>
        <td class="muted">无样本</td><td>0</td>
        <td class="muted" colspan="7">历史里没出现这种形态（缺口作废 ${row.skip_gap || 0} 条、重叠跳过 ${row.skip_overlap || 0} 条、窗口未走完 ${row.skip_tail || 0} 条）</td>
        <td class="muted">${row.last_sig_date || '—'}<div style="font-size:10.5px">${row.sig_days_since === null || row.sig_days_since === undefined ? '' : row.sig_days_since + ' 个交易日前'}</div></td>
        <td class="muted">—</td></tr>`;
    }
    const cur = row.triggered
      ? '<span style="color:#f2b544;font-weight:700">触发</span>'
      : '<span class="muted">—</span>';
    const nTip = `另有 ${row.skip_drop || 0} 条没跌够、${row.skip_gap || 0} 条缺口作废、${row.skip_overlap || 0} 条重叠跳过、${row.skip_tail || 0} 条窗口未走完`;
    return `<tr>
      <td>${row.label}<div class="muted" style="font-size:11px">${row.mode}</div></td>
      <td>${cur}</td>
      <td title="${String(nTip).replace(/"/g, '')}">${row.n}</td>
      <td class="${cls(row.median)}">${pct(row.median)}</td>
      <td class="${cls(row.avg)}">${pct(row.avg)}</td>
      <td>${fmt(row.win, 1)}</td>
      <td class="${cls(-(row.down_rate || 0))}">${fmt(row.down_rate, 1)}</td>
      <td class="up" title="${row.best_date} 起 ${r.n} 天">+${fmt(row.best)}<div class="muted" style="font-size:10.5px">${row.best_date}</div></td>
      <td class="down" title="${row.worst_date} 起 ${r.n} 天">${fmt(row.worst)}<div class="muted" style="font-size:10.5px">${row.worst_date}</div></td>
      <td class="${row.triggered ? '' : 'muted'}" title="这条信号最近一次出现：${row.last_sig_date}；当前是否算触发看它距最新交易日的天数。被采样采用的那次是 ${row.last_date}（${row.days_since} 个交易日前）">${row.last_sig_date || '—'}<div style="font-size:10.5px">${row.sig_days_since === null || row.sig_days_since === undefined ? '' : row.sig_days_since + ' 个交易日前'}</div></td>
      <td class="${cls(row.last_ret)}">${pct(row.last_ret)}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="11" style="text-align:center;color:#8b9bb4">没有可用的历史样本</td></tr>';

  // 图：历史最好 / 最坏那次的逐日路径（T+0 归一化成 0%）
  const box = document.getElementById('probeChart');
  const b = r.best, w = r.worst;
  if (box && typeof echarts !== 'undefined' && b && w && (b.path || []).length) {
    if (!probeChartRef) {
      probeChartRef = echarts.init(box);
      window.addEventListener('resize', () => probeChartRef && probeChartRef.resize());
    }
    const xs = b.path.map((_, i) => 'T+' + i);
    probeChartRef.setOption({
      animation: false,
      grid: { left: 46, right: 14, top: 30, bottom: 26 },
      tooltip: { trigger: 'axis', valueFormatter: (v) => fmt(v) + '%' },
      legend: { data: ['历史最好一次', '历史最坏一次'], textStyle: { color: '#9fb0c8', fontSize: 11 }, right: 6, top: 0 },
      xAxis: { type: 'category', data: xs, axisLabel: { color: '#8b9bb4', fontSize: 10 }, axisLine: { lineStyle: { color: '#1e2a3a' } } },
      yAxis: { type: 'value', axisLabel: { color: '#8b9bb4', fontSize: 10, formatter: '{value}%' }, splitLine: { lineStyle: { color: '#1e2a3a' } } },
      series: [
        { name: '历史最好一次', type: 'line', smooth: true, symbolSize: 4, data: b.path.map((p) => p.pct),
          lineStyle: { width: 2, color: '#e5484d' }, itemStyle: { color: '#e5484d' } },
        { name: '历史最坏一次', type: 'line', smooth: true, symbolSize: 4, data: w.path.map((p) => p.pct),
          lineStyle: { width: 2, color: '#3ba55d' }, itemStyle: { color: '#3ba55d' } },
      ],
    }, true);
  }

  $('#probeDetail').innerHTML = `
    <div class="hint" style="margin-top:8px">
      <div><b>历史最好</b>：${b ? `${b.strategy} · ${b.date} 起 ${r.n} 天 <span class="up">+${fmt(b.pct)}%</span>` : '—'}</div>
      <div><b>历史最坏</b>：${w ? `${w.strategy} · ${w.date} 起 ${r.n} 天 <span class="down">${fmt(w.pct)}%</span>` : '—'}</div>
      <div><b>当前触发</b>：${trig.length
        ? trig.map((t) => `${t.label}（${t.date}，${t.days_since} 个交易日前；样本 ${t.n} 次、中位 ${pct(t.median)}、胜率 ${fmt(t.win, 1)}%）`).join('；')
        : '没有任何策略在当前时点触发 —— 这只票眼下不处于这些形态里，上面的最好 / 最坏只是历史极值，不是当下的参考'}</div>
      <div><b>怎么读</b>：先看「混合中位数」和「p10～p90」定中枢与常态范围，再看「历史最好 / 最坏」知道极端能有多远；
        最后看「当前触发」——只有触发了的策略，那一行的分布才对「现在」有参考价值。</div>
    </div>`;
}

$('#probeBtn').onclick = () => loadProbe();
$('#seasonalX').onchange = loadSeasonal;
$('#seasonalY').onchange = loadSeasonal;
$('#seasonalMd').onchange = loadSeasonal;

/* ---------------- 抽签准确率：按年 / 按月（留一验证） ---------------- */
let ACC_ROWS = [];
let ACC_TOTAL = null;
let ACC_MATRIX = null;      // {axis: 'year'|'month', cols: [...], rows: [...]}
let ACC_COL = null;         // 矩阵模式点列头排序：null = 按该票整体准确率

const ACC_BUCKET_HEAD = `<tr><th>分组</th><th>样本</th><th>准确率</th><th>方向对</th><th>优于预测</th><th>同签</th>
      <th>实际均值</th><th>实际中位</th><th>预测均值</th><th>最好</th><th>最差</th><th>备注</th></tr>`;

function accSortKey(mode) {
  if (mode === 'n') return (a, b) => (b.n - a.n) || (b.rate - a.rate);
  if (mode === 'ret') return (a, b) => (Number(a.thin) - Number(b.thin)) || (b.avg_ret - a.avg_ret) || (b.n - a.n);
  // 默认：准确率优先，样本 < 5 的一律沉底（1/1 = 100% 说明不了什么）
  return (a, b) => (Number(a.thin) - Number(b.thin)) || (b.rate - a.rate) || (b.n - a.n);
}

function accCell(a) {
  if (!a) return '<td class="muted" style="text-align:center">—</td>';
  // 只有一条样本（按股票 × 年：该年那一次抽签）→ 直接给 ✓ / ✓优于预测 / ✗
  if (a.one) {
    const o = a.one;
    const ret = `${o.hold > 0 ? '+' : ''}${o.hold}%`;
    const pred = `${o.pred > 0 ? '+' : ''}${o.pred}%`;
    if (!o.hit) {
      return `<td style="text-align:center" title="${o.year}-${String(o.month).padStart(2, '0')} · 历史签 ${o.sign}（预测 ${pred}）→ 实际签 ${o.actual}（${ret}）· 没兑现">
        <span class="down" style="font-weight:700">✗</span></td>`;
    }
    return `<td style="text-align:center" title="${o.year}-${String(o.month).padStart(2, '0')} · 历史签 ${o.sign}（预测 ${pred}）→ 实际签 ${o.actual}（${ret}）· ${o.dir ? '方向对' : '没说对方向，但实际比预测好'}">
      <span class="${o.dir ? 'up' : ''}" style="font-weight:700;${o.dir ? '' : 'color:#e0b34d'}">✓</span></td>`;
  }
  const tone = a.rate >= 60 ? 'up' : (a.rate <= 40 ? 'down' : '');
  return `<td style="text-align:center" title="${a.hit}/${a.n} 命中 · 实际均值 ${a.avg_ret > 0 ? '+' : ''}${a.avg_ret}%">
    <span class="${tone}" style="font-weight:600">${a.rate}%</span>
    <span class="muted" style="font-size:10.5px"> ${a.hit}/${a.n}</span></td>`;
}

function renderAccMatrix() {
  const m = ACC_MATRIX;
  const axis = m.axis;
  const cols = m.cols.slice().reverse();   // 最新时间靠前，历史靠后
  const val = (r, c) => (r.cells[c] ? r.cells[c].rate : -999);
  const thin = (r) => Number(r.total.n < 5);      // 样本 < 5 的票沉底：1/1 = 100% 说明不了什么
  const rows = m.rows.slice().sort((a, b) => {
    if (ACC_COL != null) {
      return (thin(a) - thin(b)) || (val(b, ACC_COL) - val(a, ACC_COL)) || (b.total.rate - a.total.rate);
    }
    return (thin(a) - thin(b)) || (b.total.rate - a.total.rate) || (b.total.n - a.total.n);
  });
  $('#accHead').innerHTML = `<tr>
    <th class="acc-fix1">股票</th>
    <th class="acc-fix2" title="这只票在全部格子里的整体命中率（排序依据）">整体准确率</th>
    <th>样本</th>
    <th title="这只票所有窗口的实际收益均值 —— 准确率高但均值为负＝「没判错但也没赚」">实际均值</th>
    ${cols.map((c) => `<th style="text-align:center;cursor:pointer" data-col="${c}"
      title="点一下按这一${axis === 'year' ? '年' : '月'}的准确率排序">${axis === 'year' ? c : `${c} 月`}${ACC_COL === c ? ' ⇣' : ''}</th>`).join('')}
    <th>备注</th></tr>`;
  $('#accTable tbody').innerHTML = rows.map((r) => `<tr>
    <td class="acc-fix1" title="${r.code} ${r.name || ''}"><span class="muted" style="font-size:11px">${r.code}</span> ${r.name || ''}</td>
    <td class="acc-fix2" style="text-align:center"><b class="${r.total.rate >= 50 ? 'up' : 'down'}">${r.total.rate}%</b></td>
    <td style="text-align:center">${r.total.n}</td>
    <td class="${cls(r.total.avg_ret)}">${r.total.avg_ret > 0 ? '+' : ''}${r.total.avg_ret}%</td>
    ${cols.map((c) => accCell(r.cells[c])).join('')}
    <td class="muted" style="font-size:11px">${r.total.n < 5 ? '样本薄' : ''}${
  r.total.best ? ` 最好 ${r.total.best.who}` : ''}</td>
  </tr>`).join('');
  [...document.querySelectorAll('#accHead th[data-col]')].forEach((th) => {
    th.onclick = () => { ACC_COL = (ACC_COL === th.getAttribute('data-col') ? null : th.getAttribute('data-col')); renderAccMatrix(); };
  });
}

function renderAcc() {
  if (ACC_MATRIX) { renderAccMatrix(); return; }
  $('#accHead').innerHTML = ACC_BUCKET_HEAD;
  const rows = ACC_ROWS.slice().sort(accSortKey(($('#accSort') || {}).value || 'rate'));
  const body = $('#accTable tbody');
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="12" class="muted">还没有结果，点右上「算准确率」</td></tr>';
    return;
  }
  body.innerHTML = rows.map((r, i) => {
    const pp = (v) => `<span class="${cls(v)}">${v > 0 ? '+' : ''}${v}%</span>`;
    const rateCls = r.rate >= 50 ? 'up' : 'down';
    return `<tr>
      <td>${i + 1}. ${r.label}</td>
      <td>${r.n}</td>
      <td><b class="${rateCls}">${r.rate}%</b><span class="muted" style="font-size:11px"> ${r.hit}/${r.n}</span></td>
      <td>${r.dir}</td>
      <td>${r.beat_only}</td>
      <td>${r.same}</td>
      <td>${pp(r.avg_ret)}</td>
      <td>${pp(r.median_ret)}</td>
      <td>${pp(r.avg_pred)}</td>
      <td title="${r.best.who}">${pp(r.best.ret)}</td>
      <td title="${r.worst.who}">${pp(r.worst.ret)}</td>
      <td class="muted" style="font-size:11px">${r.thin ? '样本薄' : ''}</td>
    </tr>`;
  }).join('');
}

function renderAccSummary() {
  const t = ACC_TOTAL;
  const box = $('#accSummary');
  if (!t) { box.innerHTML = ''; return; }
  const met = (k, v, tone, title) => `<div class="metric"${title ? ` title="${title}"` : ''}><div class="k">${k}</div><div class="v ${tone || ''}" style="font-size:15px">${v}</div></div>`;
  let picks = '';
  if (ACC_MATRIX) {
    // 矩阵模式：给「最准 / 最不准的票」，只算样本够的票（样本 < 5 的不参赛）
    const solid = ACC_MATRIX.rows.filter((r) => r.total.n >= 5);
    const byRate = solid.slice().sort((a, b) => b.total.rate - a.total.rate);
    const best = byRate[0], worst = byRate[byRate.length - 1];
    picks = (best ? met(`最准的票：${best.name || best.code}`,
      `${best.total.rate}%<span class="muted" style="font-size:11px"> ${best.total.hit}/${best.total.n} · 均值 ${best.total.avg_ret > 0 ? '+' : ''}${best.total.avg_ret}%</span>`, 'up') : '')
      + (worst && worst !== best ? met(`最不准的票：${worst.name || worst.code}`,
        `${worst.total.rate}%<span class="muted" style="font-size:11px"> ${worst.total.hit}/${worst.total.n} · 均值 ${worst.total.avg_ret > 0 ? '+' : ''}${worst.total.avg_ret}%</span>`, 'down') : '');
  } else {
    const solid = ACC_ROWS.filter((r) => !r.thin);
    const byRate = solid.slice().sort((a, b) => b.rate - a.rate);
    const best = byRate[0], worst = byRate[byRate.length - 1];
    picks = (best ? met(`最准：${best.label}`, `${best.rate}%<span class="muted" style="font-size:11px"> ${best.n} 条 · 均值 ${best.avg_ret > 0 ? '+' : ''}${best.avg_ret}%</span>`, 'up') : '')
      + (worst ? met(`最不准：${worst.label}`, `${worst.rate}%<span class="muted" style="font-size:11px"> ${worst.n} 条 · 均值 ${worst.avg_ret > 0 ? '+' : ''}${worst.avg_ret}%</span>`, 'down') : '');
  }
  const sampleLabel = ACC_MATRIX && ACC_MATRIX.axis === 'year'
    ? '判定的样本（票 × 年，每年一次抽签）'
    : (ACC_MATRIX ? '判定的样本（票 × 月 × 年）' : '判定的样本（票 × 年 × 月）');
  box.innerHTML = [
    met(sampleLabel, t.n),
    met('总准确率', `${t.rate}%`, t.rate >= 50 ? 'up' : 'down',
      '命中＝方向对 或 实际 ≥ 历史均值（实际比预测更好也算）'),
    met('方向对 / 优于预测', `${t.dir} / ${t.beat_only}`),
    met('同签命中', `${t.same}（${t.n ? (t.same / t.n * 100).toFixed(1) : 0}%）`),
    met('实际均值 / 中位', `${t.avg_ret > 0 ? '+' : ''}${t.avg_ret}% / ${t.median_ret > 0 ? '+' : ''}${t.median_ret}%`),
    picks,
  ].join('');
}

async function loadAcc() {
  const btn = $('#accBtn');
  const group = ($('#accGroup') || {}).value || 'stock_year';
  const x = Math.max(0, Math.min(parseInt($('#accX').value || '0', 10) || 0, 20));
  const y = Math.max(0, Math.min(parseInt($('#accY').value || '3', 10) || 0, 20));
  const md = ($('#accMd').value || '').trim();
  const GROUP_LABEL = { stock_year: '按股票 × 年', stock_month: '按股票 × 月', year: '按年', month: '按月' };
  if (x + y === 0) { toast('x 和 y 不能同时为 0'); return; }
  btn.disabled = true; btn.textContent = '算…';
  try {
    const r = await api(`/api/seasonal/accuracy?x=${x}&y=${y}&group=${group}${md ? '&md=' + encodeURIComponent(md) : ''}`);
    if (!r || r.ok === false) {
      ACC_ROWS = []; ACC_TOTAL = null; ACC_MATRIX = null;
      renderAcc(); renderAccSummary();
      $('#accNote').innerHTML = (r && r.error) || '算不了';
      return;
    }
    ACC_MATRIX = (r.rows && r.rows.length) ? { axis: r.axis || 'year', cols: r.cols || [], rows: r.rows } : null;
    ACC_ROWS = r.buckets || [];
    ACC_TOTAL = r.total || null;
    ACC_COL = null;
    if ($('#accSort')) $('#accSort').disabled = !!ACC_MATRIX;
    const stale = r.data_last && r.data_last !== r.today
      ? ` · <b style="color:#e0b34d">本地 K 线最新到 ${r.data_last}</b>` : '';
    $('#accMeta').innerHTML = `（${r.md} · 前 ${r.x} 天买 → 后 ${r.y} 天卖 · ${GROUP_LABEL[group] || group} · ${r.codes} 只 · 判了 ${ACC_TOTAL ? ACC_TOTAL.n : 0} 条，跳过 ${r.skipped} 条样本不足${stale}）`;
    renderAccSummary(); renderAcc();
    $('#accNote').innerHTML = (r.note || '').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
      + '<br><b style="color:#e0b34d">准确率高 ≠ 能赚钱</b>：命中含「优于预测」这条通道，'
      + '预测本来就亏（历史均值为负）时，实际亏得更少也算命中。判断能不能买，必须同时看'
      + '「实际均值 / 中位」两列，别只看准确率。';
  } catch (e) {
    ACC_ROWS = []; ACC_TOTAL = null; ACC_MATRIX = null; renderAcc(); renderAccSummary();
    $('#accNote').textContent = `算不了：${e.message || e}`;
  } finally {
    btn.disabled = false; btn.textContent = '算准确率';
  }
}

$('#accBtn').onclick = loadAcc;
$('#accSort').onchange = renderAcc;
$('#accGroup').onchange = () => { ACC_ROWS = []; ACC_TOTAL = null; ACC_MATRIX = null; ACC_COL = null; renderAcc(); renderAccSummary(); loadAcc(); };

/* ---------------- 自动抽：未来 N 天 × 持有 y 天，全扫一遍挑签最好的 ---------------- */
let AUTOPICK_ROWS = [];
let AUTOPICK_POOL = [];
let autoPick = '';

const autoSortMode = () => (($('#autoSort') || {}).value || 'median');

/* 与后端 /api/seasonal/auto 的排序键逐条对齐（切换排序只在前端重排，不重扫）：
   median＝中位数 → 样本是否够 5 年 → 胜率 → 均值
   date  ＝买入日先后 → 同一天按中位数 → 样本是否够 5 年 → 胜率（样本不足只在本日内沉后，不打乱日期顺序） */
function autoKey(b, mode, ok) {
  if (!ok || !b) return [1, '9999-99-99', 1, 999, 0, 999];
  if (mode === 'date') {
    return [0, b.date || '9999-99-99', b.n < 5 ? 1 : 0, -b.median_hold, -b.win_rate, 0];
  }
  return [0, '', b.n < 5 ? 1 : 0, -b.median_hold, -b.win_rate, -b.avg_hold];
}
function cmpKey(a, b) {
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return 0;
}
const sortAutoItems = (rows) => {
  const m = autoSortMode();
  return rows.slice().sort((x, y) => cmpKey(autoKey(x.best, m, x.ok), autoKey(y.best, m, y.ok)));
};
const sortAutoPool = (pool) => {
  const m = autoSortMode();
  return pool.slice().sort((x, y) => cmpKey(autoKey(x, m, true), autoKey(y, m, true)));
};
/* 明细（该票前 6 个组合）也跟随排序方式：按日期时改成日子先后 → 同一天持有天数短的在前 */
function orderAutoTop(rows) {
  if (autoSortMode() !== 'date') return rows;
  return rows.slice().sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : a.y - b.y));
}

const buyLabel = (c) => `${c.date.slice(5)} 周${c.weekday}<span class="muted" style="font-size:11px"> +${c.days_ahead}天</span>`;

/* 近 5 年一栏：没有足够样本就给「—」，不拿 3 年以下硬凑 */
function r5Cell(r5) {
  if (!r5) return '<span class="muted">—</span>';
  return `${signPct(r5.avg)}<span class="muted" style="font-size:11px"> ${r5.win}%（${r5.n}年）</span>`;
}
/* 最大单年：把最夸张那一年点出来，让人看到均值是被谁拉的 */
function maxCell(c) {
  if (c.max_hold == null) return '<span class="muted">—</span>';
  const tag = c.max_hold >= 40 ? ' <span style="color:#e0b34d;font-size:11px">拉均值</span>' : '';
  return `${signPct(c.max_hold)}<span class="muted" style="font-size:11px"> ${c.max_year}${tag}</span>`;
}
/* 最小单年：哪个年份跌得最狠——它和「最大单年」一起看，才知道均值为什么不可信 */
function minCell(c) {
  if (c.min_hold == null) return '<span class="muted">—</span>';
  const tag = c.min_hold <= -25 ? ' <span style="color:#e0b34d;font-size:11px">压均值</span>' : '';
  return `${signPct(c.min_hold)}<span class="muted" style="font-size:11px"> ${c.min_year}${tag}</span>`;
}

function renderAutoDetail(code) {
  const box = $('#autoDetail');
  const r = AUTOPICK_ROWS.find((x) => x.code === code);
  if (!r || !r.ok) { box.innerHTML = ''; return; }
  const rows = orderAutoTop(r.top || []);
  box.innerHTML = `
    <div class="card-head" style="margin-top:14px;font-size:13px">
      ${r.name}（${r.code}）· 未来 ${r.scanned.days} 天里中位数最高的前 ${rows.length} 个组合${
        autoSortMode() === 'date' ? '<span class="muted">（此处按买入日先后重排，同一天持有短的在前）</span>' : ''}
      <span class="muted">扫了 ${r.scanned.combos} 个组合，${r.scanned.usable} 个有 ≥3 年样本
      · 跳过 ${r.scanned.skipped_weekend} 个周末日</span>
    </div>
    <div class="table-wrap"><table class="tbl-compact"><thead><tr>
      <th>买入日</th><th>持有卖出</th><th>签</th><th>样本(年)</th><th>持有均值</th><th>胜率</th>
      <th>中位数</th><th>最大单年</th><th>最小单年</th><th>锚点平均偏移</th><th>停牌排除</th>
    </tr></thead><tbody>${rows.map((c) => `<tr>
      <td>${buyLabel(c)}</td>
      <td>+${c.y} 个交易日后</td>
      <td>${signTag(c.sign)}</td>
      <td>${c.n}</td>
      <td>${signPct(c.avg_hold)}</td>
      <td>${c.win_rate}%<span class="muted" style="font-size:11px"> ${c.up_years}赚/${c.n - c.up_years}亏</span></td>
      <td>${signPct(c.median_hold)}</td>
      <td>${maxCell(c)}</td>
      <td>${minCell(c)}</td>
      <td>${c.anchor_gap_avg == null ? '—' : c.anchor_gap_avg + ' 天'}</td>
      <td class="muted" style="font-size:11px">${(c.gap_skip || []).length ? c.gap_skip.join('、') : '—'}</td>
    </tr>`).join('')}</tbody></table></div>
    <div class="hint" style="margin-top:6px;color:#8b9bb4">${r.note || ''}</div>`;
}

/* 两张表 + 明细统一由这里渲染：切换排序只在本地重排，不重新扫 */
function renderAutoTables() {
  if (!AUTOPICK_ROWS.length) return;
  const mode = autoSortMode();
  const pool = sortAutoPool(AUTOPICK_POOL);
  const shown = pool.slice(0, 15);
  const rows = sortAutoItems(AUTOPICK_ROWS);
  $('#autoPoolNote').innerHTML = pool.length
    ? `共 ${pool.length} 条（每只票一条：取它自己的最佳组合）· 显示前 ${shown.length} 条${
        mode === 'date' ? ' · 已按买入日先后，同一天多只票会连在一起' : ''}`
    : '没有可用组合';
  $('#autoPoolTable tbody').innerHTML = shown.map((c, i) => `<tr>
      <td>${i + 1}</td>
      <td class="code-cell" data-code="${c.code}" data-name="${c.name}">${c.code}</td>
      <td>${c.name}</td>
      <td>${buyLabel(c)}</td>
      <td>+${c.y} 日</td>
      <td>${signTag(c.sign)}</td>
      <td>${c.n}</td>
      <td>${signPct(c.median_hold)}</td>
      <td>${signPct(c.avg_hold)}</td>
      <td>${c.win_rate}%</td>
      <td>${maxCell(c)}</td>
      <td>${minCell(c)}</td>
      <td>${r5Cell(c.recent5)}</td>
    </tr>`).join('');

  $('#autoTable tbody').innerHTML = rows.map((it) => {
    if (!it.ok || !it.best) {
      return `<tr><td class="code-cell" data-code="${it.code}" data-name="${it.name}">${it.code}</td>
          <td>${it.name}</td><td colspan="10" style="color:#8b9bb4">${it.msg || '扫不出可用组合'}</td></tr>`;
    }
    const b = it.best;
    return `<tr class="autopick-row" data-code="${it.code}">
        <td class="code-cell" data-code="${it.code}" data-name="${it.name}">${it.code}</td>
        <td>${it.name}</td>
        <td><b>${buyLabel(b)}</b></td>
        <td>+${b.y} 个交易日</td>
        <td>${signTag(b.sign)}</td>
        <td>${b.n}</td>
        <td>${signPct(b.median_hold)}</td>
        <td>${signPct(b.avg_hold)}</td>
        <td>${b.win_rate}%<span class="muted" style="font-size:11px"> ${b.up_years}赚/${b.n - b.up_years}亏</span></td>
        <td>${maxCell(b)}</td>
        <td>${minCell(b)}</td>
        <td>${r5Cell(b.recent5)}</td>
      </tr>`;
  }).join('');

  $$('#autoTable .code-cell, #autoPoolTable .code-cell').forEach((td) => td.onclick = (e) => {
    e.stopPropagation();
    autoPick = td.dataset.code;
    selectCode(td.dataset.code, td.dataset.name);
  });
  $$('#autoTable tr.autopick-row').forEach((tr) => tr.onclick = () => {
    autoPick = tr.dataset.code;
    $$('#autoTable tr.autopick-row').forEach((x2) => x2.classList.toggle('picked', x2 === tr));
    renderAutoDetail(tr.dataset.code);
  });
  if (autoPick && AUTOPICK_ROWS.some((x2) => x2.code === autoPick)) renderAutoDetail(autoPick);
  else $('#autoDetail').innerHTML = '';
}

async function loadAutoPick() {
  const btn = $('#autoBtn');
  const days = Math.max(5, Math.min(parseInt($('#autoDays').value || '30', 10) || 30, 60));
  const ymax = Math.max(1, Math.min(parseInt($('#autoYmax').value || '15', 10) || 15, 20));
  btn.disabled = true; btn.textContent = '扫描中…';
  try {
    const r = await api(`/api/seasonal/auto?days=${days}&ymax=${ymax}`);
    AUTOPICK_ROWS = r.items || [];
    AUTOPICK_POOL = r.pool || [];
    $('#autoMeta').textContent = `（${r.today} ${r.clock} 起算，未来 ${r.days} 天 × 持有 1~${r.ymax} 个交易日）`;
    $('#autoScanInfo').textContent = r.combos ? `共扫 ${r.combos} 个组合 · ${r.ok_count}/${AUTOPICK_ROWS.length} 只有结论` : '';

    if (!AUTOPICK_ROWS.length) {
      $('#autoPoolTable tbody').innerHTML = '';
      $('#autoTable tbody').innerHTML = '';
      $('#autoPoolNote').textContent = r.error || '自选股是空的';
      $('#autoDetail').innerHTML = '';
      return;
    }

    renderAutoTables();
  } catch (e) {
    toast('自动抽失败：' + e.message);
  } finally {
    btn.disabled = false; btn.textContent = '开始扫';
  }
}
$('#autoBtn').onclick = loadAutoPick;
$('#autoDays').onchange = loadAutoPick;
$('#autoYmax').onchange = loadAutoPick;
/* 排序切换：中位数优先（默认） / 买入日先后；点表头「买入日」也能切 */
function syncAutoSortTip() {
  const onDate = autoSortMode() === 'date';
  $$('.th-sort-date').forEach((th) => {
    th.title = onDate ? '当前：按买入日先后 · 点击改回中位数优先' : '当前：按中位数优先 · 点击改成买入日先后';
  });
  const h = $('#autoSortHint');
  if (h) {
    h.textContent = onDate
      ? '当前按买入日先后（同一天再按中位数）'
      : '当前按中位数优先';
  }
}
$('#autoSort').onchange = () => { renderAutoTables(); syncAutoSortTip(); };
$$('.th-sort-date').forEach((th) => th.onclick = () => {
  const sel = $('#autoSort');
  sel.value = autoSortMode() === 'date' ? 'median' : 'date';
  sel.onchange();
});
syncAutoSortTip();

$('#scSub2Back').onclick = () => renderRankAll();

/* ---------------- 产业链关联图谱（行情页：当前标的 ↔ 上下游关联股） ---------------- */
const CM_CAT = ['中心', '原材料', '生产', '销售或服务', '同业'];
const CM_COLOR = { '中心': '#ffd166', '原材料': '#d69e4a', '生产': '#508cdc', '销售或服务': '#46be8c', '同业': '#9aa7b8' };
let cmChart = null;
let cmLast = null;
let cmBusy = '';
let cmTimer = null;
let CM_WATCH = [];
let cmMode = 'real';

/* 真实披露口径的三种关系：上游 / 下游 / 合作，各占一列 */
const REL_KIND = {
  supplier: { cn: '上游供应商', color: '#d69e4a', stage: '原材料' },
  client: { cn: '下游客户', color: '#46be8c', stage: '销售或服务' },
  partner: { cn: '合作关系', color: '#788cdc', stage: '生产' },
  none: { cn: '方向不明', color: '#9aa7b8', stage: '生产' },
};

function cmAutoOn() { const c = $('#cmAuto'); return !c || c.checked; }

/* 行情页切股票后自动重建图谱；只在这一张卡片可见时干活 */
function maybeChainMap() {
  const card = $('#chainMapCard');
  if (!card) return;
  if (!cmAutoOn()) { markCmStale(); return; }
  clearTimeout(cmTimer);
  cmTimer = setTimeout(() => runChainMap(cur.code, { quiet: true }), 200);
}

/* 关了「跟随当前标的」时，换了票要让图谱自己说清楚它还是旧中心，别让人误读 */
function markCmStale() {
  const h = $('#cmHint');
  if (!h || !cmLast || !cmLast.center) return;
  if (cmLast.center.code === cur.code) return;
  if (h.dataset.stale === '1') return;
  h.dataset.stale = '1';
  h.insertAdjacentHTML('beforeend',
    ` <span style="color:#e0b064">· 当前标的已切到 ${cur.code} ${cur.name || ''}，点「重新生成」更新</span>`);
}

/* 图谱下拉 = 当前标的 + 自选股（当前标的可能不在自选里） */
async function refreshCmCodeOptions(keep) {
  const box = $('#cmCode');
  if (!box) return;
  try { CM_WATCH = (await api('/api/watchlist')).items || []; } catch (e) { /* 拉不到就沿用旧列表 */ }
  const list = [{ code: cur.code, name: cur.name }].concat(CM_WATCH.filter((x) => x.code !== cur.code));
  const want = keep || box.value || cur.code;
  box.innerHTML = list.map((x) => `<option value="${x.code}">${x.code} ${x.name}</option>`).join('');
  if (list.some((x) => x.code === want)) box.value = want;
  else { box.value = cur.code; }
}

function ensureCmOption(code, name) {
  const box = $('#cmCode');
  if (!box || !code) return;
  if (!box.querySelector(`option[value="${code}"]`)) {
    const o = document.createElement('option');
    o.value = code; o.textContent = `${code} ${name || ''}`;
    box.appendChild(o);
  }
  box.value = code;
}

/* 口径分发：real=真实披露 / industry=行业推演 / both=叠加对照 */
function cmBtnOn(txt) {
  const b = $('#cmRunBtn');
  if (!b) return;
  if (!b.dataset.def) b.dataset.def = b.textContent;
  b.disabled = true; b.textContent = txt;
}
function cmBtnOff() {
  const b = $('#cmRunBtn');
  if (!b) return;
  b.disabled = false; b.textContent = b.dataset.def || '重新生成';
}

async function runChainMap(code, opts = {}) {
  const c = code || cur.code;
  if (!c) { if (!opts.quiet) toast('先选一只票'); return; }
  const mode = opts.mode || cmMode;
  if (mode === 'industry') return runIndustryMap(c, opts);
  if (mode === 'both') return runBothMap(c, opts);
  return runRealMap(c, opts);
}

/* 真实披露口径：/api/relations（每边带原文证据） */
async function runRealMap(code, opts = {}) {
  const c = code || cur.code;
  if (!c) return;
  if (cmBusy === 'real:' + c) return;
  cmBusy = 'real:' + c;
  cmBtnOn(opts.deep ? '深挖中…' : '生成中…');
  delete $('#cmHint').dataset.stale;
  $('#cmHint').textContent = opts.deep ? '抓公告正文并抽证据（约 10-25 秒，可能被限流）…'
    : '取 F10 披露文本并抽证据…';
  try {
    const q = `/api/relations?code=${c}` + (opts.deep ? '&deep=1&refresh=1' : '');
    const d = await api(q);
    if (d.error) { $('#cmHint').textContent = d.error; if (!opts.quiet) toast(d.error); return; }
    cmLast = d;
    ensureCmOption(d.center.code, d.center.name);
    renderRelGraph(d, null);
    renderRelTable(d);
    const st = d.stats || {};
    $('#cmHint').textContent = `${d.center.name}·${d.center.industry}（${d.center.stage}）`
      + `｜真实披露 ${(d.edges || []).length} 条（上游 ${st.supplier || 0} / 合作 ${st.partner || 0}`
      + ` / 下游 ${st.client || 0}${st.none ? ` / 方向不明 ${st.none}` : ''}）`
      + `｜来源 ${(d.sources || []).join('+') || '—'} ${d.fetched_at || ''}`
      + (d.manual ? `｜人工录入 ${d.manual} 条` : '')
      + (d.notice_at ? `｜公告深挖 ${d.notice_at}` : '')
      + (d.notice_stop ? `｜${d.notice_stop}` : '')
      + (d.notes && d.notes.length ? `｜${d.notes.join('；')}` : '');
  } catch (e) {
    $('#cmHint').textContent = '生成失败：' + e.message;
    if (!opts.quiet) toast('生成失败：' + e.message);
  } finally {
    cmBusy = '';
    cmBtnOff();
  }
}

/* 叠加对照：真实披露为主线，行业推演的节点作为灰底背景，一眼看出「真实几条 vs 结构上该有谁」 */
async function runBothMap(code, opts = {}) {
  const c = code || cur.code;
  if (!c) return;
  if (cmBusy === 'both:' + c) return;
  cmBusy = 'both:' + c;
  cmBtnOn('对照中…');
  delete $('#cmHint').dataset.stale;
  $('#cmHint').textContent = '同时取真实披露与行业推演…';
  try {
    const [rel, ind] = await Promise.all([
      api(`/api/relations?code=${c}`),
      api(`/api/chainmap?code=${c}&n=${$('#cmN').value}&days=${$('#cmDays').value}`),
    ]);
    if (rel.error) { $('#cmHint').textContent = rel.error; return; }
    cmLast = rel;
    ensureCmOption(rel.center.code, rel.center.name);
    renderRelGraph(rel, ind.error ? null : ind);
    renderRelTable(rel);
    const st = rel.stats || {};
    const indN = ind.error ? 0 : ((ind.groups || []).reduce((a, g) => a + (g.stocks || []).length, 0)
      + (((ind.peers || {}).stocks) || []).length);
    $('#cmHint').textContent = `${rel.center.name}·${rel.center.industry}（${rel.center.stage}）`
      + `｜真实披露 ${(rel.edges || []).length} 条（上游 ${st.supplier || 0} / 合作 ${st.partner || 0} / 下游 ${st.client || 0}）`
      + `｜行业推演 ${indN} 只（灰点，仅结构位置，不是订单）`
      + `｜来源 ${(rel.sources || []).join('+') || '—'} ${rel.fetched_at || ''}`
      + (ind.error ? `｜推演失败：${ind.error}` : '');
  } catch (e) {
    $('#cmHint').textContent = '生成失败：' + e.message;
    if (!opts.quiet) toast('生成失败：' + e.message);
  } finally {
    cmBusy = '';
    cmBtnOff();
  }
}

async function runIndustryMap(code, opts = {}) {
  const c = code || cur.code;
  if (!c) { if (!opts.quiet) toast('先选一只票'); return; }
  if (cmBusy === c) return;            // 同一只票正在算，别叠请求
  cmBusy = c;
  cmBtnOn('生成中…');
  delete $('#cmHint').dataset.stale;
  $('#cmHint').textContent = '取 K 线 + 算相关性…';
  try {
    const d = await api(`/api/chainmap?code=${c}&n=${$('#cmN').value}&days=${$('#cmDays').value}`);
    if (d.error) { $('#cmHint').textContent = d.error; if (!opts.quiet) toast(d.error); return; }
    cmLast = d;
    ensureCmOption(d.center.code, d.center.name);
    renderChainGraph(d);
    renderChainTable(d);
    const p = d.params;
    $('#cmHint').textContent = `${d.center.name}·${d.center.industry}（${d.center.stage}）`
      + `｜行业推演（非订单）：链 ${(d.center.chains || []).map((x) => x.name).join('/') || '无'}`
      + `｜窗口 ${p.start.slice(2)}~${p.end}（${p.days} 日）｜每行业 ${p.n} 只`
      + (d.notes && d.notes.length ? `｜${d.notes.join('；')}` : '');
  } catch (e) {
    $('#cmHint').textContent = '生成失败：' + e.message;
    if (!opts.quiet) toast('生成失败：' + e.message);
  } finally {
    cmBusy = '';
    cmBtnOff();
  }
}

function renderChainGraph(d) {
  if (!window.echarts) { $('#cmHint').textContent = 'ECharts 未加载'; return; }
  const box = $('#cmGraph');
  if (!cmChart) { cmChart = echarts.init(box); window.addEventListener('resize', () => cmChart && cmChart.resize()); }
  const W = Math.max(box.clientWidth || 900, 640);
  const H = Math.max(box.clientHeight || 480, 380);
  const c = d.center;
  const colX = { '原材料': W * 0.12, '生产': W * 0.5, '销售或服务': W * 0.88 };

  // 同 code 只留一个节点：先放三段（带 via），再补同业；中心最后覆盖
  const seen = new Map();
  const add = (p, cat) => { if (!p || !p.code || seen.has(p.code)) return; seen.set(p.code, { p, cat }); };
  d.groups.forEach((g) => (g.stocks || []).forEach((p) => add(p, CM_CAT.indexOf(g.stage))));
  ((d.peers || {}).stocks || []).forEach((p) => add(p, 4));

  // 按段分列排布：每列内自上而下均匀铺开，中心票落在自己的段位上
  const cols = { '原材料': [], '生产': [], '销售或服务': [] };
  seen.forEach(({ p, cat }, code) => {
    const st = p.stage || c.stage;
    (cols[st] || cols[c.stage] || cols['生产']).push({ p, cat, code });
  });
  const nodes = [];
  const links = [];
  const mk = (p, cat, isCenter, x, y) => ({
    name: p.code, code: p.code, short: p.name, ind: p.industry, stage: p.stage,
    mkt: p.mktcap, ret: p.ret, corr: p.corr, via: p.via, category: cat, x, y,
    symbolSize: isCenter ? 54 : Math.max(11, Math.min(32, Math.sqrt(Math.max(p.mktcap || 0, 1)) * 0.9)),
    label: { show: true, position: x > W * 0.7 ? 'left' : 'right', color: '#cfdcec',
             fontSize: isCenter ? 13 : 10, fontWeight: isCenter ? 600 : 400,
             formatter: () => p.name },
    itemStyle: { color: CM_COLOR[CM_CAT[cat]], borderColor: isCenter ? '#fff6d0' : 'rgba(255,255,255,.55)',
                 borderWidth: isCenter ? 2.5 : 1 },
  });
  Object.keys(cols).forEach((st) => {
    const arr = cols[st];
    if (st === c.stage) arr.unshift({ p: c, cat: 0, code: c.code, center: true });
    const k = arr.length;
    // 一列挤太多就拆成两小列（左右各偏一点），避免圆圈叠成一串；
    // 行数多时整体缩小圆点与字号，标签仍能看清
    const sub = k > 9 ? 2 : 1;
    const rows = Math.ceil(k / sub);
    const stepX = Math.min(W * 0.055, 78);
    const top = 70;
    const bottom = H - 44;
    const dense = rows > 10 ? 0.72 : 1;
    arr.forEach((it, i) => {
      const s = i % sub;
      const r = Math.floor(i / sub);
      const x = colX[st] + (sub === 2 ? (s === 0 ? -stepX : stepX) : 0);
      const y = rows === 1 ? (top + bottom) / 2 : top + (r * (bottom - top)) / (rows - 1);
      const node = mk(it.p, it.cat, !!it.center, x, y);
      if (!it.center) {
        node.symbolSize = Math.max(8, node.symbolSize * dense);
        node.label.fontSize = 9.5;
      }
      nodes.push(node);
      if (it.center) return;
      const corr = it.p.corr;
      links.push({
        source: c.code, target: it.p.code, value: corr,
        lineStyle: {
          width: 0.6 + Math.abs(corr || 0) * 4.2,
          opacity: 0.45,
          curveness: 0.12,
          color: CM_COLOR[CM_CAT[it.cat]],
          type: (corr || 0) < 0 ? 'dashed' : 'solid',
        },
      });
    });
  });

  // 三列标题（段位 + 只数），让「原材料 → 生产 → 销售或服务」的链一眼看出
  const stageTitle = (st, cn) => ({
    type: 'text', left: colX[st] - 60, top: 6, silent: true,
    style: { text: `${st}  ${cn} 只`, fill: CM_COLOR[st], fontSize: 12, fontWeight: 600 },
  });
  const countOf = (st) => nodes.filter((n) => n.stage === st).length;

  cmChart.setOption({
    backgroundColor: 'transparent',
    graphic: [
      stageTitle('原材料', countOf('原材料')),
      stageTitle('生产', countOf('生产')),
      stageTitle('销售或服务', countOf('销售或服务')),
    ],
    tooltip: {
      confine: true,
      formatter: (o) => {
        if (o.dataType === 'edge') return `相关性 ${o.data.value == null ? '无' : o.data.value}`;
        const x = o.data;
        return `<b>${x.short}</b> ${x.code}<br>${x.ind} · ${x.stage}`
          + `${x.via ? `<br>关系：${x.via}` : '<br>中心标的'}`
          + `<br>总市值 ${x.mkt == null ? '—' : x.mkt.toFixed(0)} 亿`
          + `<br>区间涨跌 ${x.ret == null ? '—' : x.ret + '%'}`
          + `${x.corr == null ? '' : `<br>相关性 ${x.corr}`}`;
      },
    },
    legend: { data: CM_CAT, textStyle: { color: '#8b9bb4', fontSize: 11 }, bottom: 2, left: 'center', itemGap: 14 },
    series: [{
      type: 'graph', layout: 'none', roam: true, draggable: true,
      categories: CM_CAT.map((n) => ({ name: n, itemStyle: { color: CM_COLOR[n] } })),
      data: nodes, links,
      emphasis: { focus: 'adjacency', lineStyle: { opacity: 0.95 } },
      labelLayout: { hideOverlap: true },
      edgeSymbol: ['none', 'none'],
      lineStyle: { color: 'source' },
    }],
  }, true);
  cmChart.off('click');
  cmChart.on('click', (o) => {
    if (o.dataType !== 'node') return;
    if (o.data.code === d.center.code) { selectCode(o.data.code, o.data.short); return; }
    runChainMap(o.data.code);   // 点节点继续下钻
  });
}

/* ---- 真实披露图谱：上游供应商 / 合作关系 / 下游客户 三列，边带关系类型 ---- */
function renderRelGraph(rel, ind) {
  if (!window.echarts) { $('#cmHint').textContent = 'ECharts 未加载'; return; }
  const box = $('#cmGraph');
  if (!cmChart) { cmChart = echarts.init(box); window.addEventListener('resize', () => cmChart && cmChart.resize()); }
  const W = Math.max(box.clientWidth || 900, 640);
  const H = Math.max(box.clientHeight || 480, 380);
  const c = rel.center;
  const edges = rel.edges || [];
  const colX = { '原材料': W * 0.13, '生产': W * 0.5, '销售或服务': W * 0.87 };
  const nodes = [];
  const links = [];

  // 背景层：行业推演（只有结构位置，不做关系结论）
  if (ind && !ind.error) {
    const bg = [];
    (ind.groups || []).forEach((g) => (g.stocks || []).forEach((p) => {
      if (!edges.some((e) => e.code === p.code)) bg.push({ p, st: p.stage || '生产' });
    }));
    ((ind.peers || {}).stocks || []).forEach((p) => {
      if (!edges.some((e) => e.code === p.code)) bg.push({ p, st: p.stage || '生产' });
    });
    const byCol = { '原材料': [], '生产': [], '销售或服务': [] };
    bg.forEach((x) => (byCol[x.st] || byCol['生产']).push(x));
    Object.keys(byCol).forEach((st) => {
      const arr = byCol[st];
      const n = arr.length;
      const mid = st === '生产';
      arr.forEach((x, i) => {
        const top = mid ? 158 : 96;
        const y = n === 1 ? (top + H - 60) / 2 : top + (i * (H - 60 - top)) / (n - 1);
        nodes.push({
          name: x.p.code, code: x.p.code, short: x.p.name, ind: x.p.industry, stage: st,
          mkt: x.p.mktcap, corr: x.p.corr, ret: x.p.ret, kind: 'ind',
          category: 4, x: colX[st] + (n > 6 ? ((i % 2) ? (mid ? 96 : 62) : (mid ? -96 : -62)) : 0),
          y, symbolSize: 11, label: { show: false },
          itemStyle: { color: 'rgba(154,167,184,.55)', borderColor: 'rgba(154,167,184,.35)', borderWidth: 1 },
        });
        links.push({ source: c.code, target: x.p.code, value: 0,
          lineStyle: { width: 0.5, opacity: 0.14, color: '#9aa7b8', type: 'dotted', curveness: 0.1 } });
      });
    });
  }

  // 中心
  nodes.push({
    name: c.code, code: c.code, short: c.name, ind: c.industry, stage: c.stage, kind: 'center',
    category: 0, x: colX['生产'], y: 46, symbolSize: 46,
    label: { show: true, position: 'bottom', color: '#ffe9a8', fontSize: 13, fontWeight: 600,
             formatter: () => c.name },
    itemStyle: { color: CM_COLOR['中心'], borderColor: '#fff6d0', borderWidth: 2.5 },
  });

  // 真实关系：按关系类型落三列
  const cols = { '原材料': [], '生产': [], '销售或服务': [] };
  edges.forEach((e) => (cols[(REL_KIND[e.kind] || REL_KIND.none).stage]).push(e));
  let idx = 1;
  Object.keys(cols).forEach((st) => {
    const arr = cols[st];
    const n = arr.length;
    arr.forEach((e, i) => {
      const top = st === '生产' ? 132 : 70;
      const y = n === 1 ? (top + H - 60) / 2 : top + (i * (H - 60 - top)) / (n - 1);
      const k = REL_KIND[e.kind] || REL_KIND.none;
      nodes.push({
        name: e.code, code: e.code, short: e.name || e.code, ind: e.industry, stage: e.stage,
        mkt: e.mktcap, pct: e.pct, kind: e.kind, ev: e.evidence, src: e.source, rep: e.report_date,
        category: st === '原材料' ? 1 : (st === '销售或服务' ? 3 : 2),
        x: colX[st], y,
        symbolSize: Math.max(16, Math.min(30, Math.sqrt(Math.max(e.mktcap || 1, 1)) * 0.7)),
        label: { show: true, position: st === '销售或服务' ? 'left' : 'right',
                 color: '#d7e2f0', fontSize: 10.5, formatter: () => e.name || e.code },
        itemStyle: { color: k.color, borderColor: 'rgba(255,255,255,.6)', borderWidth: 1.2 },
      });
      links.push({
        source: c.code, target: e.code, value: k.cn,
        lineStyle: { width: 1.8, opacity: 0.7, color: k.color, curveness: 0.08, type: 'solid' },
        label: { show: true, formatter: k.cn, color: k.color, fontSize: 9.5 },
      });
      idx += 1;
    });
  });

  const stageTitle = (st, txt, color) => ({
    type: 'text', left: colX[st] - 58, top: 6, silent: true,
    style: { text: txt, fill: color, fontSize: 12, fontWeight: 600 },
  });
  const cnt = (st) => edges.filter((e) => (REL_KIND[e.kind] || REL_KIND.none).stage === st).length;

  const cats = ['中心', '上游供应商', '合作关系', '下游客户', '行业推演(灰)'];
  const catColor = { '中心': CM_COLOR['中心'], '上游供应商': '#d69e4a', '合作关系': '#788cdc',
                     '下游客户': '#46be8c', '行业推演(灰)': 'rgba(154,167,184,.55)' };

  cmChart.setOption({
    backgroundColor: 'transparent',
    graphic: [
      stageTitle('原材料', `上游供应商  ${cnt('原材料')} 家`, '#d69e4a'),
      stageTitle('生产', `合作关系  ${cnt('生产')} 家`, '#788cdc'),
      stageTitle('销售或服务', `下游客户  ${cnt('销售或服务')} 家`, '#46be8c'),
    ],
    tooltip: {
      confine: true,
      formatter: (o) => {
        if (o.dataType === 'edge') return o.data.value || '';
        const x = o.data;
        if (x.kind === 'center') {
          return `<b>${x.short}</b> ${x.code}<br>${x.ind || ''} · ${x.stage || ''}`;
        }
        if (x.kind === 'ind') {
          return `<b>${x.short}</b> ${x.code}<br><span style="color:#9aa7b8">行业推演灰点（非订单）</span>`
            + `<br>${x.ind || '—'} · ${x.stage || ''}`
            + `${x.corr == null ? '' : `<br>与中心相关性 ${x.corr}`}`
            + `${x.ret == null ? '' : `<br>窗口涨幅 ${x.ret}%`}`;
        }
        const k = REL_KIND[x.kind] || REL_KIND.none;
        return `<b>${x.short}</b> ${x.code}<br>${x.ind || '—'}${x.stage ? ` · ${x.stage}` : ''}`
          + `<br><span style="color:${k.color}">${k.cn}</span>`
          + `${x.mkt == null ? '' : `<br>总市值 ${x.mkt} 亿`}`
          + `${x.pct == null ? '' : `<br>当日 ${x.pct}%`}`
          + `${x.ev ? `<br><span style="color:#9fb0c6">原文：</span>${x.ev}` : ''}`
          + `${x.src ? `<br><span style="color:#9fb0c6">来源：</span>${x.src}` : ''}`;
      },
    },
    legend: { data: cats, textStyle: { color: '#8b9bb4', fontSize: 11 }, bottom: 2, left: 'center', itemGap: 14 },
    series: [{
      type: 'graph', layout: 'none', roam: true, draggable: true,
      categories: cats.map((n) => ({ name: n, itemStyle: { color: catColor[n] } })),
      data: nodes, links,
      emphasis: { focus: 'adjacency', lineStyle: { opacity: 0.95 } },
      labelLayout: { hideOverlap: true },
      edgeSymbol: ['none', 'none'],
      lineStyle: { color: 'source' },
    }],
  }, true);
  cmChart.off('click');
  cmChart.on('click', (o) => {
    if (o.dataType !== 'node') return;
    if (o.data.code === rel.center.code) { selectCode(o.data.code, o.data.short); return; }
    runChainMap(o.data.code, { mode: 'real' });
  });
}

function renderRelTable(rel) {
  const cols = [['code', '代码'], ['name', '名称'], ['industry', '行业'], ['stage', '链位'],
                ['kindcn', '关系'], ['mktcap', '市值(亿)'], ['pct', '当日%'], ['evidence', '原文证据'], ['source', '来源']];
  $('#cmTable thead').innerHTML = '<tr>' + cols.map(([k, t]) => `<th>${t}</th>`).join('') + '</tr>';
  const edges = (rel.edges || []).slice().sort((a, b) => {
    const ord = { supplier: 0, partner: 1, client: 2, none: 3 };
    return (ord[a.kind] ?? 9) - (ord[b.kind] ?? 9) || (b.mktcap || 0) - (a.mktcap || 0);
  });
  if (!edges.length) {
    $('#cmTable tbody').innerHTML = '<tr><td colspan="9"><div class="cm-empty">'
      + '没有取到披露级关系：东财 F10 的经营评述 / 经营范围 / 核心题材里，这家公司没有点名其它 A 股上市公司。<br>'
      + '这不是抓取失败——可点「深挖公告」再试近 3 年的合作 / 合同 / 中标 / 日常关联交易公告，'
      + '或切到「行业推演」看结构位置（推演不是订单关系）。</div></td></tr>';
    return;
  }
  $('#cmTable tbody').innerHTML = edges.map((e) => {
    const k = REL_KIND[e.kind] || REL_KIND.none;
    return `<tr data-code="${e.code}" data-name="${e.name}" style="cursor:pointer">`
      + `<td class="code-cell">${e.code}</td>`
      + `<td>${e.name || '—'}</td>`
      + `<td>${e.industry || '—'}</td>`
      + `<td>${e.stage ? `<span class="stage-tag ${STAGE_CLS[e.stage] || ''}">${e.stage}</span>` : '—'}</td>`
      + `<td><span class="cm-kind k-${e.kind}">${k.cn}</span></td>`
      + `<td>${e.mktcap == null ? '—' : e.mktcap}</td>`
      + `<td class="${cls(e.pct)}">${e.pct == null ? '—' : e.pct + '%'}</td>`
      + `<td><div class="cm-ev" title="${(e.evidence || '').replace(/"/g, '&quot;')}">${e.evidence || '—'}</div></td>`
      + `<td style="font-size:11.5px;color:#8b9bb4">${e.source || '—'}</td></tr>`;
  }).join('');
  $$('#cmTable tbody tr').forEach((tr) => tr.onclick = () => {
    if (!tr.dataset.code) return;
    $('#cmCode').value = tr.dataset.code;
    runChainMap(tr.dataset.code, { mode: 'real' });
  });
}

function renderChainTable(d) {
  const rows = [];
  d.groups.forEach((g) => g.stocks.forEach((p) => rows.push({ ...p, rel: p.via })));
  ((d.peers || {}).stocks || []).forEach((p) => rows.push({ ...p, rel: '同业' }));
  rows.sort((a, b) => Math.abs(b.corr || 0) - Math.abs(a.corr || 0));
  const cols = [['code', '代码'], ['name', '名称'], ['industry', '行业'], ['stage', '链位'],
    ['rel', '关系来源'], ['mktcap', '市值(亿)'], ['ret', '区间涨跌%'], ['corr', '相关性']];
  $('#cmTable thead').innerHTML = '<tr>' + cols.map(([k, t]) => `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  $('#cmTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" style="cursor:pointer">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'stage') return `<td>${r.stage ? `<span class="stage-tag ${STAGE_CLS[r.stage] || ''}">${r.stage}</span>` : '—'}</td>`;
      if (k === 'ret') return `<td class="${cls(r.ret)}">${r.ret == null ? '—' : r.ret + '%'}</td>`;
      if (k === 'corr') return `<td>${r.corr == null ? '—' : r.corr}</td>`;
      if (k === 'mktcap') return `<td>${r.mktcap == null ? '—' : r.mktcap.toFixed(0)}</td>`;
      return `<td>${r[k] ?? '—'}</td>`;
    }).join('') + '</tr>').join('')
    || '<tr><td colspan="8" style="text-align:center;color:#8b9bb4">没有取到关联标的</td></tr>';
  $$('#cmTable tbody tr').forEach((tr) => tr.onclick = () => {
    if (!tr.dataset.code) return;
    $('#cmCode').value = tr.dataset.code;
    runChainMap(tr.dataset.code);
  });
}

$('#cmRunBtn').onclick = () => runChainMap($('#cmCode').value);
$('#cmCode').onchange = () => runChainMap($('#cmCode').value);
$('#cmAuto').onchange = () => { if (cmAutoOn()) maybeChainMap(); };
$('#cmDeepBtn').onclick = () => runChainMap($('#cmCode').value || cur.code, { deep: true, mode: 'real' });
$$('#cmModes .seg').forEach((b) => {
  b.onclick = () => {
    cmMode = b.dataset.cmMode;
    $$('#cmModes .seg').forEach((x) => {
      x.classList.toggle('on', x === b);
      x.classList.toggle('seg-real', x === b && (cmMode === 'real' || cmMode === 'both'));
    });
    $('#cmDeepBtn').style.display = cmMode === 'industry' ? 'none' : '';
    runChainMap($('#cmCode').value || cur.code, { mode: cmMode });
  };
});
$('#cmModes .seg[data-cm-mode="real"]').classList.add('seg-real');

async function addWatch(code, name) {
  await api('/api/watchlist', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code, name }) });
  toast('已加入自选：' + (name || code));
  loadWatch();
}

/* ---------------- 深链接：?code=600519&tab=backtest&autorun=1 ---------------- */
async function applyDeepLink() {
  const q = new URLSearchParams(location.search);
  const code = q.get('code');
  const tab = q.get('tab');
  const strategy = q.get('strategy');
  if (strategy) {
    ['#btStrategy', '#opStrategy', '#scStrategy'].forEach((s) => { $(s).value = strategy; });
    renderBtParams(); renderOpGrid(); renderScanParams();
  }
  if (code && code !== cur.code) {
    cur.code = code;
    ['#btCode', '#opCode'].forEach((s) => { $(s).value = code; });
    await loadKline();
  }
  if (tab) switchTab(tab);
  if (q.get('autorun') === '1') {
    if (tab === 'backtest') await runBacktest();
    else if (tab === 'optimize') await runOptimize();
    else if (tab === 'scan') await runScan();
  }
}

init().then(applyDeepLink);

/* ================= 板块资金：日资金流 + 月度板块上涨排名 ================= */
var SF = { kind: 'hy', scale: 0, sort: 'main_net', q: '', loaded: false };
var SM = { months: 12, minStocks: 5, job: null, timer: null, data: null, month: '', sort: 'cum', weight: 'eq' };

const yi = (v, d = 2) => (v === null || v === undefined) ? '—' : (v / 1e8).toFixed(d);
const sfMetric = (k, v, c, big) =>
  `<div class="metric ${big ? 'big' : ''}"><div class="k">${k}</div><div class="v ${c || ''}">${v}</div></div>`;

function sfQuery() {
  return new URLSearchParams({ kind: SF.kind, min_stocks: String(SF.scale), sort: SF.sort, q: SF.q }).toString();
}

async function loadSectorFlow() {
  if (SF.loading) return;
  SF.loading = true;
  if (!SF.loaded) $('#sfMeta').textContent = '加载中…';
  $('#sfRefreshBtn').disabled = true;
  try {
    const d = await api('/api/sector/flow?' + sfQuery());
    if (d.error) {
      $('#sfMeta').textContent = '取数失败';
      $('#sfSummary').innerHTML = '';
      $('#sfTable thead').innerHTML = '';
      $('#sfTable tbody').innerHTML = '';
      $('#sfHint').innerHTML = `<b style="color:#f6465d">${d.error}</b>`;
      toast(d.error, 4200);
      return;
    }
    renderSectorFlow(d);
    SF.loaded = true;
  } catch (e) {
    if (!SF.loaded) $('#sfMeta').textContent = '取数失败（稍后点刷新重试）';
    toast('板块资金加载失败：' + e.message);
  } finally {
    SF.loading = false;
    $('#sfRefreshBtn').disabled = false;
  }
}

function renderSectorFlow(d) {
  const s = d.summary || {};
  $('#sfMeta').textContent = `${d.kind_label} · 主力净额时间 ${d.asof || '—'}`;
  $('#sfSummary').innerHTML = [
    sfMetric('板块数（筛选/全部）', `${d.count} / ${d.total_all}`),
    sfMetric('主力净流入合计', (s.net_total >= 0 ? '+' : '') + yi(s.net_total, 1) + ' 亿', cls(s.net_total)),
    sfMetric('净流入 / 净流出板块', `${s.in_count || 0} / ${s.out_count || 0}`),
    sfMetric('中位涨跌幅', pct(s.median_pct), cls(s.median_pct)),
    sfMetric('最强板块', s.strongest ? `${s.strongest.name}` : '—', 'up'),
    sfMetric('最强幅度', s.strongest ? pct(s.strongest.pct) : '—', cls(s.strongest && s.strongest.pct)),
    sfMetric('最弱板块', s.weakest ? `${s.weakest.name}` : '—', 'down'),
    sfMetric('最弱幅度', s.weakest ? pct(s.weakest.pct) : '—', cls(s.weakest && s.weakest.pct)),
    sfMetric('净流入最大', s.top_net ? `${s.top_net.name} ${yi(s.top_net.net, 1)}亿` : '—', 'up'),
    sfMetric('净流出最大', s.bottom_net ? `${s.bottom_net.name} ${yi(s.bottom_net.net, 1)}亿` : '—', 'down'),
  ].join('');

  const sc = d.scale_counts || {};
  $('#sfHint').innerHTML = `口径：${d.source}。规模档位：全部 ${sc.all || 0} / ≥10 ${sc['10'] || 0} / ≥30 ${sc['30'] || 0} / ≥60 ${sc['60'] || 0} / ≥100 ${sc['100'] || 0} 个板块。`
    + (d.stale_saved ? ` <b style="color:#f0b90b">在线取数被限流，当前显示的是 ${d.stale_saved} 写入的磁盘快照，不是实时数据。</b>` : '')
    + (d.kind === 'gn' ? ' <b style="color:#f0b90b">概念板块的成分股大量重叠（同一只票会算进多个概念），主力净额合计与涨/跌板块数不能当全市场口径看。</b>' : '');

  const head = ['#', '板块', '涨跌幅', '主力净流入(亿)', '主力净占比', '超大单(亿)', '大单(亿)', '中单(亿)', '小单(亿)', '涨/跌家数', '领涨股'];
  $('#sfTable thead').innerHTML = '<tr>' + head.map((h) => `<th>${h}</th>`).join('') + '</tr>';
  const px = Math.max(0.5, Math.min(10, Math.max(...d.rows.map((r) => Math.abs(r.main_net || 0) / 1e8))));
  $('#sfTable tbody').innerHTML = d.rows.map((r, i) => {
    const w = Math.min(1, Math.abs(r.main_net || 0) / 1e8 / px) * 46;
    const bar = `<span class="sf-bar" style="width:${w.toFixed(0)}px;background:${(r.main_net || 0) >= 0 ? UP : DOWN};opacity:.55;margin-right:5px"></span>`;
    return `<tr>
      <td class="muted">${i + 1}</td>
      <td>${r.name} <span class="muted">${r.code}</span></td>
      <td class="${cls(r.pct)}">${pct(r.pct)}</td>
      <td class="${cls(r.main_net)}">${bar}${(r.main_net >= 0 ? '+' : '') + yi(r.main_net, 2)}</td>
      <td class="${cls(r.main_pct)}">${r.main_pct === null ? '—' : fmt(r.main_pct) + '%'}</td>
      <td class="${cls(r.xl_net)}">${yi(r.xl_net, 2)}</td>
      <td class="${cls(r.big_net)}">${yi(r.big_net, 2)}</td>
      <td class="${cls(r.mid_net)}">${yi(r.mid_net, 2)}</td>
      <td class="${cls(r.sml_net)}">${yi(r.sml_net, 2)}</td>
      <td class="muted">${r.up} / ${r.down}</td>
      <td class="muted">${r.leader || '—'}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="11" class="muted">这一档没有板块，放宽「规模」或清空搜索再试</td></tr>';
}

/* ------ 月度板块上涨排名（本地口径） ------ */
async function runSectorMonthly() {
  $('#smRunBtn').disabled = true;
  $('#smProgressWrap').classList.remove('hidden');
  $('#smBar').style.width = '2%';
  $('#smProgressText').textContent = '提交中…';
  try {
    const j = await api('/api/sector/monthly', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ months: SM.months, min_stocks: SM.minStocks }),
    });
    if (j.error) { toast(j.error); return; }
    SM.job = j.job_id;
    pollSectorMonthly();
  } catch (e) {
    toast('月度排行启动失败：' + e.message);
    $('#smRunBtn').disabled = false;
  }
}

function pollSectorMonthly() {
  clearInterval(SM.timer);
  SM.timer = setInterval(async () => {
    let s;
    try { s = await api('/api/sector/monthly/status?id=' + SM.job); }
    catch (e) { clearInterval(SM.timer); $('#smRunBtn').disabled = false; toast('轮询失败：' + e.message); return; }
    if (s.error && s.status !== 'running') {
      clearInterval(SM.timer); $('#smRunBtn').disabled = false;
      $('#smProgressWrap').classList.add('hidden');
      toast(s.error, 4000); return;
    }
    if (s.status === 'running') {
      const p = s.total ? Math.round(s.done / s.total * 100) : 3;
      $('#smBar').style.width = Math.max(3, p) + '%';
      $('#smProgressText').textContent = `读取本地 K 线 ${s.done}/${s.total} 只…`;
      return;
    }
    clearInterval(SM.timer);
    $('#smRunBtn').disabled = false;
    if (s.status === 'error') {
      $('#smProgressWrap').classList.add('hidden');
      $('#smHint').innerHTML = `<b style="color:#f6465d">${s.error}</b>`;
      toast(s.error, 4000);
      return;
    }
    $('#smBar').style.width = '100%';
    $('#smProgressText').textContent = s.cached ? '命中当天缓存，直接出结果' : '完成';
    setTimeout(() => $('#smProgressWrap').classList.add('hidden'), 900);
    SM.data = s;
    SM.month = s.months[s.months.length - 1];
    renderSectorMonthly(s);
  }, 1200);
}

function smCal() {
  if (SM.weight === 'cap') return { mk: 'months_cap', cum: 'cum_cap', win: 'win_cap', avg: 'avg_cap', label: '市值加权' };
  if (SM.weight === 'w') return { mk: 'months', cum: 'cum', win: 'win', avg: 'avg', label: '成交额加权' };
  return { mk: 'months_eq', cum: 'cum_eq', win: 'win_eq', avg: 'avg_eq', label: '等权' };
}

function renderSmSummary() {
  const s = SM.data;
  if (!s) return;
  const cal = smCal();
  const sm = (s.summaries && s.summaries[SM.weight]) || s.summary || {};
  $('#smSummary').innerHTML = [
    sfMetric('行业数 / 月份数', `${sm.count || 0} / ${sm.months || 0}`),
    sfMetric('区间累计最强', sm.best ? sm.best.name : '—', 'up'),
    sfMetric('最强累计收益', sm.best ? pct(sm.best.cum) : '—', cls(sm.best && sm.best.cum)),
    sfMetric('区间累计最弱', sm.worst ? sm.worst.name : '—', 'down'),
    sfMetric('最弱累计收益', sm.worst ? pct(sm.worst.cum) : '—', cls(sm.worst && sm.worst.cum)),
    sfMetric('最稳行业（月胜率）', sm.stable ? `${sm.stable.name} ${fmt(sm.stable.win, 0)}%` : '—'),
    sfMetric('最近一月最强', sm.last ? `${sm.last.name} ${pct(sm.last.pct)}` : '—', 'up'),
    sfMetric('最近一月 涨/跌行业', sm.last ? `${sm.last.up} / ${sm.last.down}` : '—'),
    sfMetric('当前口径', cal.label),
  ].join('');
}

function renderSectorMonthly(s) {
  renderSmSummary();
  const months = s.months || [];
  $('#smHint').innerHTML = `${s.source || ''}；扫描 ${s.stocks_scanned || 0} 只股票、成分少于 ${s.min_stocks} 只的行业已剔除。`
    + (s.last_month_partial ? ` <b style="color:#f0b90b">${s.last_month} 是当月至今（未完结），不是整月涨跌。</b>` : '')
    + (s.cached ? ' <span class="muted">（当天缓存）</span>' : '');

  // 每月：上涨/下跌行业数 + 中位涨跌幅
  const rows = s.rows || [];
  const ups = [], downs = [], med = [];
  const mk0 = smCal().mk;
  months.forEach((m) => {
    const vals = rows.map((r) => (r[mk0] || {})[m]).filter((v) => v !== null && v !== undefined).sort((a, b) => a - b);
    ups.push(vals.filter((v) => v > 0).length);
    downs.push(vals.filter((v) => v < 0).length);
    med.push(vals.length ? +vals[Math.floor(vals.length / 2)].toFixed(2) : null);
  });
  const c = chartOf('smChart');
  c.setOption({
    backgroundColor: 'transparent',
    grid: { left: 46, right: 54, top: 26, bottom: 26 },
    tooltip: { trigger: 'axis' },
    legend: { top: 0, textStyle: { color: '#7d8ea6', fontSize: 11 } },
    xAxis: { type: 'category', data: months.map((m) => m.slice(2)), axisLine: AXIS, axisLabel: { color: AXIS.labelColor } },
    yAxis: [
      { type: 'value', name: '行业数', axisLine: AXIS, splitLine: { lineStyle: { color: '#18222f' } }, axisLabel: { color: AXIS.labelColor } },
      { type: 'value', name: '中位%', axisLine: AXIS, splitLine: { show: false }, axisLabel: { color: AXIS.labelColor } },
    ],
    series: [
      { name: '上涨行业', type: 'bar', stack: 'n', data: ups, itemStyle: { color: UP, opacity: 0.85 } },
      { name: '下跌行业', type: 'bar', stack: 'n', data: downs, itemStyle: { color: DOWN, opacity: 0.85 } },
      { name: '中位涨跌幅', type: 'line', yAxisIndex: 1, data: med, symbolSize: 5, lineStyle: { width: 2, color: '#f0b90b' }, itemStyle: { color: '#f0b90b' } },
    ],
  }, true);

  // 月份下拉
  $('#smPickMonth').innerHTML = months.slice().reverse().map((m) => `<option value="${m}">${m}</option>`).join('');
  $('#smPickMonth').value = SM.month;
  renderSmMonthTable();
  renderSmMatrix();
}

function renderSmMonthTable() {
  const s = SM.data;
  if (!s) return;
  const m = SM.month;
  const cal = smCal();
  const mk = cal.mk;
  const list = (s.rows || [])
    .filter((r) => r[mk] && r[mk][m] !== null && r[mk][m] !== undefined)
    .sort((a, b) => b[mk][m] - a[mk][m])
    .map((r, i) => ({ rank: i + 1, name: r.name, pct: r[mk][m], row: r }));
  const byName = {};
  (s.rows || []).forEach((r) => { byName[r.name] = r; });
  $('#smPickMeta').textContent = `${m}${m === s.months[s.months.length - 1] ? '（当月至今）' : ''} · ${cal.label} · 共 ${list.length} 个行业上榜`;
  const head = ['#', '行业', '当月涨跌', '区间累计', '月胜率', '行业市值(亿)', '成分数', '最强月', '最弱月'];
  $('#smMonthTable thead').innerHTML = '<tr>' + head.map((h) => `<th>${h}</th>`).join('') + '</tr>';
  $('#smMonthTable tbody').innerHTML = list.map((it) => {
    const r = byName[it.name] || {};
    const cum = r[cal.cum];
    const win = r[cal.win];
    return `<tr>
      <td class="muted">${it.rank}</td>
      <td>${it.name}</td>
      <td class="${cls(it.pct)}">${pct(it.pct)}</td>
      <td class="${cls(cum)}">${pct(cum)}</td>
      <td class="muted">${win === undefined || win === null ? '—' : fmt(win, 0) + '%'}</td>
      <td class="muted">${r.mktcap ? (r.mktcap / 1e8).toFixed(0) : '—'}</td>
      <td class="muted">${r.stocks || '—'}</td>
      <td class="muted">${r.best_month || '—'}</td>
      <td class="muted">${r.worst_month || '—'}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="9" class="muted">这个月没有可排行的行业</td></tr>';
}

function smHeatColor(v, scaleMax) {
  if (v === null || v === undefined) return '';
  const a = Math.min(0.55, Math.abs(v) / Math.max(4, scaleMax) * 0.55);
  return (v >= 0 ? `rgba(246,70,93,${a.toFixed(3)})` : `rgba(22,199,132,${a.toFixed(3)})`);
}

function renderSmMatrix() {
  const s = SM.data;
  if (!s) return;
  const months = s.months || [];
  const last = months[months.length - 1];
  const rows = (s.rows || []).slice();
  const calx = smCal();
  const mkey = calx.mk;
  const keyOf = {
    cum: (r) => r[calx.cum], win: (r) => r[calx.win],
    avg: (r) => r[calx.avg],
    last: (r) => (r[mkey] || {})[last], mktcap: (r) => r.mktcap,
  }[SM.sort];
  if (keyOf) rows.sort((a, b) => {
    const va = keyOf(a), vb = keyOf(b);
    return (vb === null || vb === undefined ? -1e9 : vb) - (va === null || va === undefined ? -1e9 : va);
  });
  else rows.sort((a, b) => String(a.name).localeCompare(String(b.name), 'zh'));

  const maxAbs = Math.max(4, ...rows.flatMap((r) => months.map((m) => Math.abs((r[mkey] || {})[m] || 0))));
  const head = ['行业'].concat(months.map((m) => m.slice(2))).concat(['累计', '月胜率', '市值(亿)']);
  $('#smMatrix thead').innerHTML = '<tr>' + head.map((h, i) => `<th style="${i === 0 ? 'text-align:left' : ''}">${h}</th>`).join('') + '</tr>';
  $('#smMatrix tbody').innerHTML = rows.map((r) => {
    const src = r[mkey] || {};
    const cells = months.map((m) => {
      const v = src[m];
      if (v === null || v === undefined) return '<td class="muted">—</td>';
      return `<td class="${cls(v)}" style="${smHeatColor(v, maxAbs)}">${v > 0 ? '+' : ''}${v.toFixed(1)}</td>`;
    }).join('');
    const cum = r[calx.cum];
    const win = r[calx.win];
    return `<tr>
      <td title="${r.stocks} 只成分">${r.name}</td>${cells}
      <td class="${cls(cum)}"><b>${pct(cum)}</b></td>
      <td class="muted">${win === null || win === undefined ? '—' : fmt(win, 0) + '%'}</td>
      <td class="muted">${(r.mktcap / 1e8).toFixed(0)}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="20" class="muted">无数据</td></tr>';
}

/* ------ 个股 → 相关板块 ------ */
var SB = { filter: 'narrow', view: 'union', data: null, loading: false };

async function loadStockBoards() {
  const q = ($('#sbQ').value || '').trim();
  if (!q) { toast('先输入股票代码或名称'); $('#sbQ').focus(); return; }
  if (SB.loading) return;
  SB.loading = true;
  $('#sbRunBtn').disabled = true;
  $('#sbMeta').textContent = '查询中…';
  try {
    const qs = new URLSearchParams({ q, filter: SB.filter }).toString();
    const d = await api('/api/sector/of-stocks?' + qs);
    if (d.error) {
      $('#sbMeta').textContent = '查询失败';
      $('#sbSummary').innerHTML = '';
      $('#sbTable thead').innerHTML = '';
      $('#sbTable tbody').innerHTML = '';
      $('#sbHint').innerHTML = `<b style="color:#f6465d">${d.error}</b>`;
      toast(d.error, 4000);
      return;
    }
    SB.data = d;
    renderStockBoards();
  } catch (e) {
    $('#sbMeta').textContent = '查询失败（可重试）';
    toast('个股板块查询失败：' + e.message, 4000);
  } finally {
    SB.loading = false;
    $('#sbRunBtn').disabled = false;
  }
}

const sbTypeTag = (t) => {
  const c = t === '行业' ? '#4ea1ff' : t === '概念' ? '#b57bff' : t === '地域' ? '#3fbf8f' : '#8a8f99';
  return `<span style="display:inline-block;padding:0 5px;border-radius:3px;font-size:11px;border:1px solid ${c};color:${c}">${t || '其他'}</span>`;
};

function renderStockBoards() {
  const d = SB.data, s = d.summary || {}, bt = s.by_type || {};
  $('#sbMeta').textContent = `${s.stocks} 只股票 · 板块数据时间 ${d.asof || '—'}`;
  $('#sbSummary').innerHTML = [
    sfMetric('股票数', s.stocks || 0, '', true),
    sfMetric('涉及板块（去重）', s.boards || 0, '', true),
    sfMetric('行业 / 概念 / 其他', `${bt['行业'] || 0} / ${bt['概念'] || 0} / ${(bt['其他'] || 0) + (bt['地域'] || 0)}`),
    sfMetric('上涨 / 下跌板块', `${s.up || 0} / ${s.down || 0}`),
    sfMetric('多只共有板块', s.shared || 0, s.shared ? 'up' : ''),
    sfMetric('这些板块主力净额合计', (s.net >= 0 ? '+' : '') + yi(s.net, 1) + ' 亿', cls(s.net)),
  ].join('');

  const errs = (d.stocks || []).filter((x) => x.error);
  const locals = (d.stocks || []).filter((x) => x.local);
  let hint = `口径：${d.source}`;
  if (d.unresolved && d.unresolved.length) {
    hint += ` <b style="color:#f0b90b">没识别出：${d.unresolved.join('、')}</b>`;
  }
  if (d.ambiguous && d.ambiguous.length) {
    hint += ' <b style="color:#f0b90b">' + d.ambiguous.map((a) => {
      const others = (a.candidates || []).filter((c) => c.code !== a.picked)
        .map((c) => `${c.code} ${c.name}`).join(' / ');
      return `「${a.token}」匹配到多只，已取 ${a.picked} ${(a.candidates || []).filter((c) => c.code === a.picked).map((c) => c.name)[0] || ''}`
        + (others ? `；还有 ${others}——要精确请直接写代码` : '');
    }).join('；') + '</b>';
  }
  if (locals.length) {
    hint += ` <b style="color:#f0b90b">${locals.map((x) => x.name).join('、')} 在线取板块失败，已用本地快照的行业标签兜底（只有行业一个板块）。</b>`;
  }
  if (errs.length) {
    hint += ` <b style="color:#f6465d">${errs.map((x) => x.name + '：' + x.error).join('；')}</b>`;
  }
  $('#sbHint').innerHTML = hint;

  if (SB.view === 'stock') return renderSbByStock(d);

  const head = ['板块', '类型', '涉及股票', '涨跌幅', '主力净流入(亿)', '主力净占比', '涨/跌家数', '领涨股'];
  $('#sbTable thead').innerHTML = '<tr>' + head.map((h) => `<th>${h}</th>`).join('') + '</tr>';
  const rows = d.rows || [];
  const multi = (d.summary || {}).stocks > 1;
  $('#sbTable tbody').innerHTML = rows.map((r) => {
    const hs = r.holders || [];
    const nAll = (d.summary || {}).stocks || 0;
    const tag = (multi && hs.length > 1 && hs.length < nAll)
      ? ` <span class="muted" style="color:#f0b90b">${hs.length}/${nAll} 只共有</span>` : '';
    const sty = r.style ? ' <span class="muted" style="font-size:11px">风格/指数</span>' : '';
    return `<tr>
      <td>${r.name} <span class="muted">${r.code || ''}</span>${tag}${sty}</td>
      <td>${sbTypeTag(r.type)}</td>
      <td class="muted">${hs.map((h) => h.name).join('、')}</td>
      <td class="${cls(r.pct)}">${pct(r.pct)}</td>
      <td class="${cls(r.main_net)}">${r.main_net === null || r.main_net === undefined ? '—' : (r.main_net >= 0 ? '+' : '') + yi(r.main_net, 2)}</td>
      <td class="${cls(r.main_pct)}">${r.main_pct === null || r.main_pct === undefined ? '—' : fmt(r.main_pct) + '%'}</td>
      <td class="muted">${r.up === null || r.up === undefined ? '—' : r.up + ' / ' + r.down}</td>
      <td class="muted">${r.leader || '—'}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="8" class="muted">这一档没有板块，把「板块范围」放宽到「全部」再试</td></tr>';
}

function renderSbByStock(d) {
  const head = ['股票', '类型', '板块', '涨跌幅', '主力净流入(亿)', '主力净占比', '涨/跌家数'];
  $('#sbTable thead').innerHTML = '<tr>' + head.map((h) => `<th>${h}</th>`).join('') + '</tr>';
  const html = (d.stocks || []).map((st) => {
    const bs = st.boards || [];
    const head0 = `<tr>
      <td rowspan="${Math.max(1, bs.length)}"><b>${st.name}</b> <span class="muted">${st.code}</span><br>
        <span class="muted">${st.industry || '—'} · ${bs.length} 个板块${st.local ? '（本地兜底）' : ''}</span></td>`;
    if (!bs.length) {
      return head0 + `<td colspan="6" class="muted">没有可用板块${st.error ? '：' + st.error : ''}</td></tr>`;
    }
    return bs.map((b, i) => (i === 0 ? head0 : '<tr>') + `
      <td>${sbTypeTag(b.type)}</td>
      <td>${b.name} <span class="muted">${b.code || ''}</span></td>
      <td class="${cls(b.pct)}">${pct(b.pct)}</td>
      <td class="${cls(b.main_net)}">${b.main_net === null || b.main_net === undefined ? '—' : (b.main_net >= 0 ? '+' : '') + yi(b.main_net, 2)}</td>
      <td class="${cls(b.main_pct)}">${b.main_pct === null || b.main_pct === undefined ? '—' : fmt(b.main_pct) + '%'}</td>
      <td class="muted">${b.up === null || b.up === undefined ? '—' : b.up + ' / ' + b.down}</td>
    </tr>`).join('');
  }).join('');
  $('#sbTable tbody').innerHTML = html || '<tr><td colspan="7" class="muted">无数据</td></tr>';
}

/* 控件绑定 */
$('#sbRunBtn').onclick = () => loadStockBoards();
$('#sbQ').onkeydown = (e) => { if (e.key === 'Enter') loadStockBoards(); };
$('#sbFilter').onchange = (e) => { SB.filter = e.target.value; if (SB.data) loadStockBoards(); };
$('#sbView').onchange = (e) => { SB.view = e.target.value; if (SB.data) renderStockBoards(); };
$('#sfKind').onchange = (e) => { SF.kind = e.target.value; loadSectorFlow(); };
$('#sfScale').onchange = (e) => { SF.scale = +e.target.value; loadSectorFlow(); };
$('#sfSort').onchange = (e) => { SF.sort = e.target.value; loadSectorFlow(); };
$('#sfRefreshBtn').onclick = () => loadSectorFlow();
let sfQTimer = null;
$('#sfQ').oninput = (e) => {
  SF.q = e.target.value.trim();
  clearTimeout(sfQTimer);
  sfQTimer = setTimeout(() => loadSectorFlow(), 260);
};
$('#smRunBtn').onclick = () => {
  SM.months = +$('#smMonths').value;
  SM.minStocks = +$('#smMin').value;
  runSectorMonthly();
};
$('#smPickMonth').onchange = (e) => { SM.month = e.target.value; renderSmMonthTable(); };
$('#smSort').onchange = (e) => { SM.sort = e.target.value; renderSmMatrix(); };
$('#smWeight').onchange = (e) => { SM.weight = e.target.value; if (SM.data) renderSectorMonthly(SM.data); };

/* ------ 历史年度 / 每月资金流（本地量价口径，无在线依赖） ------ */
var MF = {
  loading: false, loaded: false, ready: false, name: '', view: 'cal',
  rankMonth: 'all', rankYear: '', rankBy: 'dvol_avg', timer: null, job: null,
};

function mfYears(range) {
  const a = range && range[0] ? +range[0].slice(0, 4) : 0;
  const b = range && range[1] ? +range[1].slice(0, 4) : 0;
  const out = [];
  for (let y = b; y >= a; y--) out.push(String(y));
  return out;
}

function mfIndHint(ind) {
  if (!ind) return '';
  const d = ind.detail || {};
  const em = (d.em && d.em.stocks) || 0, sina = (d.sina && d.sina.stocks) || 0;
  return `行业口径：${ind.prefer || '—'}，已覆盖 ${ind.stocks || 0} 只股票 / ${ind.industries || 0} 个行业`
    + (em ? `（东财二级行业 ${em} 只）` : `（新浪行业 ${sina} 只；东财行业映射未抓到，覆盖主板与中小板，创业板 / 科创板 / 北交所缺行业标签）`) + '。';
}

async function loadSectorMF() {
  if (MF.loading) return;
  MF.loading = true;
  if (!MF.loaded) $('#mfMeta').textContent = '读取中…';
  try {
    const d = await api('/api/sector/mf/meta');
    MF.ready = !!d.ready;
    if (!d.ready) {
      $('#mfMeta').textContent = '还没有构建结果';
      $('#mfSummary').innerHTML = '';
      $('#mfTable thead').innerHTML = ''; $('#mfTable tbody').innerHTML = '';
      $('#mfRankTable thead').innerHTML = ''; $('#mfRankTable tbody').innerHTML = '';
      $('#mfMatrix thead').innerHTML = ''; $('#mfMatrix tbody').innerHTML = '';
      $('#mfHint').innerHTML = mfIndHint(d.industry)
        + ' 点右上「构建 / 更新」跑一次：读本地全部个股日线，按 行业 × 月 汇总，约 10 秒。';
      return;
    }
    MF.loaded = true;
    const inds = (d.industries || []);
    const sel = $('#mfInd');
    if (!MF.name || !inds.some((x) => x.name === MF.name)) MF.name = (inds[0] || {}).name || '';
    sel.innerHTML = inds.map((x) => `<option value="${x.name}">${x.name}（${x.months} 个月 · ${x.from} 起）</option>`).join('');
    sel.value = MF.name;
    const yrs = mfYears(d.month_range);
    $('#mfRankYear').innerHTML = '<option value="">全部年份</option>' + yrs.map((y) => `<option value="${y}">${y}</option>`).join('');
    $('#mfRankYear').value = MF.rankYear || '';
    $('#mfRankMonth').innerHTML = '<option value="all">全历史累计</option>'
      + Array.from({ length: 12 }, (_, i) => `<option value="${i + 1}">${i + 1} 月</option>`).join('');
    $('#mfRankMonth').value = MF.rankMonth;
    $('#mfRankBy').value = MF.rankBy;
    $('#mfMeta').textContent = `数据 ${d.month_range[0]} ~ ${d.month_range[1]} · K 线截至 ${d.last_kline_date}`;
    const top = (d.industries || []).slice(0, 3).map((x) => x.name).join(' / ');
    $('#mfSummary').innerHTML = [
      sfMetric('行业数 / 月份数', `${(d.industries || []).length} / ${mfYears(d.month_range).length} 年`),
      sfMetric('数据区间', d.month_range.join(' → ')),
      sfMetric('K 线截至', d.last_kline_date || '—'),
      sfMetric('参与计算股票', `${d.stocks || 0} 只`),
      sfMetric('无行业标签跳过', `${d.skipped || 0} 只`),
      sfMetric('真实成交额占比', fmt(d.real_amount_pct, 1) + '%'),
      sfMetric('成交额最大行业', top || '—'),
      sfMetric('构建用时', fmt(d.calc_seconds, 1) + ' 秒'),
    ].join('');
    $('#mfHint').innerHTML = mfIndHint(d.industry)
      + ` <b>方向性成交量</b>＝Σ 成交量×sign(当日涨跌)：正=放量上涨占优（资金偏流入），负=放量下跌占优。`
      + ` <b>成交额</b>优先用真实 amount（当前占 ${fmt(d.real_amount_pct, 1)}%），缺失时按 前复权价×成交量 估算，`
      + `所以越早年份的绝对金额越可能偏低，跨行业比较请看<b>占比</b>列。`
      + ` 这不是东财「主力净额」：东财板块日资金流历史只给约 120 个交易日，做不了多年对比。`;
    await mfLoadSeries();
    await mfLoadRank();
  } catch (e) {
    $('#mfMeta').textContent = '读取失败：' + e.message;
    toast('历史资金流读取失败：' + e.message);
  } finally {
    MF.loading = false;
  }
}

async function mfLoadSeries() {
  if (!MF.name) return;
  const d = await api('/api/sector/mf/series?' + new URLSearchParams({ name: MF.name, view: MF.view, matrix: '1' }));
  if (d.error) { toast(d.error); return; }
  renderMFSeries(d);
  if (d.matrix) renderMFMatrix(d.matrix);
}

function renderMFSeries(d) {
  const rows = d.rows || [];
  const v = d.view;
  let head = [], body = '';
  if (v === 'cal') {
    head = ['月份', '覆盖年数', '方向性成交量均值(万手)', '中位(万手)', '净流入年数/年数', '涨跌均值', '上涨年数', '年均成交额(亿)', '最强年', '最弱年'];
    body = rows.map((r) => {
      if (!r.years) return `<tr><td>${r.key}</td><td colspan="9" class="muted">该月无数据</td></tr>`;
      const det = r.detail || [];
      const best = det.slice().sort((a, b) => b.dvol - a.dvol)[0] || {};
      const worst = det.slice().sort((a, b) => a.dvol - b.dvol)[0] || {};
      return `<tr>
        <td><b>${r.key}</b></td>
        <td class="muted">${r.years}</td>
        <td class="${cls(r.dvol_avg)}">${fmt(r.dvol_avg, 0)}</td>
        <td class="${cls(r.dvol_med)}">${fmt(r.dvol_med, 0)}</td>
        <td class="muted">${r.dvol_pos_years} / ${r.years}</td>
        <td class="${cls(r.ret_avg)}">${pct(r.ret_avg)}</td>
        <td class="muted">${r.ret_pos_years} / ${r.years}</td>
        <td class="muted">${fmt(r.amt_avg, 0)}</td>
        <td class="muted">${best.ym || '—'} ${best.dvol ? fmt(best.dvol, 0) : ''}</td>
        <td class="muted">${worst.ym || '—'} ${worst.dvol ? fmt(worst.dvol, 0) : ''}</td>
      </tr>`;
    }).join('');
  } else if (v === 'year') {
    head = ['年份', '月数', '方向性成交量(万手)', '成交额(亿)', '成交额占比', '涨跌幅', '净流入月数', '真实额占比'];
    body = rows.map((r) => `<tr>
      <td><b>${r.year}</b></td>
      <td class="muted">${r.months}</td>
      <td class="${cls(r.dvol)}">${fmt(r.dvol, 0)}</td>
      <td class="muted">${fmt(r.amt, 0)}</td>
      <td class="muted">${r.share === null ? '—' : fmt(r.share, 2) + '%'}</td>
      <td class="${cls(r.ret)}">${pct(r.ret)}</td>
      <td class="muted">${r.pos_months} / ${r.months}</td>
      <td class="muted">${fmt(r.real * 100, 0)}%</td>
    </tr>`).join('');
  } else {
    head = ['月份', '方向性成交量(万手)', '成交额(亿)', '成交额占比', '涨跌幅', '成分股数', '真实额占比'];
    body = rows.map((r) => `<tr>
      <td>${r.ym}</td>
      <td class="${cls(r.dvol)}">${fmt(r.dvol, 0)}</td>
      <td class="muted">${fmt(r.amt, 0)}</td>
      <td class="muted">${r.share === null ? '—' : fmt(r.share, 2) + '%'}</td>
      <td class="${cls(r.ret)}">${pct(r.ret)}</td>
      <td class="muted">${r.n}</td>
      <td class="muted">${fmt(r.real * 100, 0)}%</td>
    </tr>`).join('');
  }
  $('#mfTable thead').innerHTML = '<tr>' + head.map((h) => `<th>${h}</th>`).join('') + '</tr>';
  $('#mfTable tbody').innerHTML = body || `<tr><td colspan="${head.length}" class="muted">无数据</td></tr>`;
}

function renderMFMatrix(mx) {
  const rows = mx.rows || [];
  const all = [];
  rows.forEach((r) => (r.cells || []).forEach((c) => { if (c && c.dvol !== null) all.push(Math.abs(c.dvol)); }));
  const m = Math.max(1, ...all);
  $('#mfMatrix thead').innerHTML = '<tr><th>年份</th>'
    + Array.from({ length: 12 }, (_, i) => `<th>${i + 1}月</th>`).join('')
    + '<th>全年</th></tr>';
  $('#mfMatrix tbody').innerHTML = rows.map((r) => {
    const tds = (r.cells || []).map((c) => {
      if (!c || c.dvol === null || c.dvol === undefined) return '<td class="muted">—</td>';
      const a = Math.min(1, Math.abs(c.dvol) / m);
      const bg = c.dvol >= 0 ? `rgba(246,70,93,${(0.10 + a * 0.55).toFixed(2)})` : `rgba(22,199,132,${(0.10 + a * 0.55).toFixed(2)})`;
      return `<td style="background:${bg}" title="${r.year}-${String(c && c.ret !== undefined ? '' : '')}">${fmt(c.dvol, 0)}</td>`;
    }).join('');
    return `<tr><td><b>${r.year}</b></td>${tds}<td class="${cls(r.dvol)}">${fmt(r.dvol, 0)}</td></tr>`;
  }).join('') || '<tr><td colspan="14" class="muted">无数据</td></tr>';
}

async function mfLoadRank() {
  const q = new URLSearchParams({ by: MF.rankBy, top: '40' });
  if (MF.rankMonth !== 'all') q.set('month', MF.rankMonth);
  if (MF.rankYear) q.set('year', MF.rankYear);
  const d = await api('/api/sector/mf/rank?' + q.toString());
  if (d.error) { toast(d.error); return; }
  const rows = d.rows || [];
  const label = (MF.rankMonth === 'all' ? '全历史累计' : MF.rankMonth + ' 月') + (MF.rankYear ? ` · ${MF.rankYear} 年` : ' · 全部年份');
  $('#mfRankTable thead').innerHTML = '<tr><th>#</th><th>行业</th><th>方向性成交量均值(万手)</th><th>合计(万手)</th>'
    + '<th>成交额占比</th><th>成交额(亿)</th><th>区间涨跌幅</th><th>净流入年数</th></tr>';
  $('#mfRankTable tbody').innerHTML = rows.map((r, i) => `<tr>
    <td class="muted">${i + 1}</td>
    <td>${r.name}</td>
    <td class="${cls(r.dvol_avg)}">${fmt(r.dvol_avg, 0)}</td>
    <td class="${cls(r.dvol)}">${fmt(r.dvol, 0)}</td>
    <td class="muted">${r.share === null ? '—' : fmt(r.share, 2) + '%'}</td>
    <td class="muted">${fmt(r.amt, 0)}</td>
    <td class="${cls(r.ret)}">${pct(r.ret)}</td>
    <td class="muted">${r.pos_years} / ${r.months}</td>
  </tr>`).join('') || `<tr><td colspan="8" class="muted">${label} 无数据</td></tr>`;
}

function mfPoll() {
  clearInterval(MF.timer);
  MF.timer = setInterval(async () => {
    let s;
    try { s = await api('/api/sector/mf/status'); }
    catch (e) { clearInterval(MF.timer); $('#mfBuildBtn').disabled = false; toast('轮询失败：' + e.message); return; }
    if (s.state === 'running') {
      const p = s.total ? Math.round(s.done / s.total * 100) : 3;
      $('#mfBar').style.width = Math.max(3, p) + '%';
      $('#mfProgressText').textContent = s.msg || `扫描 ${s.done}/${s.total} 只…`;
      return;
    }
    clearInterval(MF.timer);
    $('#mfBuildBtn').disabled = false;
    if (s.state === 'error') {
      $('#mfProgressWrap').classList.add('hidden');
      $('#mfHint').innerHTML = `<b style="color:#f6465d">${s.msg || '构建失败'}</b>`;
      toast(s.msg || '构建失败', 4200);
      return;
    }
    $('#mfBar').style.width = '100%';
    $('#mfProgressText').textContent = s.msg || '完成';
    setTimeout(() => $('#mfProgressWrap').classList.add('hidden'), 900);
    MF.loaded = false;
    loadSectorMF();
  }, 1200);
}

$('#mfBuildBtn').onclick = async () => {
  $('#mfBuildBtn').disabled = true;
  $('#mfProgressWrap').classList.remove('hidden');
  $('#mfBar').style.width = '2%';
  $('#mfProgressText').textContent = '提交中…';
  try {
    const j = await api('/api/sector/mf/build', { method: 'POST' });
    if (j.error) { toast(j.error); $('#mfBuildBtn').disabled = false; return; }
    mfPoll();
  } catch (e) {
    toast('构建启动失败：' + e.message);
    $('#mfBuildBtn').disabled = false;
  }
};
$('#mfInd').onchange = (e) => { MF.name = e.target.value; mfLoadSeries(); };
$('#mfView').onchange = (e) => { MF.view = e.target.value; mfLoadSeries(); };
$('#mfRankMonth').onchange = (e) => { MF.rankMonth = e.target.value; mfLoadRank(); };
$('#mfRankYear').onchange = (e) => { MF.rankYear = e.target.value; mfLoadRank(); };
$('#mfRankBy').onchange = (e) => { MF.rankBy = e.target.value; mfLoadRank(); };


/* 页面刷新后自动接管已经在跑的补最新任务（服务端任务不会因为刷新页面而消失） */
setTimeout(() => {
  if (!$('#refreshAllBtn')) return;
  api('/api/refresh/all/status').then((s) => {
    if (!s || !s.job_id) return;
    const btn = $('#refreshAllBtn');
    if (s.state === 'running') {
      btn.dataset.running = '1'; btn.dataset.job = s.job_id;
      btn.disabled = false; btn.textContent = '■ 停止补最新';
      $('#rfHint').textContent = `接管正在进行的补最新任务：${s.done}/${s.total}`;
      rfPoll(s.job_id);
    } else if (s.state === 'interrupted') {
      $('#rfHint').textContent = `上次补最新被打断（${s.done}/${s.total}）：${s.note || ''}；再点一次会先补没补到的票`;
    } else if (s.state === 'paused') {
      $('#rfHint').textContent = `上次补最新因源限流暂停（${s.done}/${s.total}）：${s.note || ''}`;
    }
  }).catch(() => {});
}, 1500);


/* ---------------- 好运股（抽签同口径，跑遍整池） ---------------- */
let lastLuckJob = null;

async function runLuck() {
  const btn = $('#runScanBtn');
  const x = Math.max(0, Math.min(20, Math.round(+$('#scLuckX').value || 0)));
  const y = Math.max(0, Math.min(20, Math.round(+$('#scLuckY').value || 0)));
  if (x + y < 1) { toast('前 x 天买入 与 后 y 天卖出 不能同时为 0（同一天买同一天卖，收益恒等于 0）'); return; }
  const minYears = Math.max(1, Math.min(30, Math.round(+$('#scLuckMin').value || 5)));
  btn.disabled = true; btn.textContent = '统计中…';
  $('#scProgressWrap').classList.remove('hidden');
  $('#scBar').style.width = '0%';
  $('#scProgressText').textContent = '正在获取股票池…';
  $('#scSummary').innerHTML = ''; $('#scFailed').innerHTML = ''; $('#scExtra').innerHTML = '';
  $('#scActionBar').style.display = 'none';
  try {
    const d = await api('/api/luck', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        source: $('#scSource').value,
        n: +$('#scN').value, board: $('#scBoard').value,
        codes: $('#scCodes').value,
        x, y, md: ($('#scLuckMd').value || '').trim(),
        min_years: minYears,
        only_good: $('#scLuckOnlyGood').checked,
        sort: $('#scLuckSort').value,
        adjust,
      }),
    });
    if (d.error) { toast(d.error); btn.disabled = false; btn.textContent = '开始统计'; return; }
    lastLuckJob = d.job_id;
    pollLuck(d.job_id, d.total);
  } catch (e) {
    toast('统计失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始统计';
  }
}

function pollLuck(jobId, total) {
  clearInterval(scanTimer);
  scanTimer = setInterval(async () => {
    try {
      const s = await api('/api/luck/status?id=' + jobId);
      const p = total ? Math.round((s.done / s.total) * 100) : 0;
      $('#scBar').style.width = p + '%';
      $('#scProgressText').textContent = `已处理 ${s.done}/${s.total}（${p}%）` + (s.status === 'done' ? ' · 完成' : ' · 读本地缓存，不联网');
      if (s.status === 'done') {
        clearInterval(scanTimer);
        $('#runScanBtn').disabled = false;
        $('#runScanBtn').textContent = '开始统计';
        renderLuck(s);
        toast(`统计完成：有效 ${s.ok_count}/${s.total} 只，好运股 ${s.good_count} 只，返回 ${s.results.length} 行`);
      }
    } catch (e) { console.warn(e); }
  }, 1200);
}

function renderLuck(s) {
  const rows = s.results || [];
  const signTone = (r) => ({ up: 'up', down: 'down' }[r.sign_tone] || 'muted');
  const ss = rows.filter((r) => r.sign_key === 'ss').length;
  const up = rows.filter((r) => r.sign_tone === 'up').length;
  const medAvg = rows.length ? rows.reduce((a, r) => a + (r.median_hold || 0), 0) / rows.length : 0;
  const plan = `前 ${s.x} 天买入 → 后 ${s.y} 天卖出` + (s.x === 0 ? '（锚定日当天买）' : '');
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${s.ok_count}/${s.total}</div></div>
    <div class="metric"><div class="k">好运股（样本≥${s.min_years}年·中位数>0·胜率≥50%）</div><div class="v up">${s.good_count} 只</div></div>
    <div class="metric"><div class="k">其中上签及以上</div><div class="v up">${up} 只</div></div>
    <div class="metric"><div class="k">上上签</div><div class="v up">${ss} 只</div></div>
    <div class="metric"><div class="k">本榜平均中位数</div><div class="v ${cls(medAvg)}">${fmt(medAvg)}%</div></div>
    <div class="metric"><div class="k">持仓窗口</div><div class="v" style="font-size:13px">${plan}</div></div>
    <div class="metric big"><div class="k">锚定 / 当年</div><div class="v" style="font-size:13px">${s.md} · ${s.year} 年单列不计入</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? `没算出来的 ${s.failed_count} 只（多为本地没缓存或历史太短）：` + s.failed.slice(0, 10).map((f) => `${f.code}${f.name ? ' ' + f.name : ''}（${f.error}）`).join('；')
    : '';

  const goods = s.goods || [];
  $('#scExtra').innerHTML = `
    ${goods.length ? `<div style="margin-bottom:6px"><b>好运股前 5</b>：` + goods.slice(0, 5).map((r) =>
      `<span class="up">${r.name || r.code}</span>（${r.sign_label || '—'}，中位 ${fmt(r.median_hold)}%，${r.n} 年 ${fmt(r.win_rate, 1)}% 胜）`).join('；') + `</div>` : ''}
    <div style="margin-bottom:4px"><b>口径与自选股抽签一致</b>：每年取最接近 ${s.md} 的交易日做锚点，
      ${s.x === 0 ? '锚点当天' : `锚点前 ${s.x} 个交易日`}买入、${s.y === 0 ? '锚点当天' : `锚点后 ${s.y} 个交易日`}卖出；
      窗口内相邻 K 线间隔超过 12 天（停牌/缺口）的年份整段作废，当年单列不计入。样本年数就是有效年数。</div>
    <div style="margin-bottom:4px"><b>排序用中位数</b>，不是均值：一年 +50%、其余年份小亏的票，均值能排第一，但那是运气不是节奏；
      中位数说的才是「普通的一年会怎样」。最强/最弱单年独立成列，让你一眼看出这个中位数是被哪一年撑起来、又被哪一年砸下去的。</div>
    <div><b>这不是选股信号</b>：它回答的是「历史上这个日期窗口，这只票一般怎么走」，是历史频率不是预测；
      中位数 +8% 也不代表今年会 +8%。用它筛出「节奏顺」的票，再自己看基本面和位置。</div>`;

  const cols = [
    ['code', '代码'], ['name', '名称'], ['sign_label', '签'], ['n', '样本年'],
    ['median_hold', '中位数%'], ['avg_hold', '平均%'], ['win_rate', '胜率%'],
    ['year_span', '样本区间'], ['best_hold', '最强单年%'], ['worst_hold', '最弱单年%'],
    ['avg_seg1', '前段均值%'], ['avg_seg2', '后段均值%'], ['live_so_far', '当年已走%'],
  ];
  rows.forEach((r) => { r.year_span = r.year_from && r.year_to ? `${r.year_from}–${r.year_to}` : '—'; });
  const tip = (r, k) => {
    const m = {
      median_hold: `${r.n} 年里中间那一年是 ${fmt(r.median_hold)}%；胜利 ${r.up_years} 年 / 失败 ${r.down_years} 年`,
      avg_hold: r.warn || '',
      best_hold: r.best_year ? `${r.best_year} 年：${fmt(r.best_hold)}%` : '',
      worst_hold: r.worst_year ? `${r.worst_year} 年：${fmt(r.worst_hold)}%` : '',
      avg_seg1: `锚点前这段（买入到锚定日）历史均值`,
      avg_seg2: `锚定日到卖出（后 ${s.y} 天）历史均值`,
      live_so_far: r.live_need ? `今年已走 ${r.live_bars}/${r.live_need} 个交易日（未完成，不计入统计）` : '今年窗口还没开始',
      n: r.gap_skip ? `另有 ${r.gap_skip} 年因停牌/数据缺口被排除` : '',
      sign_label: r.warn || '',
    };
    const t = m[k];
    return t ? ` title="${String(t).replace(/"/g, '')}"` : '';
  };
  $('#scTable thead').innerHTML = '<tr>' + cols.map(([k, t]) =>
    `<th data-key="${k}">${t}</th>`).join('') + '</tr>';
  luckState = { s, cols, tip, allRows: rows.slice() };
  $('#scLuckFilter').classList.remove('hidden');
  renderLuckChips();
  applyLuckFilter();
  $('#scActionBar').style.display = 'none';
}

/* ---- 好运股结果的过滤：只看指定签档 + 只看指定的票 ---- */
const LUCK_SIGNS = [
  ['ss', '上上签', 'up'], ['s', '上签', 'up'], ['sj', '小吉', 'up'], ['mid', '中签', 'mid'],
  ['xj', '小凶', 'down'], ['x', '下签', 'down'], ['xx', '下下签', 'down'], ['na', '样本不足', 'mid'],
];
let luckState = null;               // { s, cols, tip, allRows }
let luckSignPicked = new Set();     // 选中的签档 key；空 = 不过滤
let luckPickText = '';              // 「只看指定的票」输入

function luckRowSign(r) { return r.sign_key || 'na'; }

function renderLuckChips() {
  if (!luckState) return;
  const cnt = {};
  luckState.allRows.forEach((r) => { const k = luckRowSign(r); cnt[k] = (cnt[k] || 0) + 1; });
  $('#scLuckChips').innerHTML = LUCK_SIGNS.map(([k, label, tone]) => {
    const n = cnt[k] || 0;
    const on = luckSignPicked.has(k);
    return `<span class="sign-chip${on ? ' on' : ''}${n ? '' : ' zero'} t-${tone}" data-sign="${k}"
      title="点击${on ? '取消' : '只看'}这一类（可多选）">${label}<span class="n">${n}</span></span>`;
  }).join('');
  $$('#scLuckChips [data-sign]').forEach((el) => el.onclick = () => {
    const k = el.dataset.sign;
    if (luckSignPicked.has(k)) luckSignPicked.delete(k); else luckSignPicked.add(k);
    renderLuckChips();
    applyLuckFilter();
  });
}

function luckRowMatched(r) {
  if (luckSignPicked.size && !luckSignPicked.has(luckRowSign(r))) return false;
  const txt = luckPickText.trim();
  if (!txt) return true;
  const parts = txt.split(/[,，、\s]+/).filter(Boolean);
  return parts.some((p) => String(r.code || '').includes(p) || String(r.name || '').includes(p));
}

function applyLuckFilter() {
  if (!luckState) return;
  const rows = luckState.allRows.filter(luckRowMatched);
  paintLuckRows(rows);
  const total = luckState.allRows.length;
  const bits = [];
  if (luckSignPicked.size) bits.push('签档 ' + LUCK_SIGNS.filter(([k]) => luckSignPicked.has(k)).map(([, l]) => l).join('/'));
  if (luckPickText.trim()) bits.push('票 ' + luckPickText.trim());
  $('#scLuckShow').textContent = bits.length
    ? `命中 ${rows.length} / ${total} 行（${bits.join('；')}）`
    : `共 ${total} 行`;
}

function paintLuckRows(rows) {
  if (!luckState) return;
  const { cols, tip } = luckState;
  $('#scTable tbody').innerHTML = rows.map((r) => `<tr data-code="${r.code}" data-name="${r.name}" data-stage="${r.stage || ''}">` +
    cols.map(([k]) => {
      if (k === 'code') return `<td class="code-cell">${r.code}</td>`;
      if (k === 'name') return `<td>${nameWithInd(r)}</td>`;
      if (k === 'sign_label') return `<td class="${luckTone(r)}"${tip(r, k)}><b>${r.sign_label || '—'}</b></td>`;
      if (k === 'n') return `<td${tip(r, k)}>${r.n}</td>`;
      if (k === 'year_span') return `<td class="muted">${r.year_span}</td>`;
      if (k === 'best_hold' || k === 'worst_hold') {
        return `<td class="${cls(r[k])}"${tip(r, k)}>${fmt(r[k])}</td>`;
      }
      if (['median_hold', 'avg_hold', 'win_rate', 'avg_seg1', 'avg_seg2', 'live_so_far'].includes(k)) {
        return `<td class="${cls(r[k])}"${tip(r, k)}>${r[k] === null || r[k] === undefined ? '—' : fmt(r[k])}</td>`;
      }
      return `<td>${fmt(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  if (!rows.length) {
    $('#scTable tbody').innerHTML = '<tr><td colspan="13" style="text-align:center;color:#8b9bb4;padding:18px">当前筛选下没有命中的行——点「清除筛选」回到全榜</td></tr>';
  }
  $$('#scTable tbody tr').forEach((tr) => { if (tr.dataset.code) tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name); });
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));
}

function luckTone(r) { return ({ up: 'up', down: 'down' }[r.sign_tone] || 'muted'); }

$('#scLuckPick').oninput = () => {
  luckPickText = $('#scLuckPick').value;
  clearTimeout(window.__luckPickT);
  window.__luckPickT = setTimeout(applyLuckFilter, 180);
};
$('#scLuckClear').onclick = () => {
  luckSignPicked.clear();
  luckPickText = '';
  $('#scLuckPick').value = '';
  renderLuckChips();
  applyLuckFilter();
};


/* ---------------- 连跌后反弹（前 x 天连跌 → 后 y 天，跑遍整池） ---------------- */
let lastDiveJob = null;

async function runDive() {
  const btn = $('#runScanBtn');
  const x = Math.max(1, Math.min(20, Math.round(+$('#scDiveX').value || 3)));
  const y = Math.max(1, Math.min(60, Math.round(+$('#scDiveY').value || 3)));
  const minDrop = Math.max(0, Math.min(50, +$('#scDiveDrop').value || 0));
  const minHits = Math.max(1, Math.min(1000, Math.round(+$('#scDiveMin').value || 20)));
  const useWin = $('#scDiveRange').value === 'window';
  const noOverlap = !!$('#scDiveNoOverlap').checked;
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
        min_drop: minDrop,
        no_overlap: noOverlap,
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
  const hasBase = base !== null && base !== undefined;
  const strong = rows.filter((r) => (r.n || 0) >= s.min_hits && hasBase && (r.median_hold || 0) > base).length;
  const dropTxt = s.min_drop > 0 ? `且累计跌超 ${s.min_drop}%` : '（不限幅度）';
  const plan = `前 ${s.x} 天连跌${dropTxt} → 后 ${s.y} 天`;
  const downBase = s.base_down_rate;
  $('#scSummary').innerHTML = `
    <div class="metric"><div class="k">有效标的</div><div class="v">${s.ok_count}/${s.total}</div></div>
    <div class="metric"><div class="k">信号总数（次）</div><div class="v">${s.sig_total}</div></div>
    <div class="metric"><div class="k">${s.min_drop > 0 ? '没跌够 n% 被筛' : '停牌/缺口作废'}</div><div class="v muted">${s.drop_skip_total || 0} 条</div></div>
    ${s.no_overlap ? `<div class="metric"><div class="k">不重叠跳过</div><div class="v muted">${s.overlap_skip_total || 0} 条</div></div>` : ''}
    <div class="metric"><div class="k">全池基准中位数</div><div class="v ${cls(base)}">${hasBase ? fmt(base) + '%' : '—'}</div></div>
    <div class="metric"><div class="k">全池基准胜率</div><div class="v">${s.base_win === null || s.base_win === undefined ? '—' : fmt(s.base_win, 1) + '%'}</div></div>
    <div class="metric"><div class="k">全池仍跌（没反弹）</div><div class="v down">${downBase === null || downBase === undefined ? '—' : fmt(downBase, 1) + '%'}</div></div>
    <div class="metric"><div class="k">跑赢基准（样本≥${s.min_hits}次）</div><div class="v up">${strong} 只</div></div>
    <div class="metric big"><div class="k">信号 / 持有</div><div class="v" style="font-size:13px">${plan}</div></div>`;

  $('#scFailed').innerHTML = (s.failed || []).length
    ? `没算出来的 ${s.failed_count} 只（多为本地没缓存或历史太短）：` + s.failed.slice(0, 10).map((f) => `${f.code}${f.name ? ' ' + f.name : ''}（${f.error}）`).join('；')
    : '';

  $('#scExtra').innerHTML = `
    <div style="margin-bottom:4px"><b>信号怎么算</b>：锚点日 D 之前连续 ${s.x} 个交易日每天收盘都比前一天低（严格逐日收跌）
      ${s.min_drop > 0 ? `，<b>且这 ${s.x} 天累计跌幅超过 ${s.min_drop}%</b>（从 D 之前第 ${s.x} 根收盘算到 D 收盘）` : '（不设累计跌幅门槛，只要连跌就算）'}
      → D 收盘买入 → D 之后第 ${s.y} 个交易日收盘卖出。
      只统计卖出日已经在数据里的信号；窗口内有相邻 K 线间隔超 12 天（停牌 / 缺口）的整条作废，作废条数记在「信号次数」的悬停提示里。</div>
    <div style="margin-bottom:4px"><b>为什么要设累计跌幅门槛</b>：只数「连跌几天」会把阴跌和暴跌混在一起——连跌 3 天共跌 1% 和共跌 12% 是两回事。
      设了 n% 之后，统计的就变成「跌得够狠之后，接下来 ${s.y} 天一般怎么走」。n 调大＝只留暴跌后的反弹，样本会明显变少。</div>
    ${s.no_overlap ? `<div style="margin-bottom:4px"><b>不重叠（已开）</b>：一条信号占用的天数＝连跌的 ${s.x} 天 + 持有的 ${s.y} 天，这 ${s.x + s.y} 天里不再产生新信号，下一条必须从上一条卖出日之后重新连跌。
      不开的话，同一段下跌会连着冒出好几个锚点（D、D+1 都可能满足「${s.x} 连跌」），样本高度重叠——一波行情被重复加权，胜率就被摊成「总有反弹」。本轮共跳过 <b>${s.overlap_skip_total || 0}</b> 条重叠候选。</div>` : `<div style="margin-bottom:4px"><b>当前是重叠口径</b>：同一次下跌可能被数成多条信号，样本自相关，胜率/中位数会被夸大。想看客观分布请勾上「不重叠」。</div>`}
    <div style="margin-bottom:4px"><b>「仍跌%」这一列就是「没反弹」的部分</b>：后 ${s.y} 天收盘仍低于买点的次数占比。「深跌≤-3%」是其中跌超 3% 的。
      胜率 + 仍跌 + 横盘（±1% 内）＝ 100%。只看胜率会让人以为跌完总会弹，把这两列一起看才知道真实代价。</div>
    <div style="margin-bottom:4px"><b>为什么给「全池基准」</b>：把全池所有信号混在一起算一个中位数（当前 ${hasBase ? fmt(base) + '%' : '—'}）。
      A 股短期反转本来就弱，多数票的连跌反弹中位数都在 0 附近；单只票中位数明显高于它，才可能是这只票自己的反弹节奏，而不是这轮行情普涨。</div>
    <div><b>这不是买卖信号</b>：它说的是「历史上这种连跌之后，接下来 ${s.y} 天一般怎么走」，历史频率不是预测。信号次数少、胜率刚过 50% 的票，扣掉手续费和滑点就没了。</div>`;

  const cols = [
    ['code', '代码'], ['name', '名称'], ['n', '信号次数'],
    ['median_hold', '中位数%'], ['avg_hold', '平均%'], ['win_rate', '胜率%'],
    ['down_rate', '仍跌%'], ['deep_down_rate', '深跌≤-3%'],
    ['best_hold', '最好%'], ['worst_hold', '最差%'],
    ['avg_drop', '连跌累计%'], ['med_drop', '连跌中位%'],
    ['last_date', '最近信号'], ['last_hold', '最近信号后%'],
    ['sig_span', '信号区间'],
  ];
  rows.forEach((r) => { r.sig_span = r.sig_from && r.sig_to ? `${r.sig_from} ~ ${r.sig_to}` : '—'; });
  const tip = (r, k) => {
    const m = {
      n: [r.gap_skip ? `另有 ${r.gap_skip} 条因停牌 / 缺口作废` : '',
          r.drop_skip ? `另有 ${r.drop_skip} 条连跌但没跌够 ${s.min_drop}% 被筛掉` : '',
          r.overlap_skip ? `另有 ${r.overlap_skip} 条因与已统计信号重叠被跳过` : ''].filter(Boolean).join('；'),
      down_rate: `${r.n} 次里 ${r.down_n} 次后 ${s.y} 天收盘仍低于买点（没反弹）`,
      deep_down_rate: `其中 ${r.deep_down_n} 次后 ${s.y} 天跌超 3%；另有 ${r.flat_n || 0} 次在 ±1% 内横着`,
      median_hold: `${r.n} 次信号里中间那次是 ${fmt(r.median_hold)}%`,
      best_hold: r.best_date ? `最好一次：${r.best_date} 起 ${s.y} 天 ${fmt(r.best_hold)}%` : '',
      worst_hold: r.worst_date ? `最差一次：${r.worst_date} 起 ${s.y} 天 ${fmt(r.worst_hold)}%` : '',
      avg_drop: `连跌 ${s.x} 天的平均累计跌幅（中位 ${fmt(r.med_drop)}%）：跌得越狠反弹空间通常越大，但也可能是真的在崩`,
      med_drop: `连跌 ${s.x} 天累计跌幅的中位数：这个数一定超过 ${s.min_drop}% 才会进榜`,
      last_hold: `最近一次信号在 ${r.last_date}，之后 ${s.y} 天已经走完`,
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
      if (k === 'down_rate' || k === 'deep_down_rate') {
        return `<td class="${cls(-(r[k] || 0))}"${tip(r, k)}>${r[k] === null || r[k] === undefined ? '—' : fmt(r[k])}</td>`;
      }
      if (['median_hold', 'avg_hold', 'win_rate', 'best_hold', 'worst_hold', 'avg_drop', 'med_drop', 'last_hold'].includes(k)) {
        return `<td class="${cls(r[k])}"${tip(r, k)}>${r[k] === null || r[k] === undefined ? '—' : fmt(r[k])}</td>`;
      }
      return `<td>${fmt(r[k])}</td>`;
    }).join('') + '</tr>').join('');
  $$('#scTable tbody tr').forEach((tr) => tr.onclick = () => selectCode(tr.dataset.code, tr.dataset.name));
  makeSortable('#scTable', rows, cols, (r) => selectCode(r.code, r.name));
  $('#scActionBar').style.display = 'none';
}
