let nav = (p) => { window.location.assign(p); };
export const setNavigate = (f) => { nav = f; };
export const go = (p) => nav(p);
