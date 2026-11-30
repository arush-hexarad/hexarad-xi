// Sends Cricsheet files one per request (Vercel caps a request at ~4.5 MB).
const MAX_BYTES = 4 * 1024 * 1024;
const PARALLEL = 4;

document.querySelectorAll('.uploader').forEach(box => {
  const kind = box.dataset.kind;
  const bar = box.querySelector('progress');
  const out = box.querySelector('.progress');
  const go = box.querySelector('.upload-go');

  go.addEventListener('click', async () => {
    const all = [...box.querySelector('.pick-folder').files, ...box.querySelector('.pick-files').files];
    const files = all.filter(f => /\.(json|zip)$/i.test(f.name));
    const tooBig = files.filter(f => f.size > MAX_BYTES);
    const queue = files.filter(f => f.size <= MAX_BYTES);
    if (!queue.length) { out.textContent = all.length ? 'No .json or .zip files under 4 MB selected.' : 'Choose a folder or some files first.'; return; }

    go.disabled = true; bar.hidden = false; bar.max = queue.length; bar.value = 0;
    const tally = {used: 0, skipped: 0, failed: [], newPlayers: []};
    let next = 0;
    async function worker() {
      while (next < queue.length) {
        const f = queue[next++];
        const body = new FormData();
        body.append('kind', kind);
        body.append('file', f, f.name);
        try {
          const r = await fetch('/admin/upload-one', {method: 'POST', body});
          const j = await r.json().catch(() => ({error: `HTTP ${r.status}`}));
          if (!r.ok || j.error) tally.failed.push(`${f.name}: ${j.error || r.status}`);
          else { tally.used += j.used; tally.skipped += j.skipped; (j.new_players || []).forEach(p => tally.newPlayers.push(p)); }
        } catch (e) { tally.failed.push(`${f.name}: ${e.message}`); }
        bar.value += 1;
        out.textContent = `${bar.value} / ${queue.length} files sent · ${tally.used} Tests used · ${tally.skipped} outside the window`;
      }
    }
    await Promise.all(Array.from({length: PARALLEL}, worker));

    let summary = `Done: ${tally.used} Tests used, ${tally.skipped} skipped (outside the dates or not a men's Test).`;
    if (kind === 'pool') {
      out.textContent = 'Rebuilding the player pool…';
      const r = await fetch('/admin/pool/rebuild', {method: 'POST'});
      const j = await r.json().catch(() => ({}));
      summary += r.ok ? ` Pool now built from ${j.pool_tests} Tests: ${j.added} players added, ${j.updated} refreshed.` : ' Rebuilding the pool failed; try again.';
    } else if (tally.newPlayers.length) {
      summary += ` New players added to the pool: ${tally.newPlayers.join(', ')}.`;
    }
    if (tooBig.length) summary += ` Too big to send (over 4 MB): ${tooBig.map(f => f.name).join(', ')}.`;
    if (tally.failed.length) summary += ` Failed: ${tally.failed.slice(0, 5).join('; ')}${tally.failed.length > 5 ? '…' : ''}`;
    out.textContent = summary + ' Reload the page to see the updated counts.';
    go.disabled = false;
  });
});
