const PATHS = {
  overview: '<rect x="3" y="3" width="7" height="7" rx="1.6"/><rect x="14" y="3" width="7" height="7" rx="1.6"/><rect x="3" y="14" width="7" height="7" rx="1.6"/><rect x="14" y="14" width="7" height="7" rx="1.6"/>',
  stock: '<path d="M7 4v3.5M7 16.5V20M4.6 7.5h4.8v9H4.6zM17 2.5V5M17 15.5V18M14.6 5h4.8v10.5h-4.8z"/>',
  ledger: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r=".8" fill="currentColor" stroke="none"/><circle cx="4" cy="12" r=".8" fill="currentColor" stroke="none"/><circle cx="4" cy="18" r=".8" fill="currentColor" stroke="none"/>',
  dimensions: '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5M3 16l9 5 9-5"/>',
  backtest: '<path d="M3 17.5 9 11l4 4 8-8"/><path d="M15 7h6v6"/>',
  weights: '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2" fill="var(--bg-2)"/><circle cx="15" cy="12" r="2" fill="var(--bg-2)"/><circle cx="8" cy="18" r="2" fill="var(--bg-2)"/>',
  feedback: '<path d="M21 11.5a8 8 0 0 1-8 8H5l-2.5 2.5V11.5a8 8 0 0 1 8-8h2.5a8 8 0 0 1 8 8Z"/><path d="M8 10h8M8 13.5h5"/>',
  arrowLeft: '<path d="M19 12H5M11 6l-6 6 6 6"/>',
  arrowRight: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  chevron: '<path d="m9 5 7 7-7 7"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.2"/>',
  warn: '<path d="M12 3 2.5 20h19L12 3Z"/><path d="M12 9v5M12 17v.2"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 2.7 2.8L16.2 9"/>',
  dot: '<circle cx="12" cy="12" r="4" fill="currentColor" stroke="none"/>',
};

export function icon(name, size = 18) {
  const inner = PATHS[name] || PATHS.info;
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;
}
