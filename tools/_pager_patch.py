import io

p = "static/app.js"
s = io.open(p, encoding="utf-8").read()

# 1) 去掉主结果表的 300 / 800 行硬截断：全量交给分页
pairs = [("rows.slice(0, 300)", "rows"),
         ("list.slice(0, 300)", "list"),
         ("list.slice(0, 800)", "list"),
         ("sorted.slice(0, 300)", "sorted")]
n = 0
for old, new in pairs:
    c = s.count(old)
    n += c
    s = s.replace(old, new)
print("uncapped:", n)

# 2) 分页实现插在 makeSortable 之前
anchor = "function makeSortable(tableSel, rows, cols, onRow) {"
assert s.count(anchor) == 1
pager = u"""/* ---------------- 结果表分页 ---------------- */
// 渲染器照旧把「全部行」写进 tbody，这里抓成 HTML 数组后只画当前页；
// 排序（表头点击）与翻页都走同一条路，所以不会再有「只显示前 300 行」的截断。
const PAGERS = {};
function pagerOf(sel) {
  return PAGERS[sel] || (PAGERS[sel] = { rows: [], page: 1, size: 50, onRow: null, total: 0 });
}
function pagerCapture(sel = '#scTable', onRow) {
  const P = pagerOf(sel);
  if (onRow) P.onRow = onRow;
  P.rows = $$(sel + ' tbody tr').map((tr) => tr.outerHTML);
  P.total = P.rows.length;
  P.page = 1;
  pagerPaint(sel);
}
function pagerPaint(sel = '#scTable') {
  const P = pagerOf(sel);
  const total = P.rows.length;
  const size = P.size > 0 ? P.size : Math.max(total, 1);
  const pages = Math.max(1, Math.ceil(total / size));
  P.page = Math.min(Math.max(1, P.page), pages);
  const start = (P.page - 1) * size;
  const view = P.rows.slice(start, start + size);
  $(sel + ' tbody').innerHTML = view.join('');
  if (sel !== '#scTable') return;
  const bar = $('#scPager');
  if (!bar) return;
  bar.classList.toggle('hidden', total === 0);
  bar.classList.toggle('multi', pages > 1);
  $('#scPgInfo').textContent = total
    ? `共 ${total} 行 · 显示第 ${start + 1}–${start + view.length} 行 · 第 ${P.page}/${pages} 页`
    : '无数据';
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
}

"""
s = s.replace(anchor, pager + anchor)

# 3) makeSortable：排序后全量重画再分页
old_mk = """      const sorted = [...rows].sort((a, b) => numeric ? (b[key] ?? -1e9) - (a[key] ?? -1e9)
        : String(a[key]).localeCompare(String(b[key])));
      table.querySelector('tbody').innerHTML = sorted.map((r) => `<tr data-code=\"${r.code}\" data-name=\"${r.name}\">` +"""
assert s.count(old_mk) == 1, s.count(old_mk)
s = s.replace(old_mk, """      const sorted = [...rows].sort((a, b) => numeric ? (b[key] ?? -1e9) - (a[key] ?? -1e9)
        : String(a[key]).localeCompare(String(b[key])));
      table.querySelectorAll('th').forEach((x) => x.classList.remove('sorted-asc', 'sorted-desc'));
      th.classList.add('sorted-desc');
      table.querySelector('tbody').innerHTML = sorted.map((r) => `<tr data-code=\"${r.code}\" data-name=\"${r.name}\">` +""")

# 4) makeSortable 末尾：绑完表头就分页（首屏 + 每次排序后）
old_tail = """        $('#btCode').value = tr.dataset.code; switchTab('backtest'); runBacktest();
      });
    };
  });
}"""
assert s.count(old_tail) == 1
s = s.replace(old_tail, """        $('#btCode').value = tr.dataset.code; switchTab('backtest'); runBacktest();
      });
      pagerCapture(tableSel, onRow);
    };
  });
  pagerCapture(tableSel, onRow);
}""")

# 5) sortableSub：draw 之后也分页（只对主表）
old_sub = """      draw(sorted);
    };
  });
}"""
assert s.count(old_sub) == 1
s = s.replace(old_sub, """      draw(sorted);
      if (tableSel === '#scTable') pagerCapture('#scTable');
    };
  });
  if (tableSel === '#scTable') pagerCapture('#scTable');
}""")

io.open(p, "w", encoding="utf-8").write(s)
print("app.js patched")
