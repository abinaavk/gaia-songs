export const SHORTCUTS = [
  ['Space', 'Play / pause'],
  ['N / P', 'Next / previous track'],
  ['← / →', 'Seek back / forward 5 seconds'],
  ['↑ / ↓', 'Volume up / down'],
  ['M', 'Mute'],
  ['S', 'Toggle shuffle'],
  ['R', 'Cycle repeat'],
  ['L', 'Like the current track'],
  ['Q', 'Open or close the queue'],
  ['F', 'Open or close now playing'],
  ['0 – 9', 'Jump to 0% – 90% of the track'],
  ['[', 'Collapse or expand the sidebar'],
  ['/ or Ctrl+K', 'Focus search'],
  ['G then H', 'Go to Home'],
  ['G then L', 'Go to Library'],
  ['G then S', 'Go to Search'],
  ['?', 'Show this dialog'],
  ['Esc', 'Close menus, dialogs and panels'],
];

export const isTyping = (el) => {
  if (!el) return false;
  const t = el.tagName;
  return t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT' || !!el.isContentEditable;
};
