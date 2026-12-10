import React from 'react';
import Modal from '../components/Modal';
import { SHORTCUTS } from '../lib/shortcuts';
import { setUi } from '../lib/stores';

export default function ShortcutsDialog() {
  return (
    <Modal title="Keyboard shortcuts" onClose={() => setUi({ shortcutsOpen: false })}>
      <dl style={{ margin: 0, display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '8px 20px' }} data-testid="shortcuts-list">
        {SHORTCUTS.map(([k, d]) => (<React.Fragment key={k}><dt><kbd>{k}</kbd></dt><dd style={{ margin: 0 }}>{d}</dd></React.Fragment>))}
      </dl>
    </Modal>
  );
}
