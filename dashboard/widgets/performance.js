// 走勢與報酬
// - 短期（5 日～1 年）：prices.json 日資料
// - 長期（5 年、全部）：history.json 月資料（由每小時排程從證交所回補）
// 報酬一律用「漲跌幅連乘」計算（以參考價為準，除權息不會變成假跌幅，等同含權息報酬）。

const PERIODS = [[5, '5 日'], [22, '1 個月'], [66, '3 個月'], [130, '6 個月'], [250, '1 年'], ['5y', '5 年'], ['all', '全部']];
const state = { mode: 'cumulative', period: 22, base: 'own', scale: 'log' };

const isLong = p => p === '5y' || p === 'all';

function seg(options, key, label) {
    return `<div class="seg" role="group" aria-label="${label}">${options.map(([value, text]) =>
        `<button type="button" data-${key}="${value}" class="${String(value) === String(state[key]) ? 'active' : ''}"
            aria-pressed="${String(value) === String(state[key])}">${text}</button>`).join('')}</div>`;
}

/** 由一串期間報酬（%，可含 null）算出累積報酬序列：第一個有值的點為 0%，之後連乘 */
function cumulate(returns, startIndex) {
    let growth = 1;
    return returns.map((r, i) => {
        if (startIndex < 0 || i < startIndex) return null;
        if (i > startIndex && Number.isFinite(r)) growth *= 1 + r / 100;
        return (growth - 1) * 100;
    });
}

/** 年化報酬與最大回檔（輸入累積報酬序列 %、每年期數） */
function stats(cum, perYear) {
    const pts = cum.filter(v => v != null);
    if (pts.length < 2) return { total: null, cagr: null, mdd: null, years: 0 };
    const growth = pts.map(v => 1 + v / 100);
    const total = (growth.at(-1) - 1) * 100;
    const years = (pts.length - 1) / perYear;
    const cagr = years >= 1 ? (growth.at(-1) ** (1 / years) - 1) * 100 : null;
    let peak = growth[0], mdd = 0;
    for (const g of growth) { peak = Math.max(peak, g); mdd = Math.min(mdd, g / peak - 1); }
    return { total, cagr, mdd: mdd * 100, years };
}

export default {
    title: '走勢與報酬',
    data: ['prices.json', 'history.json'],

    render(el, ctx) {
        const { data, stocks, color, fmt, charts, setSubtitle } = ctx;
        const long = isLong(state.period);
        let labels = [], results = [], perYear = 250, note = '';

        if (!long) {
            // ---------- 日資料 ----------
            const prices = data['prices.json']?.symbols || {};
            const entries = stocks.map(s => ({ ...s, byDate: new Map((prices[s.symbol]?.rows || []).filter(r => r?.date).map(r => [r.date, r])) }));
            const dates = [...new Set(entries.flatMap(e => [...e.byDate.keys()]))].sort().slice(-state.period);
            labels = dates.map(fmt.md);
            setSubtitle(dates.length ? `${fmt.md(dates[0])}–${fmt.md(dates.at(-1))}` : '');
            results = entries.map(e => {
                const rows = dates.map(d => e.byDate.get(d));
                const first = rows.findIndex(r => Number.isFinite(r?.close));
                const cum = cumulate(rows.map(r => r?.pct ?? null), first);
                return { symbol: e.symbol, name: e.name, color: color(e.symbol), start: dates[first],
                    cum, values: state.mode === 'daily' ? rows.map(r => r?.pct ?? null) : cum };
            });
        } else {
            // ---------- 月資料 ----------
            perYear = 12;
            const hist = data['history.json']?.symbols || {};
            const entries = stocks.map(s => ({ ...s, h: hist[s.symbol], byMonth: new Map((hist[s.symbol]?.months || []).map(m => [m[0], m])) }));
            let months = [...new Set(entries.flatMap(e => [...e.byMonth.keys()]))].sort();
            if (state.period === '5y') months = months.slice(-61);
            if (state.period === 'all' && state.base === 'common') {
                const firsts = entries.map(e => [...e.byMonth.keys()].sort()[0]).filter(Boolean);
                const start = firsts.sort().at(-1);
                if (start) months = months.filter(m => m >= start);
            }
            labels = months.map(fmt.ym);
            const pending = entries.filter(e => e.h && !e.h.complete);
            if (pending.length) note = `歷史資料回補中：${pending.map(e => e.name).join('、')}（每小時自動補一段，約一天補完）`;
            setSubtitle(months.length ? `${fmt.ym(months[0])}–${fmt.ym(months.at(-1))}` : '');
            results = entries.map(e => {
                const rows = months.map(m => e.byMonth.get(m));
                const first = rows.findIndex(Boolean);
                const cum = cumulate(rows.map(r => r?.[2] ?? null), first);
                return { symbol: e.symbol, name: e.name, color: color(e.symbol), start: months[first],
                    cum, values: state.mode === 'daily' ? rows.map(r => r?.[2] ?? null) : cum };
            });
        }

        // ---------- 版面 ----------
        const modes = [['cumulative', '累積報酬'], ['daily', long ? '每月漲跌' : '每日漲跌']];
        el.innerHTML = `
            <div class="toolbar">
                ${seg(modes, 'mode', '圖表')}
                ${seg(PERIODS, 'period', '期間')}
            </div>
            ${long ? `<div class="toolbar">
                ${state.period === 'all' ? seg([['own', '各自從上市起算'], ['common', '共同起點']], 'base', '起算點') : '<span></span>'}
                ${state.mode === 'cumulative' ? seg([['log', '對數刻度'], ['linear', '一般刻度']], 'scale', '刻度') : ''}
            </div>` : ''}
            ${note ? `<p class="muted small">${fmt.esc(note)}</p>` : ''}
            <div class="perf-chart"></div>
            <p class="muted">${long ? '長期報酬（含權息，以月資料計算）' : '期間報酬排行'}</p>
            <div class="perf-rank"></div>`;

        const chart = el.querySelector('.perf-chart');
        if (results.some(r => r.values.some(v => v != null))) {
            chart.insertAdjacentHTML('beforebegin', `<div class="legend">${results.map(r =>
                `<span><i style="--c:${r.color}"></i>${fmt.esc(r.name)}</span>`).join('')}</div>`);
            charts.lineChart(chart, {
                labels, series: results, yFormat: long ? v => fmt.pct(v, 0) : fmt.pct,
                log: long && state.mode === 'cumulative' && state.scale === 'log'
            });
        } else {
            chart.innerHTML = `<p class="placeholder">${long ? '長期資料尚未產生，排程回補後就會出現。' : '無股價資料'}</p>`;
        }

        const rank = el.querySelector('.perf-rank');
        const rows = results.map(r => ({ ...r, ...stats(r.cum, perYear) }));
        if (!rows.length) {
            rank.textContent = '—';
        } else if (!long) {
            charts.hbars(rank, {
                items: rows.map(r => ({ label: r.name, value: r.total, color: r.color }))
                    .sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity)),
                signed: true, format: fmt.pct
            });
        } else {
            rows.sort((a, b) => (b.cagr ?? -Infinity) - (a.cagr ?? -Infinity));
            rank.innerHTML = `<div class="table-scroll"><table class="data">
                <thead><tr><th>股票</th><th class="hide-sm">起算</th><th>年數</th><th>總報酬</th><th>年化報酬</th><th>最大回檔</th></tr></thead>
                <tbody>${rows.map(r => `<tr>
                    <td><span class="name-dot" style="--c:${r.color}">${fmt.esc(r.name)}</span></td>
                    <td class="hide-sm">${r.start ? fmt.ym(r.start) : '—'}</td>
                    <td>${r.years ? r.years.toFixed(1) : '—'}</td>
                    <td class="${fmt.dir(r.total)}">${fmt.pct(r.total, 0)}</td>
                    <td class="${fmt.dir(r.cagr)}">${fmt.pct(r.cagr, 1)}</td>
                    <td class="down">${r.mdd == null ? '—' : fmt.pct(r.mdd, 0)}</td>
                </tr>`).join('')}</tbody></table></div>
                <p class="muted small">年化報酬：期間內平均每年的複利報酬（不滿一年不計）。最大回檔：期間內從最高點往下跌的最大幅度（以月底價格計，盤中跌幅可能更深）。</p>`;
        }

        for (const key of ['mode', 'period', 'base', 'scale']) {
            el.querySelectorAll(`[data-${key}]`).forEach(b => b.addEventListener('click', () => {
                const v = b.dataset[key];
                state[key] = key === 'period' && !isLong(v) ? Number(v) : v;
                this.render(el, ctx);
                el.querySelector(`[data-${key}="${v}"]`)?.focus();
            }));
        }
    }
};
