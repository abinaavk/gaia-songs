import { useSyncExternalStore, useRef, useCallback } from 'react';

// Tiny external store. const s = createStore({a:1}); s.set({a:2}) / s.set(fn); useStore(s, st => st.a)
export function createStore(initial) {
  let state = initial;
  const subs = new Set();
  return {
    get: () => state,
    set(patch) {
      const next = typeof patch === 'function' ? patch(state) : patch;
      if (!next || next === state) return;
      state = { ...state, ...next };
      subs.forEach((f) => f());
    },
    subscribe(f) {
      subs.add(f);
      return () => subs.delete(f);
    },
  };
}

export function useStore(store, selector = (s) => s) {
  const sel = useRef(selector);
  sel.current = selector;
  const last = useRef({ state: undefined, value: undefined });
  const getSnap = useCallback(() => {
    const st = store.get();
    if (last.current.state !== st || last.current.value === undefined) {
      const v = sel.current(st);
      if (last.current.value === undefined || !shallowEq(last.current.value, v)) last.current.value = v;
      last.current.state = st;
    }
    return last.current.value;
  }, [store]);
  return useSyncExternalStore(store.subscribe, getSnap, getSnap);
}

function shallowEq(a, b) {
  if (Object.is(a, b)) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || !a || !b || Array.isArray(a) !== Array.isArray(b)) return false;
  const ka = Object.keys(a);
  if (ka.length !== Object.keys(b).length) return false;
  return ka.every((k) => Object.is(a[k], b[k]));
}
