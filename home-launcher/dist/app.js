if (matchMedia('(pointer: fine) and (prefers-reduced-motion: no-preference)').matches) {
  for (const card of document.querySelectorAll('.card')) {
    card.addEventListener('pointermove', (event) => {
      const bounds = card.getBoundingClientRect();
      card.style.setProperty('--pointer-x', (event.clientX - bounds.left) + 'px');
      card.style.setProperty('--pointer-y', (event.clientY - bounds.top) + 'px');
    });
  }
}

const launcher = document.querySelector('main');
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
let leaving = false;

document.addEventListener('click', (event) => {
  const link = event.target.closest('a.card');
  if (!link || event.defaultPrevented || event.button !== 0 ||
      event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
      reducedMotion.matches) return;

  event.preventDefault();
  if (leaving) return;
  leaving = true;

  const tile = link;

  const bounds = launcher.getBoundingClientRect();
  const tileBounds = tile.getBoundingClientRect();
  const x = tileBounds.left - bounds.left + tileBounds.width / 2;
  const y = tileBounds.top - bounds.top + tileBounds.height / 2;
  launcher.style.setProperty('--zoom-x', x + 'px');
  launcher.style.setProperty('--zoom-y', y + 'px');
  launcher.style.setProperty('--zoom-dx', (bounds.width / 2 - x) + 'px');
  launcher.style.setProperty('--zoom-dy', (bounds.height / 2 - y) + 'px');
  launcher.classList.add('departing');
  setTimeout(() => location.assign(link.href), 480);
});

window.addEventListener('pageshow', () => {
  leaving = false;
  launcher.classList.remove('departing');
});

const mediaMenu = document.querySelector('#media-menu');
const dashboards = [
  ['Prowlarr', 'Indexers', 9696],
  ['Jackett', 'Tracker feeds', 9117],
  ['Radarr', 'Movies', 7878],
  ['Sonarr', 'TV shows', 8989],
  ['Lidarr', 'Music', 8686],
  ['Portainer', 'Containers', 9443],
  ['qBittorrent', 'Torrents', 8080],
  ['SABnzbd', 'Usenet', 8081],
];
for (const [name, role, port] of dashboards) {
  const link = document.createElement('a');
  link.href = 'https://192.168.1.222:' + port;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  const caption = document.createElement('small');
  caption.textContent = role;
  link.append(name, caption);
  document.querySelector('#dashboards').append(link);
}
document.querySelector('#media').addEventListener('click', () => {
  mediaMenu.showModal();
});
