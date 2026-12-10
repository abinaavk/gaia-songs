import { useEffect, useState, useCallback, useRef } from 'react';
import { get } from './api';

// const {data, error, loading, reload, setData} = useApi('/api/home')  (pass null path to skip)
export function useApi(path, deps = []) {
  const [st, setSt] = useState({ data: null, error: null, loading: !!path });
  const tick = useRef(0);
  const run = useCallback(() => {
    if (!path) { setSt({ data: null, error: null, loading: false }); return () => {}; }
    const ac = new AbortController();
    setSt((s) => ({ ...s, loading: true, error: null }));
    get(path, { signal: ac.signal })
      .then((data) => setSt({ data, error: null, loading: false }))
      .catch((error) => { if (error.name !== 'AbortError') setSt({ data: null, error, loading: false }); });
    return () => ac.abort();
  }, [path, ...deps]); // eslint-disable-line
  useEffect(() => run(), [run, tick.current]); // eslint-disable-line
  const reload = useCallback(() => run(), [run]);
  const setData = useCallback((fn) => setSt((s) => ({ ...s, data: typeof fn === 'function' ? fn(s.data) : fn })), []);
  return { ...st, reload, setData };
}

export function useDebounced(v, ms = 200) {
  const [x, setX] = useState(v);
  useEffect(() => { const t = setTimeout(() => setX(v), ms); return () => clearTimeout(t); }, [v, ms]);
  return x;
}

export function useMedia(q) {
  const [m, setM] = useState(() => window.matchMedia(q).matches);
  useEffect(() => {
    const mq = window.matchMedia(q);
    const f = () => setM(mq.matches);
    mq.addEventListener('change', f);
    f();
    return () => mq.removeEventListener('change', f);
  }, [q]);
  return m;
}

export function useDocTitle(t) {
  useEffect(() => { document.title = t ? `${t} · Gaia Songs` : 'Gaia Songs'; }, [t]);
}
