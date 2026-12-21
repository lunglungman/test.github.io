// 重大事件雷達（issue #38 W6）：觀察清單的除權息、法說會、重大訊息。
const TYPES = { all: '全部', exdiv: '除權息', meeting: '法說會', dividend: '股利', news: '其他重訊' };
const TAG = { exdiv: '除權息', meeting: '法說會', dividend: '股利', news: '重訊' };
let filter = 'all';
let showAll = false;

const STYLE = `<style>
.ev-up { display: grid; gap: 6px; margin-bottom: 16px; }
.ev-row { display: grid; grid-template-columns: 54px 64px minmax(0, 1fr); gap: 10px; align-items: baseline; font-size: .88rem; }
.ev-row .d { font-variant-numeric: tabular-nums; font-weight: 600; }
.ev-row .left { font-size: .78rem; color: var(--muted); white-space: nowrap; }
.ev-row .left.soon { color: var(--primary); font-weight: 700; }
.ev-row .t { min-width: 0; overflow-wrap: anywhere; }
.ev-h { margin: 4px 0 8px; font-size: .86rem; color: var(--muted); font-weight: 600; }
.ev-list { display: grid; gap: 2px; }
.ev-list details { border-bottom: 1px solid var(--border); padding: 7px 0; }
.ev-list details:last-child { border-bottom: 0; }
.ev-list summary { cursor: pointer; list-style: none; display: grid; grid-template-columns: 82px minmax(0, 1fr); gap: 10px; font-size: .88rem; }
.ev-list summary::-webkit-details-marker { display: none; }
.ev-list .when { color: var(--muted); font-size: .8rem; font-variant-numeric: tabular-nums; }
.ev-list .what { min-width: 0; overflow-wrap: anywhere; }
.ev-list .body { margin: 6px 0 2px 92px; font-size: .82rem; color: var(--muted); white-space: pre-wrap; overflow-wrap: anywhere; }
.ev-tag { display: inline-block; font-size: .72rem; padding: 0 6px; margin-right: 6px; border-radius: 5px; border: 1px solid var(--border); color: var(--muted); }
.ev-tag.exdiv, .ev-tag.meeting { border-color: var(--primary); color: var(--primary); }
.ev-more { margin-top: 8px; border: 1px solid var(--border); background: var(--surface); border-radius: 8px; padding: 4px 12px; font-size: .84rem; }
.ev-seg { flex-wrap: wrap; }
.ev-seg small { margin-left: 3px; opacity: .7; }
@media (max-width: 520px) {
  .ev-list summary { grid-template-columns: 1fr; gap: 2px; }
  .ev-list .body { margin-left: 0; }
}
</style>`;

const today = () => {
    const t = new Date(Date.now() + 8 * 36e5);   // 台北日期
    return t.toISOString().slice(0, 10);
};
// 舊資料的股利數字可能是 24.500000
const tidy = t => String(t || '').replace(/(\d+)\.(\d*?)0+(?=\D|$)/g, (m, i, f) => (f ? `${i}.${f}` : i));
const daysBetween = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);
function stamp(iso, fmt) {
    if (!iso) return '';
    const d = new Date(Date.parse(iso) + 8 * 36e5);
    return `${fmt.md(d.toISOString().slice(0, 10))} ${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
}

export default {
    title: '重大事件',
    data: ['events.json'],

    render(el, ctx) {
        const { data, stocks, fmt, color, setSubtitle } = ctx;
        const ev = data['events.json'];
        setSubtitle(ev?.updated ? `更新於 ${stamp(ev.updated, fmt)}` : '');
        if (!stocks.length) { el.innerHTML = '<p class="placeholder">請選擇股票</p>'; return; }

        const wanted = new Set(stocks.map(s => s.symbol));
        const nameOf = s => stocks.find(x => x.symbol === s)?.name;
        const items = (Array.isArray(ev?.items) ? ev.items : []).filter(i => i && wanted.has(i.symbol) && i.date);
        const now = today();
        const who = i => `<span class="name-dot" style="--c:${color(i.symbol)}">${fmt.esc(i.name || nameOf(i.symbol) || i.symbol)}</span>`;

        // 1. 即將到來：除權息用 date，法說會用 factDate
        const upcoming = items.flatMap(i => {
            if (i.type === 'exdiv' && i.date >= now) return [{ ...i, at: i.date }];
            if (i.type === 'meeting' && i.factDate && i.factDate >= now) return [{ ...i, at: i.factDate }];
            return [];
        }).sort((a, b) => a.at.localeCompare(b.at));

        const upHtml = upcoming.length ? `<div class="ev-up">${upcoming.map(i => {
            const n = daysBetween(now, i.at);
            return `<div class="ev-row"><span class="d">${fmt.md(i.at)}</span>
                <span class="left ${n <= 3 ? 'soon' : ''}">${n === 0 ? '今天' : `還有 ${n} 天`}</span>
                <span class="t">${who(i)}　${i.type === 'meeting' ? `<span class="ev-tag meeting">法說會</span>${fmt.esc(i.title)}` : fmt.esc(tidy(i.title))}</span></div>`;
        }).join('')}</div>` : '<p class="placeholder">近期沒有除權息或法說會</p>';

        // 2. 最近公告（30 天內）
        const since = new Date(Date.parse(now) - 30 * 864e5).toISOString().slice(0, 10);
        const recent = items.filter(i => i.type !== 'exdiv' ? i.date >= since : i.date < now && i.date >= since)
            .sort((a, b) => (b.date + (b.time || '')).localeCompare(a.date + (a.time || '')));
        const count = t => t === 'all' ? recent.length : recent.filter(i => i.type === t).length;
        if (filter !== 'all' && !count(filter)) filter = 'all';
        const shown = recent.filter(i => filter === 'all' || i.type === filter);
        const visible = showAll ? shown : shown.slice(0, 20);

        const listHtml = shown.length ? `<div class="ev-list">${visible.map(i => `<details>
            <summary><span class="when">${fmt.md(i.date)}${i.time ? ' ' + fmt.esc(i.time.slice(0, 5)) : ''}</span>
                <span class="what">${who(i)}　<span class="ev-tag ${i.type}">${TAG[i.type] || '重訊'}</span>${fmt.esc(i.title)}</span></summary>
            ${i.detail ? `<div class="body">${fmt.esc(i.detail)}</div>` : ''}
        </details>`).join('')}</div>
        ${shown.length > visible.length ? `<button type="button" class="ev-more">顯示更多（還有 ${shown.length - visible.length} 則）</button>` : ''}`
            : '<p class="placeholder">最近 30 天沒有公告。重大訊息從 2026/12/21 開始每天累積，之後會慢慢變多。</p>';

        const failed = [ev && ev.sources?.exdiv === false && '除權息預告', ev && ev.sources?.news === false && '重大訊息'].filter(Boolean);

        el.innerHTML = `${STYLE}
            <h3 class="ev-h">即將到來</h3>${upHtml}
            <div class="toolbar"><h3 class="ev-h" style="margin:0">最近公告</h3>
                <div class="seg ev-seg" role="group" aria-label="公告類型">${Object.entries(TYPES).map(([k, label]) =>
                    `<button type="button" data-type="${k}" class="${k === filter ? 'active' : ''}" aria-pressed="${k === filter}">${label}<small>${count(k)}</small></button>`).join('')}</div>
            </div>
            ${listHtml}
            ${!ev ? '<p class="small muted">還沒有事件資料，下一次盤後更新後就會出現。</p>' : ''}
            ${failed.length ? `<p class="small muted">${failed.join('、')}這次抓取失敗，顯示上次的資料。</p>` : ''}`;

        el.querySelectorAll('[data-type]').forEach(b => b.addEventListener('click', () => {
            filter = b.dataset.type; showAll = false; this.render(el, ctx);
            el.querySelector(`[data-type="${filter}"]`)?.focus();
        }));
        el.querySelector('.ev-more')?.addEventListener('click', () => { showAll = true; this.render(el, ctx); });
    }
};
