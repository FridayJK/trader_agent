export const state = {
  meta: null,
  horizon: localStorage.getItem('mdw-horizon') || '20D',
};

export function setHorizon(h) {
  state.horizon = h;
  try { localStorage.setItem('mdw-horizon', h); } catch (e) {}
}

export function horizonInfo(h = state.horizon) {
  const list = state.meta?.horizons || [];
  return list.find((x) => x.id === h) || list[0] || { id: h, label: h, name: '', hint: '' };
}

export function dimInfo(id) {
  return state.meta?.dimensions?.find((d) => d.id === id) || null;
}
