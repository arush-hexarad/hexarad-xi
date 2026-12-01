// Click-to-sort table headers, shared by the players page and the draft room.
// A header opts in with data-key (and data-type="num" | "role" | "text").
// The Player column sorts by country, then name.
window.HXI = (() => {
  const ROLE_ORDER = {BAT: 0, WK: 1, AR: 2, BOWL: 3};

  function value(raw, type) {
    if (raw === undefined || raw === null || raw === '') return null;
    if (type === 'num') { const n = parseFloat(raw); return Number.isNaN(n) ? null : n; }
    if (type === 'role') return ROLE_ORDER[raw] ?? 9;
    return String(raw).toLowerCase();
  }

  // Blanks (e.g. no pre-season Tests) always sink to the bottom, whichever direction.
  function compare(a, b, dir) {
    if (a === null && b === null) return 0;
    if (a === null) return 1;
    if (b === null) return -1;
    const r = typeof a === 'number' ? a - b : a.localeCompare(b);
    return dir === 'asc' ? r : -r;
  }

  const playerKey = (country, name) => `${country || ''}|${name || ''}`;

  // Wire up the headers of `table`. `state` is {key, dir}; onChange() redraws.
  function headers(table, state, onChange) {
    const ths = [...table.querySelectorAll('thead th[data-key]')];
    const paint = () => ths.forEach(th => {
      const active = th.dataset.key === state.key;
      th.setAttribute('aria-sort', active ? (state.dir === 'asc' ? 'ascending' : 'descending') : 'none');
      th.querySelector('.sort-ind').textContent = active ? (state.dir === 'asc' ? '▲' : '▼') : '';
    });
    ths.forEach(th => {
      th.classList.add('sortable');
      th.tabIndex = 0;
      th.title = th.title || 'Click to sort';
      th.insertAdjacentHTML('beforeend', '<span class="sort-ind" aria-hidden="true"></span>');
      const go = () => {
        if (state.key === th.dataset.key) state.dir = state.dir === 'asc' ? 'desc' : 'asc';
        else {
          state.key = th.dataset.key;
          // Numbers start biggest-first; names and roles start A-Z.
          state.dir = th.dataset.type === 'num' ? 'desc' : 'asc';
        }
        paint();
        onChange();
      };
      th.addEventListener('click', go);
      th.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    });
    paint();
  }

  // Sort a server-rendered table whose rows carry data-<key> attributes.
  function sortRows(table, state) {
    const th = table.querySelector(`thead th[data-key="${state.key}"]`);
    const type = th ? th.dataset.type : 'text';
    const body = table.tBodies[0];
    const rows = [...body.rows].filter(r => r.dataset.player !== undefined);
    rows.sort((a, b) =>
      compare(value(a.dataset[state.key], type), value(b.dataset[state.key], type), state.dir)
      || compare(value(a.dataset.player), value(b.dataset.player), 'asc'));
    rows.forEach(r => body.appendChild(r));
  }

  return {value, compare, playerKey, headers, sortRows};
})();
