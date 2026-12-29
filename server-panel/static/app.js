const $ = selector => document.querySelector(selector);
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date = seconds => seconds ? new Date(seconds * 1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}) : '—';
const bytes = value => value >= 1024 ** 3 ? (value / 1024 ** 3).toFixed(1) + ' GB' : (value / 1024 ** 2).toFixed(1) + ' MB';
let debugMode = false;
let csrf = '', state = null, view = 'servers', polling = false, settingsLoaded = false, toastTimer, subscriptionSynced = false, selectedServerId = '';
const titles = {servers:'Server room',console:'Server console',updates:'Pack updates',backups:'World backups',processes:'Process watches',settings:'Your settings'};

// Change only when publishing a new set of panel release notes in #changes.
const changelogId = 'server-stats-and-themes';
const preferences = new Map();
function preference(key, value) {
  if (value !== undefined) preferences.set(key, value);
  try {
    if (value !== undefined) localStorage.setItem(key, value);
    return localStorage.getItem(key) ?? preferences.get(key);
  } catch { return preferences.get(key); }
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $('#theme').textContent = theme === 'dark' ? 'Light mode' : 'Dark mode';
  $('meta[name="theme-color"]').content = theme === 'dark' ? '#14171d' : '#ebebeb';
}
applyTheme(preference('panel-theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
$('#theme').onclick = () => {
  const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  preference('panel-theme', theme);
  applyTheme(theme);
};

function renderMetrics(stats = {}) {
  const readings = [
    ['TPS', stats.tps?.toFixed(1), 'Ticks per second'],
    ['Players', stats.players == null ? null : stats.players + ' / ' + stats.capacity, 'Online / maximum'],
    ['RAM', stats.memory == null ? null : bytes(stats.memory), 'Service memory usage'],
    ['CPU', stats.cpu == null ? null : stats.cpu + '%', '100% equals one CPU core']
  ];
  $('#metrics').innerHTML = readings.map(([label, value, hint]) =>
    `<div title="${hint}"><span>${label}</span><strong>${escapeHTML(value ?? '—')}</strong></div>`).join('');
}
let metricsRequest = 0;
async function updateMetrics() {
  const request = ++metricsRequest;
  const server = state?.servers.find(s => s.id === selectedServerId);
  if (debugMode || !server || server.status !== 'active' || view !== 'servers') return;
  const stats = await api('/servers/' + server.id + '/metrics', {}).catch(() => ({}));
  if (request === metricsRequest && server.id === selectedServerId && csrf) renderMetrics(stats);
}

async function api(path, body) {
  const options = {credentials:'same-origin',cache:'no-store'};
  if (body !== undefined) Object.assign(options, {method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)});
  const response = await fetch('/api' + path, options);
  let result;
  try { result = await response.json(); } catch (_) { throw new Error('The server returned an unexpected response. Check your connection.'); }
  if (!response.ok) {
    if (response.status === 401 && path !== '/login') showLogin();
    throw new Error(result.error || 'The request failed.');
  }
  return result;
}
function toast(message) { clearTimeout(toastTimer); $('#toast').textContent = message; $('#toast').hidden = false; toastTimer = setTimeout(() => $('#toast').hidden = true, 6000); }
function showLogin() { csrf=''; $('#debug-notice').close(); $('#changes').close(); state=null; subscriptionSynced=false; $('#shell').hidden=true; $('#login').hidden=false; }
function showShell() {
  if (new URLSearchParams(location.search).get('open') === 'obama') {
    location.replace('/obama/');
    return;
  }
  $('#login').hidden=true; $('#shell').hidden=false;
  $('#debug-notice-banner').hidden = !debugMode;
  if (debugMode) $('#debug-notice').showModal();
  else showChangelog();
}
function showChangelog() {
  if (csrf && preference('panel-changelog') !== changelogId) {
    $('#changes').showModal();
    preference('panel-changelog', changelogId);
  }
}
$('#debug-notice').addEventListener('close', showChangelog);
function busy() { return state?.jobs.some(j => j.status === 'running'); }
function statusTag(status) {
  const healthy = ['active','up'].includes(status), failed = ['failed','down'].includes(status);
  const labels = {active:'Running',inactive:'Stopped',failed:'Failed',up:'Up',down:'Down','not-installed':'Ready to set up','install-missing':'Installation files missing',activating:'Starting',deactivating:'Stopping',unknown:'Unknown',debug:'Debug mode'};
  return `<span class="status ${healthy?'up':failed?'down':''}">${escapeHTML(labels[status] || status)}</span>`;
}
function switchView(name) {
  if (!titles[name]) name='servers'; view=name;
  document.querySelectorAll('.view').forEach(element => element.hidden=element.id !== 'view-' + name);
  document.querySelectorAll('[data-view]').forEach(button => button.classList.toggle('active',button.dataset.view === name));
  $('#page-title').textContent=titles[name];
  history.replaceState(null,'','#'+name);
  if (name === 'servers' && state) updateMetrics();
  if (name === 'console') loadConsole().catch(error => toast(error.message));
}
function serverById(id) { const server=state?.servers.find(s => s.id === id); if (!server) throw new Error('Server is no longer available. Refresh the page.'); return server; }
function modal(title, content, submitLabel, handler) {
  $('#modal-content').innerHTML=`<form id="modal-form"><h2>${escapeHTML(title)}</h2>${content}<p class="modal-error" role="alert"></p><div class="modal-actions"><button type="button" id="cancel-modal" class="secondary">Cancel</button><button type="submit" class="primary">${escapeHTML(submitLabel)}</button></div></form>`;
  $('#cancel-modal').onclick=() => $('#modal').close();
  $('#modal-form').onsubmit=async event => {
    event.preventDefault(); const form=event.currentTarget, button=form.querySelector('[type=submit]'); button.disabled=true;
    try { await handler(new FormData(form)); $('#modal').close(); await refresh(); }
    catch(error) { $('.modal-error').textContent=error.message; }
    finally { button.disabled=false; }
  };
  $('#modal').showModal();
}
function renderPreload(server) {
  const panel = $('#atm10-preload'), preload = server?.preload;
  panel.hidden = !preload;
  if (!preload) return;
  const {phase, processed, total, covered_radius, options, pause_delayed} = preload;
  const labels = {running:'Running', starting:'Starting', pausing:'Pausing', complete:'Complete', stopped:'Stopped',
    failed:'Generation reported errors', unconfirmed:'Checking server response', idle:'Idle'};
  const percent = total ? Math.min(100, 100 * processed / total) : 0;
  const progress = total ? `<progress aria-label="Chunk preload progress" max="${total}" value="${processed}"></progress>
    <p class="muted">${processed.toLocaleString()} of ${total.toLocaleString()} chunks processed · <strong>${percent.toFixed(1)}%</strong></p>` : '';
  const coverage = covered_radius === null ? 'Saved coverage is incomplete at the Overworld origin.'
    : `Region files contain saved chunks throughout a ${((2 * covered_radius + 1) * 16).toLocaleString()}-block square around the origin.`;
  const canStart = server.status === 'active' && !busy() && options.length &&
    !['starting', 'running', 'unconfirmed', 'pausing'].includes(phase);
  const pause = ['running', 'pausing'].includes(phase)
    ? `<button class="secondary" data-pause-preload ${phase === 'pausing' || busy() ? 'disabled' : ''}>Pause preload</button>`
    : '';
  const html = `<div class="card-top"><h3>Overworld preload</h3><span class="status">${pause_delayed ? 'Waiting for server' : labels[phase]}</span></div>
    ${pause_delayed ? '<p class="muted">Minecraft has not confirmed the pause yet.</p>' : ''}
    ${progress}<p class="muted">${coverage}</p>
    <button class="primary" data-start-preload ${canStart ? '' : 'disabled'}>Expand preloaded area</button>
    ${pause}`;
  if (panel.preloadHtml !== html) {
    panel.innerHTML = html;
    panel.preloadHtml = html;
  }
}

function preloadDialog() {
  const {options} = serverById('atm10').preload;
  const sizes = options.map(({radius, total, missing}) =>
    `<option value="${radius}">${((radius * 2 + 1) * 16).toLocaleString()} blocks wide · ${total.toLocaleString()} total chunks · ${missing.toLocaleString()} without saved data</option>`).join('');
  modal('Expand the ATM10 preload', `<label>Target area<select name="radius" required>${sizes}</select></label>
    <p class="fine">Start while the server is empty. Preload pauses when a player connects. Choose the same area to resume using saved chunks.</p>`,
    'Start preload', async data => {
      const result = await api('/servers/atm10/preload', {radius:Number(data.get('radius'))});
      toast(result.message);
    });
}

function render() {
  const running=state.servers.filter(s => s.status === 'active').length;
  const today=new Date(), year=today.getFullYear(), month=today.getMonth();
  const firstDay=(new Date(year,month,1).getDay()+6)%7;
  const daysInMonth=new Date(year,month+1,0).getDate();
  const eventDays=new Set(state.events.filter(event=>{const day=new Date(event.at*1000);return day.getFullYear()===year&&day.getMonth()===month;}).map(event=>new Date(event.at*1000).getDate()));
  $('#calendar-month').textContent=today.toLocaleDateString([],{month:'long',year:'numeric'});
  $('#activity-calendar').innerHTML='<span class="weekday">M</span><span class="weekday">T</span><span class="weekday">W</span><span class="weekday">T</span><span class="weekday">F</span><span class="weekday">S</span><span class="weekday">S</span>'+Array(firstDay).fill('<span aria-hidden="true"></span>').join('')+Array.from({length:daysInMonth},(_,index)=>{const day=index+1;return `<span class="calendar-day ${day===today.getDate()?'today':''} ${eventDays.has(day)?'has-event':''}" ${eventDays.has(day)?'title="Activity recorded"':''}>${day}</span>`;}).join('');
  const query=$('#server-search').value.trim().toLowerCase();
  const visibleServers=state.servers.filter(s=>`${s.name} ${s.pack} ${s.version}`.toLowerCase().includes(query));
  if(!visibleServers.some(s=>s.id===selectedServerId)) selectedServerId=visibleServers[0]?.id || '';
  $('#server-count').textContent=String(visibleServers.length);
  $('#server-list').innerHTML=visibleServers.length ? visibleServers.map(server=>`<button class="server-list-item ${server.id===selectedServerId?'selected':''}" data-select-server="${escapeHTML(server.id)}" aria-pressed="${server.id===selectedServerId}"><span class="server-avatar" aria-hidden="true">${escapeHTML(server.name.slice(0,1).toUpperCase())}</span><span class="server-list-copy"><strong>${escapeHTML(server.name)}</strong><small>${escapeHTML(server.version)}</small></span>${statusTag(server.status)}</button>`).join('') : '<p class="picker-empty">No servers match your search.</p>';
  $('#selected-server-title').textContent=state.servers.find(s=>s.id===selectedServerId)?.name || 'Server overview';
  const metrics = $('#metrics');
  const selected = visibleServers.find(s => s.id === selectedServerId);
  metrics.hidden = debugMode || !selected?.installed;
  if (metrics.dataset.server !== selectedServerId || selected?.status !== 'active') renderMetrics();
  metrics.dataset.server = selectedServerId;
  updateMetrics();
  $('#summary').innerHTML=`<div class="summary-item"><strong>${debugMode ? '—' : running}<span> / ${state.servers.length}</span></strong><span>servers running</span></div><div class="summary-item"><strong>${state.watches.length}</strong><span>processes watched</span></div><div class="summary-item"><strong>${state.backups.length}</strong><span>saved snapshots</span></div>`;
  $('#server-cards').innerHTML=visibleServers.filter(server=>server.id===selectedServerId).map(server => `<article class="panel server-card"><div class="card-top"><span class="pack-label">${escapeHTML(server.pack === 'atm10' ? 'MODDED · ATM10' : server.pack.toUpperCase() + ' · MINECRAFT')}</span>${statusTag(server.status)}</div><h3>${escapeHTML(server.name)}</h3><p class="description">${debugMode ? 'Managed by Aiden during debug mode.' : server.status==='install-missing' ? 'Reset setup to install a new copy of ATM10.' : server.installed ? 'Your world is ' + (server.status === 'active'?'online.':'waiting for you.') : 'A new world is waiting. Review the latest pack to get started.'}</p><div class="card-details"><span>VERSION<strong>${escapeHTML(server.version)}</strong></span><span>PORT<strong>${escapeHTML(server.port || 'From server settings')}</strong></span><span>BACKUPS<strong>${state.backups.filter(b=>b.server===server.id).length} saved</strong></span></div><div class="button-row">${server.status==='install-missing' ? `<button data-reset-install="${server.id}" class="primary" ${debugMode||busy()?'disabled':''}>Reset to install state</button>` : server.installed ? `<button data-server-action="start" data-id="${server.id}" class="primary" ${debugMode||busy()||server.status==='active'?'disabled':''}>Start</button><button data-server-action="stop" data-id="${server.id}" class="secondary" ${debugMode||busy()||server.status!=='active'?'disabled':''}>Stop</button><button data-server-action="restart" data-id="${server.id}" class="secondary" ${debugMode||busy()?'disabled':''}>Restart</button><button data-open-console="${server.id}" class="text-button" ${debugMode?'disabled':''}>Console</button>` : `<button data-review="${server.id}" class="primary" ${debugMode||busy()||!state.release?'disabled':''}>Set up ATM10</button>`}<button data-server-settings="${server.id}" class="text-button">Settings</button></div></article>`).join('') || '<div class="empty"><h3>No server selected.</h3><p>Search for a server or add one to get started.</p></div>';
  renderPreload(visibleServers.find(server => server.id === selectedServerId));
  $('#activity').innerHTML=state.events.length ? state.events.slice(0,12).map(event=>`<div class="activity-item"><span class="event-kind">${escapeHTML(event.kind)}</span><span>${escapeHTML(event.message)}</span><time>${date(event.at)}</time></div>`).join('') : '<div class="empty"><h3>A fresh start.</h3><p>Your server activity will appear here.</p></div>';
  const latestJob=state.jobs.find(j=>j.status==='running') || state.jobs[0];
  const showJob=latestJob && (latestJob.status !== 'complete' || Date.now()/1000-latestJob.updated<90);
  $('#job-banner').hidden=!showJob;
  if(showJob) { $('#job-banner').className='notice'+(latestJob.status==='failed'?' error':''); $('#job-banner').innerHTML=`<strong class="${latestJob.status==='running'?'busy':''}">${escapeHTML(serverById(latestJob.server).name)} · ${escapeHTML(latestJob.action)} · ${escapeHTML(latestJob.stage)}</strong>${escapeHTML(latestJob.detail || (latestJob.status==='running'?'You can leave this page. The operation will continue on the server.':''))}`; }
  const options=state.servers.map(s=>`<option value="${s.id}">${escapeHTML(s.name)}</option>`).join('');
  if($('#console-server').innerHTML!==options) { const selected=$('#console-server').value; $('#console-server').innerHTML=options; if(state.servers.some(s=>s.id===selected)) $('#console-server').value=selected; }
  $('#new-backup').disabled = debugMode;
  $('#debug-notice-banner').hidden = !debugMode;
  $('#console-refresh').disabled = debugMode;
  $('#command').disabled = debugMode;
  $('#command-form button').disabled = debugMode;
  $('#console-help').hidden = debugMode;
  $('#console-debug-help').hidden = !debugMode;
  if (debugMode) $('#console-output').textContent = '';
  renderRelease(); renderBackups(); renderWatches();
  if(!settingsLoaded) { $('#ntfy-url').value=state.notifications.ntfy_url; settingsLoaded=true; }
  $('#ntfy-topic').value=state.notifications.ntfy_url ? new URL(state.notifications.ntfy_url).pathname.slice(1) : '';
  const delivery=state.notifications.ntfy_delivery||{};
  $('#ntfy-status').textContent=delivery.status==='accepted' ? `ntfy accepted the last message at ${date(delivery.at)}. This confirms the server sent it; your phone still needs the matching subscription and notification permission.` : delivery.status==='retrying' ? `Delivery failed (${delivery.error}). Retrying automatically. Last attempt: ${date(delivery.at)}.` : 'No delivery result yet. Subscribe on your phone, then send a test.';
  $('#cf-status').textContent=state.settings.curseforge_key_set?'An API key is configured. Leave the field empty and save to remove it.':'Using the public CurseForge website feed.';
  $('#push-status').textContent=`${state.notifications.subscribers} device subscription${state.notifications.subscribers===1?'':'s'} · ${state.notifications.pending} queued notification${state.notifications.pending===1?'':'s'}.`;
}
function renderRelease() {
  const release=state.release, check=state.release_check, servers=state.servers.filter(s=>s.pack==='atm10');
  const available=release && servers.some(s=>s.file_id!==release.file_id);
  $('#update-badge').hidden=!available; $('#update-badge').textContent=available?'1':'';
  let content=check.error?`<div class="notice error">${escapeHTML(check.error)} The last successfully checked release is shown below when available.</div>`:'';
  if(!release) { $('#release-content').innerHTML=content+'<div class="empty"><h3>Let’s find your next adventure.</h3><p>Check for a stable ATM10 release to see its notes and server files.</p></div>'; return; }
  content+=`<article class="panel padded"><div class="release-hero"><div><p class="eyebrow">ALL THE MODS 10</p><div class="release-version">${escapeHTML(release.version)}</div><p class="release-meta">Stable server release · ${bytes(release.size)}<br>Published ${escapeHTML(new Date(release.published).toLocaleDateString())}</p></div><div>${servers.map(s=>`<p class="muted">${escapeHTML(s.name)}: ${escapeHTML(s.version)}</p><button data-review="${s.id}" class="primary" ${debugMode||busy()||s.status==='install-missing'||s.file_id===release.file_id?'disabled':''}>${s.file_id===release.file_id?'Up to date':s.installed?'Review update':'Review installation'}</button>`).join('')}</div></div><h3>Release notes</h3><pre class="notes">${escapeHTML(release.notes||'No release notes were provided.')}</pre><p class="fine"><a href="${escapeHTML(release.url)}" target="_blank" rel="noopener noreferrer">View official release on CurseForge</a> · Last checked ${date(check.at)}</p><div class="step-list"><span>Previous version backed up</span><span>World copied separately</span><span>Startup checked</span></div></article>`;
  $('#release-content').innerHTML=content;
}
function renderBackups() {
  $('#backup-list').innerHTML=state.backups.length?`<div class="panel table-wrap"><table class="table"><thead><tr><th>World / version</th><th>Created</th><th>Size</th><th></th></tr></thead><tbody>${state.backups.map(b=>`<tr><td>${escapeHTML(serverById(b.server).name)}<span class="subtext">${escapeHTML(b.version)} · ${escapeHTML(b.reason)}</span></td><td>${date(b.created)}</td><td>${bytes(b.size)}</td><td><button class="secondary" data-restore="${escapeHTML(b.id)}" data-id="${b.server}" ${debugMode||busy()?'disabled':''}>Restore</button></td></tr>`).join('')}</tbody></table></div>`:'<div class="empty"><h3>Your safety net starts here.</h3><p>Create a snapshot, or let the first pack update make one for you.</p></div>';
  $('#bundled-backups').innerHTML=state.servers.filter(s=>s.backup_mod.installed.length||s.backup_mod.archives.length).map(s=>`<div class="section-heading"><h2>${escapeHTML(s.name)} · Backup mod</h2>${s.backup_mod.simplebackups?`<button data-server-action="mod-backup" data-id="${s.id}" class="secondary" ${debugMode||busy()||s.status!=='active'?'disabled':''}>Ask SimpleBackups to save</button>`:''}</div><article class="panel padded"><p class="muted">${escapeHTML(s.backup_mod.installed.join(', ')||'Existing backup archives')} · Mod archives preserve world data; full snapshots above also preserve the server installation.</p>${s.backup_mod.archives.map(b=>`<p class="fine">${escapeHTML(b.path)} · ${bytes(b.size)} · ${date(b.created)}</p>`).join('')||'<p class="fine">No ZIP archives found yet.</p>'}</article>`).join('');
}
function renderWatches() {
  $('#watch-list').innerHTML = state.watches.length ? `<div class="panel">${state.watches.map(w => `
    <div class="watch-row">
      <div class="watch-name">
        <strong>${escapeHTML(w.name)}</strong>
        <small>${escapeHTML(w.kind === 'service' ? w.scope + ' service' : w.kind)} · ${escapeHTML(w.value)}</small>
        ${w.note ? `<p class="watch-note">${escapeHTML(w.note)}</p>` : ''}
      </div>
      ${statusTag(w.status)}
      <div class="button-row">
        <button data-watch-note="${w.id}" class="secondary">${w.note ? 'Edit note' : 'Add note'}</button>
        <button data-watch-op="${w.muted_until > Date.now() / 1000 ? 'unmute' : 'mute'}" data-id="${w.id}" class="secondary">${w.muted_until > Date.now() / 1000 ? 'Unmute' : 'Mute 1h'}</button>
        <button data-watch-op="remove" data-id="${w.id}" class="text-button">Remove</button>
      </div>
    </div>`).join('')}</div>` : '<div class="empty"><h3>Choose your watch list.</h3><p>Add any systemd service or a process command fragment to get started.</p></div>';
}
function editWatchNote(id) {
  const watch = state.watches.find(w => w.id === id);
  if (!watch) throw new Error('This process watch is no longer available.');
  modal('Note for ' + watch.name, `<label>Process note<textarea name="note" rows="4" maxlength="1000" placeholder="Add a status update or maintenance note">${escapeHTML(watch.note || '')}</textarea></label><p class="fine">Clear the text to remove the note.</p>`, 'Save note', async data => {
    await api('/watches', {operation: 'note', id, note: data.get('note')});
    toast('Process note saved.');
  });
}
async function refresh() {
  if(!csrf||polling) return; polling=true;
  try { state=await api('/state'); debugMode=!!state.debug_mode; render(); $('#connection-error').hidden=true; $('#connection-label').textContent='Server connected'; $('#last-sync').textContent='Updated '+new Date().toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}); if(view==='console') await loadConsole(); if(!subscriptionSynced) syncSubscription(); }
  catch(error) { ++metricsRequest; renderMetrics(); $('#connection-error').textContent=error.message; $('#connection-error').hidden=false; $('#connection-label').textContent='Connection lost'; }
  finally { polling=false; }
}
async function loadConsole() {
  if(debugMode) { $('#console-output').textContent = ''; return; }
  if(!state) return; const id=$('#console-server').value; if(!id) return;
  const response=await api('/servers/'+id+'/logs'); const output=$('#console-output'); const bottom=output.scrollHeight-output.scrollTop-output.clientHeight<80;
  output.textContent=response.output||'No recent output.'; if(bottom) output.scrollTop=output.scrollHeight;
}
function actionDialog(id, action) {
  const server=serverById(id), descriptions={start:'Start the server and wait for Minecraft to report that it is ready.',stop:'Save the world and stop the server gracefully. Connected players will be disconnected.',restart:'Save the world, disconnect players, and restart the server.',backup:'The server will stop while a complete snapshot is copied and verified. If it was running, it will start again afterward.','mod-backup':'Ask the installed SimpleBackups mod to create a world backup. Check the console for completion.'};
  modal(`${action.charAt(0).toUpperCase()+action.slice(1)} ${server.name}?`,`<p>${escapeHTML(descriptions[action])}</p>`,action==='backup'?'Create snapshot':'Confirm '+action,async()=>{ await api('/servers/'+id+'/action',{action,confirm:true}); toast('Operation started.'); });
}
function review(id) {
  const server=serverById(id), release=state.release; if(!release) {switchView('updates');return;}
  const installed=server.installed;
  modal(installed?'Approve this update?':'Set up All the Mods 10?',`<p><strong>${escapeHTML(server.name)}</strong><br>${escapeHTML(server.version)} → <strong>${escapeHTML(release.version)}</strong></p><p>${installed?'The server will be saved and stopped. A full snapshot of the previous version will be kept, then a separate copy of your world and settings will be placed in the new installation.':'The official server pack will be downloaded and prepared in its own directory, then started on port '+escapeHTML(server.port)+'.'}</p><p>Download: ${bytes(release.size)}. New pack configurations stay in place except for the custom paths you selected.</p>${installed?`<details class="detail-list"><summary>Additional files you chose to preserve</summary>${server.preserve.length?server.preserve.map(escapeHTML).join('<br>'):'None. World, player lists, server properties, local data, JVM settings, and icon are preserved automatically.'}</details>`:`<label class="check-label"><input type="checkbox" name="eula" required><span>I have read and accept the <a href="https://www.minecraft.net/eula" target="_blank" rel="noopener noreferrer">Minecraft EULA</a>.</span></label>`}<label class="check-label"><input type="checkbox" required><span>I reviewed the release notes and want to install this specific release.</span></label>`,installed?'Back up and update':'Install and start',async data=>{await api('/servers/'+id+'/action',{action:installed?'update':'install',confirm:true,file_id:release.file_id,accept_eula:data.has('eula')});toast('Server preparation started. You can follow its progress here.');});
}
function serverSettings(id) {
  const s=serverById(id);
  modal('Server settings',`<label>Server name<input name="name" value="${escapeHTML(s.name)}" maxlength="100" required></label><label>Server icon<input name="icon" type="file" accept="image/png"></label><p class="fine">${s.has_icon?'Upload a 64 × 64 PNG to replace the current icon.':'Upload a 64 × 64 PNG.'} The name appears as the multiplayer description. Changes appear after Minecraft restarts.</p>${s.managed?`<label>Java home directory<input name="java_home" value="${escapeHTML(s.java_home)}" required></label><div class="button-row"><label>Minimum memory (GiB)<input name="min_memory" type="number" min="1" max="256" value="${s.min_memory}" required></label><label>Maximum memory (GiB)<input name="max_memory" type="number" min="1" max="256" value="${s.max_memory}" required></label></div><p class="fine">Memory values apply to the first installation. Existing JVM arguments are preserved during updates.</p>`:''}<label>Custom paths to carry into pack updates<textarea name="preserve" placeholder="config/my-custom-settings.toml">${escapeHTML(s.preserve.join('\n'))}</textarea></label><p class="fine">One relative file or subdirectory per line. Avoid replacing entire config, mods, or KubeJS directories; new releases need their own defaults.</p>`,'Save settings',async data=>{ const body=Object.fromEntries(data);
    const icon=body.icon;
    delete body.icon;
    if(icon.size) {
      if(icon.size>32768) throw new Error('Choose a PNG under 32 KiB.');
      body.icon=btoa(String.fromCharCode(...new Uint8Array(await icon.arrayBuffer())));
    }
    body.preserve=body.preserve.split('\n').map(p=>p.trim()).filter(Boolean); if(s.managed){body.min_memory=Number(body.min_memory);body.max_memory=Number(body.max_memory);}await api('/servers/'+id+'/settings',body);toast('Settings saved.'); });
}
async function addWatch() {
  const {services}=await api('/discover');
  modal('Add a process watch',`<label>Choose a running or known service<select name="service"><option value="">Choose a service, or use a process fragment below</option>${services.sort((a,b)=>(a.status==='active'?-1:1)-(b.status==='active'?-1:1)||a.name.localeCompare(b.name)).map(s=>`<option value="${escapeHTML(s.scope+'|'+s.name)}">${escapeHTML(s.name)} · ${s.scope} · ${escapeHTML(s.status)}</option>`).join('')}</select></label><label>Or match a process command<input name="fragment" placeholder="/path/to/program.py"></label><label>Display name (optional)<input name="name" placeholder="My service"></label><label>Process note (optional)<textarea name="note" rows="3" maxlength="1000"></textarea></label><p class="fine">A process fragment should uniquely identify your program and still match after it restarts. Only processes owned by this server account are searched.</p>`,'Add watch',async data=>{let body={name:data.get('name'),note:data.get('note')};if(data.get('fragment').trim()){Object.assign(body,{kind:'process',scope:'user',value:data.get('fragment')});}else{const [scope,value]=data.get('service').split('|');if(!value)throw new Error('Choose a service or enter a process fragment.');Object.assign(body,{kind:'service',scope,value});}await api('/watches',body);toast('Watch added.');});
}
function registerServer() {
  modal('Add an existing Minecraft server',`<p>Connect a Minecraft server already managed by systemd. Its service must have a graceful stop command for backups and restarts.</p><label>Display name<input name="name" required></label><label>Service name<input name="unit" placeholder="my-minecraft.service" required></label><label>Service scope<select name="scope"><option value="user">User service</option><option value="system">System service (requires OS permission)</option></select></label><label>Server directory<input name="directory" placeholder="/home/aidensmith/my-server" required></label><label>Version label<input name="version" placeholder="Minecraft 1.21.1" required></label><label>tmux socket name (optional console access)<input name="tmux_socket" placeholder="minecraft-home"></label><label>tmux target (optional console access)<input name="tmux_target" placeholder="server"></label>`,'Add server',async data=>{await api('/servers/register',Object.fromEntries(data));toast('Server added.');});
}
async function syncSubscription() {
  subscriptionSynced=true;
  if(!('serviceWorker' in navigator)||!('PushManager' in window)) return;
  try { const registration=await navigator.serviceWorker.ready, sub=await registration.pushManager.getSubscription(); if(sub) await api('/push/subscribe',sub.toJSON()); } catch(_){}
}
async function enablePush() {
  if(!window.isSecureContext||!('serviceWorker' in navigator)||!('PushManager' in window)) throw new Error('Open the HTTPS dashboard from your home screen to enable push notifications.');
  const permission=await Notification.requestPermission();
  if(permission!=='granted') throw new Error('Notifications were not allowed. Enable them in your browser or phone settings.');
  const registration=await navigator.serviceWorker.ready;
  let sub=await registration.pushManager.getSubscription();
  if(!sub) {const raw=state.notifications.public_key.replace(/-/g,'+').replace(/_/g,'/');const key=Uint8Array.from(atob(raw+'='.repeat((4-raw.length%4)%4)),c=>c.charCodeAt(0));sub=await registration.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key});}
  await api('/push/subscribe',sub.toJSON());toast('Notifications enabled on this device.');await refresh();
}
document.addEventListener('click',async event=>{
  const button=event.target.closest('button');if(!button||button.disabled)return;
  try {
    if(button.dataset.view) switchView(button.dataset.view);
    if(button.dataset.selectServer){selectedServerId=button.dataset.selectServer;render();}
    if(button.hasAttribute('data-start-preload')) preloadDialog();
    if(button.hasAttribute('data-pause-preload')) {
      button.disabled = true;
      try {
        const result = await api('/servers/atm10/preload/pause', {});
        toast(result.message);
        await refresh();
      } finally {
        button.disabled = false;
      }
    }
    if(button.dataset.serverAction) actionDialog(button.dataset.id,button.dataset.serverAction);
    if(button.dataset.review) review(button.dataset.review);
    if(button.dataset.resetInstall) {
      const server=serverById(button.dataset.resetInstall);
      modal('Reset ATM10 setup?', '<p>Clear the saved version so you can install a fresh copy. Existing release directories and snapshots are kept.</p>', 'Reset to install state', async()=>{
        await api('/servers/'+server.id+'/reset-install',{confirm:true});
        toast('ATM10 is ready to set up.');
      });
    }
    if(button.dataset.serverSettings) serverSettings(button.dataset.serverSettings);
    if(button.dataset.openConsole){$('#console-server').value=button.dataset.openConsole;switchView('console');}
    if(button.dataset.watchNote) editWatchNote(button.dataset.watchNote);
    if(button.dataset.watchOp){await api('/watches',{operation:button.dataset.watchOp,id:button.dataset.id});await refresh();}
    if(button.dataset.restore){const backup=state.backups.find(b=>b.id===button.dataset.restore&&b.server===button.dataset.id);modal('Restore this snapshot?',`<p>Restore <strong>${escapeHTML(serverById(backup.server).name)}</strong> to ${escapeHTML(backup.version)}, saved ${date(backup.created)}?</p><p>The current server will be stopped and backed up first. The selected snapshot stays intact while a separate copy becomes the live server.</p>`,'Back up current state and restore',async()=>{await api('/servers/'+backup.server+'/action',{action:'restore',backup_id:backup.id,confirm:true});toast('Restore started.');});}
  }catch(error){toast(error.message);}
});
$('#server-search').addEventListener('input',()=>{if(state) render();});
$('#login-form').onsubmit=async event=>{event.preventDefault();const button=event.currentTarget.querySelector('button');button.disabled=true;try{const result=await api('/login',{password:$('#password').value});csrf=result.csrf;debugMode=!!result.debug_mode;$('#password').value='';$('#login-error').textContent='';showShell();await refresh();}catch(error){$('#login-error').textContent=error.message;}finally{button.disabled=false;}};
$('#logout').onclick=async()=>{await api('/logout',{});showLogin();};
$('#logout-settings').onclick=$('#logout').onclick;
$('#refresh').onclick=refresh;
$('#console-refresh').onclick=()=>loadConsole().catch(error=>toast(error.message));
$('#console-server').onchange=()=>loadConsole().catch(error=>toast(error.message));
$('#command-form').onsubmit=async event=>{event.preventDefault();try{const result=await api('/servers/'+$('#console-server').value+'/command',{command:$('#command').value});$('#command').value='';toast(result.message);setTimeout(()=>loadConsole().catch(()=>{}),1000);}catch(error){toast(error.message);}};
$('#check-updates').onclick=async()=>{try{const result=await api('/updates/check',{});toast(result.message);setTimeout(refresh,4000);}catch(error){toast(error.message);}};
$('#add-watch').onclick=()=>addWatch().catch(error=>toast(error.message));
$('#register-server').onclick=registerServer;
$('#new-backup').onclick=()=>{const servers=state.servers.filter(s=>s.installed);if(!servers.length){toast('Install or register a server first.');return;}modal('Create a full snapshot',`<p>The selected server will stop while its files are copied. It will start again if it was running.</p><label>Server<select name="server">${servers.map(s=>`<option value="${s.id}">${escapeHTML(s.name)}</option>`).join('')}</select></label>`,'Save and back up',async data=>{await api('/servers/'+data.get('server')+'/action',{action:'backup',confirm:true});toast('Backup started.');});};
$('#enable-push').onclick=()=>enablePush().catch(error=>toast(error.message));
$('#disable-push').onclick=async()=>{try{if(!('serviceWorker' in navigator))return;const registration=await navigator.serviceWorker.ready;const sub=await registration.pushManager.getSubscription();if(sub){await api('/push/unsubscribe',{endpoint:sub.endpoint});await sub.unsubscribe();}toast('Notifications disabled on this device.');await refresh();}catch(error){toast(error.message);}};
$('#test-push').onclick=async()=>{try{const result=await api('/notifications/test',{});toast(result.message);}catch(error){toast(error.message);}};
$('#copy-ntfy-topic').onclick=async()=>{try{if(!$('#ntfy-topic').value)throw new Error('Save a topic URL first.');await navigator.clipboard.writeText($('#ntfy-topic').value);toast('Topic name copied. Paste it into the ntfy app.');}catch(error){toast(error.message);}};
$('#test-ntfy').onclick=async()=>{try{await api('/notifications/test',{channel:'ntfy'});toast('Jedediah’s test is queued for ntfy. Check your phone.');}catch(error){toast(error.message);}};
$('#ntfy-form').onsubmit=async event=>{event.preventDefault();try{await api('/settings',{ntfy_url:$('#ntfy-url').value});toast('Notification settings saved.');await refresh();}catch(error){toast(error.message);}};
$('#cf-form').onsubmit=async event=>{event.preventDefault();try{await api('/settings',{curseforge_key:$('#cf-key').value});$('#cf-key').value='';toast('Release settings saved.');await refresh();}catch(error){toast(error.message);}};
$('#password-form').onsubmit=async event=>{event.preventDefault();try{await api('/settings',{current_password:$('#old-password').value,new_password:$('#new-password').value});event.target.reset();showLogin();toast('Password changed. Sign in again.');}catch(error){toast(error.message);}};
window.addEventListener('hashchange',()=>switchView(location.hash.slice(1)));
async function boot(){if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js').catch(()=>{});}switchView(location.hash.slice(1)||'servers');try{const result=await api('/session');if(result.authenticated){csrf=result.csrf;debugMode=!!result.debug_mode;showShell();await refresh();}else showLogin();}catch(error){showLogin();$('#login-error').textContent=error.message;}setInterval(()=>{if(!document.hidden)refresh();},5000);}
boot();
