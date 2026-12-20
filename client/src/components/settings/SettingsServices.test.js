import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const source = readFileSync(new URL('./SettingsServices.vue', import.meta.url), 'utf8');

test('saving the services section drops the cached Seer target list', () => {
  // The save always carries the SEER_* and SECONDARY_SEER_* keys, so the cache
  // is reset on every successful save: a newly configured secondary is offered
  // on the next request view without a page reload.
  assert.match(source, /import \{ resetSeerTargetsCache \} from '@\/utils\/seerTargets\.js';/);
  const save = source.slice(source.indexOf('async saveSettings('), source.indexOf('async resetToDefaults('));
  const emit = save.indexOf("await this.$emit('save-section'");
  const reset = save.indexOf('resetSeerTargetsCache();');
  assert.ok(emit > -1, 'saveSettings emits save-section');
  assert.ok(reset > emit, 'the cache is reset after the save is handed off');
});
