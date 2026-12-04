// Draft room: polls the server and redraws. Small league, so polling is plenty.
const el = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let state = null, busy = false, lastPickCount = -1;
const sort = {key: 'avg', dir: 'desc'};  // kept across the 3-second refreshes
const SORT_TYPES = {player: 'text', role: 'role', tests: 'num', runs: 'num', wickets: 'num', avg: 'num'};
const sortValue = (p, key) => key === 'player' ? HXI.playerKey(p.country, p.name) : p[key];
const flag = c => window.FLAGS && window.FLAGS[c]
  ? `<img class="flag" src="/static/flags/${window.FLAGS[c]}.svg" alt="${esc(c)}" title="${esc(c)}" width="18" height="14">`
  : `<span class="flag flag-text" title="${esc(c)}">${esc((window.ABBR && window.ABBR[c]) || (c || '?').split(' ').map(w => w[0]).join('').toUpperCase())}</span>`;

async function load() {
  try {
    const r = await fetch('/api/draft', {cache: 'no-store'});
    if (!r.ok) throw new Error((await r.json()).error || r.statusText);
    state = await r.json();
    render();
  } catch (e) {
    el('clock').innerHTML = `<span class="err">Can't reach the server: ${esc(e.message)}</span>`;
  }
}

function canPick() {
  return state.status === 'live' && state.on_clock && (state.admin || state.me === state.on_clock.id);
}

function render() {
  const s = state;
  const clock = el('clock');
  if (s.status === 'setup') {
    clock.innerHTML = 'The draft hasn\'t started yet. Browse the pool below while you wait.';
  } else if (s.status === 'done' || !s.on_clock) {
    clock.innerHTML = '<strong>Draft complete.</strong> Head to the <a href="/">table</a> and pick a captain on your team page.';
  } else {
    const mine = s.me === s.on_clock.id;
    clock.className = 'clock' + (mine ? ' you' : '');
    clock.innerHTML = `${s.status === 'paused' ? '<span class="tag">paused</span> ' : ''}
      Pick <strong>${s.pick_no}</strong> of ${s.total_picks} · Round ${s.round} of ${s.rounds} ·
      On the clock: <strong>${esc(s.on_clock.team)}</strong> <span class="muted">(${esc(s.on_clock.name)})</span>${mine ? ' · <strong>your pick!</strong>' : ''}
      ${s.admin && !mine ? '<span class="muted small"> (as commissioner you can pick for them)</span>' : ''}`;
    if (mine && s.picks.length !== lastPickCount && lastPickCount !== -1) document.title = 'Your pick! · Draft';
    else if (!mine) document.title = 'Draft';
  }
  lastPickCount = s.picks.length;
  renderPool(); renderBoard(); renderMine();
}

function renderPool() {
  const q = el('q').value.toLowerCase(), c = el('fc').value, r = el('fr').value;
  const minTests = el('fm').checked ? (window.MIN_TESTS || 0) : 0;
  const allowed = new Set(state.allowed_roles), pickable = canPick();
  const type = SORT_TYPES[sort.key];
  const rows = state.pool
    .filter(p => p.name.toLowerCase().includes(q) && (!c || p.country === c) && (!r || p.role === r) && (p.tests || 0) >= minTests)
    .sort((a, b) => HXI.compare(HXI.value(sortValue(a, sort.key), type), HXI.value(sortValue(b, sort.key), type), sort.dir)
      || HXI.compare(HXI.value(sortValue(a, 'player'), 'text'), HXI.value(sortValue(b, 'player'), 'text'), 'asc'));
  el('pool').querySelector('tbody').innerHTML = rows.slice(0, 300).map(p => {
    const ok = pickable && allowed.has(p.role);
    const title = pickable && !ok ? `title="A ${p.role} now would break the squad minimums"` : '';
    return `<tr><td class="player">${flag(p.country)}${esc(p.name)}</td><td><span class="role role-${p.role}">${p.role}</span></td>
      <td class="num hide-sm">${p.tests || ''}</td><td class="num hide-sm">${p.runs || ''}</td><td class="num hide-sm">${p.wickets || ''}</td>
      <td class="num"><strong>${p.avg ?? '–'}</strong></td>
      <td>${pickable ? `<button class="small" ${ok ? '' : 'disabled'} ${title} onclick="pick('${esc(p.id)}', '${esc(p.name).replace(/'/g, '')}')">Pick</button>` : ''}</td></tr>`;
  }).join('') || `<tr><td colspan="7" class="muted">No players match.${el('fm').checked ? ` Untick “${window.MIN_TESTS}+ Tests only” to see players with fewer Tests.` : ''}</td></tr>`;
}

function renderBoard() {
  const s = state, ms = s.managers, n = ms.length;
  if (!n) { el('board').innerHTML = ''; return; }
  const byPick = Object.fromEntries(s.picks.map(p => [p.pick_no, p]));
  let html = '<thead><tr><th>Rd</th>' + ms.map(m => `<th title="${esc(m.name)}">${esc(m.team)}</th>`).join('') + '</tr></thead><tbody>';
  for (let rd = 1; rd <= s.rounds; rd++) {
    html += `<tr><td class="muted">${rd}${rd % 2 ? '→' : '←'}</td>`;
    for (let i = 0; i < n; i++) {
      const pos = rd % 2 ? i : n - 1 - i;
      const pickNo = (rd - 1) * n + pos + 1;
      const p = byPick[pickNo];
      const now = pickNo === s.pick_no && s.status !== 'done';
      html += `<td class="${now ? 'now' : ''}">${p ? `${flag(p.country)}${esc(p.name)} <span class="role role-${p.role}">${p.role}</span>` : (now ? '…' : '')}</td>`;
    }
    html += '</tr>';
  }
  el('board').innerHTML = html + '</tbody>';
}

function renderMine() {
  const s = state;
  if (!s.me) { el('mine').innerHTML = '<span class="muted small">Signed in as commissioner (not a manager).</span>'; return; }
  const picks = s.picks.filter(p => p.manager_id === s.me);
  const count = role => picks.filter(p => p.role === role).length;
  el('mine').innerHTML = `<h3>Your squad (${picks.length}/${s.rounds})</h3>
    <p class="small">WK ${count('WK')}/${s.mins.WK} · BAT ${count('BAT')}/${s.mins.BAT} · BOWL ${count('BOWL')}/${s.mins.BOWL} · AR ${count('AR')} (fills either)
    ${s.my_shortfall ? `<br><span class="muted">Still need at least ${s.my_shortfall} specific role pick(s).</span>` : ''}</p>
    <ol class="small squad-list">${picks.map(p => `<li>${flag(p.country)}${esc(p.name)} <span class="role role-${p.role}">${p.role}</span></li>`).join('')}</ol>`;
}

async function pick(id, name) {
  if (busy) return;
  if (!confirm(`Draft ${name}?`)) return;
  busy = true;
  try {
    const r = await fetch('/api/draft/pick', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({player_id: id, as_admin: state.admin && state.me !== state.on_clock?.id})});
    const body = await r.json();
    if (!r.ok) alert(body.error);
  } finally { busy = false; load(); }
}

['q', 'fc', 'fr', 'fm'].forEach(id => el(id).addEventListener('input', () => state && renderPool()));
HXI.headers(el('pool'), sort, () => state && renderPool());
// Poll fast while picks are happening, slowly before the start, and stop once it's over.
async function loop() {
  await load();
  if (state && state.status === 'done') return;
  setTimeout(loop, state && state.status === 'live' ? 3000 : 15000);
}
loop();
