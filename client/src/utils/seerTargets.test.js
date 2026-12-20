import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  configuredSeerTargets,
  hasSecondaryTarget,
  loadSeerTargets,
  resetSeerTargetsCache,
  seerTargetLabel,
} from './seerTargets.js';

const BOTH = [
  { id: 'primary', label: 'Home', configured: true, web_url: 'https://seer.example.com' },
  { id: 'secondary', label: 'Remote', configured: true, web_url: 'http://secondary:5055' },
];
const PRIMARY_ONLY = [
  { id: 'primary', label: 'Primary', configured: true, web_url: 'https://seer.example.com' },
  { id: 'secondary', label: 'Secondary', configured: false, web_url: null },
];

test('the targets are asked once, and asked again after a failure', async () => {
  resetSeerTargetsCache();
  let calls = 0;
  const failing = async () => { calls += 1; throw new Error('offline'); };
  assert.deepEqual(await loadSeerTargets(failing), []);
  const working = async () => { calls += 1; return { data: { targets: BOTH } }; };
  assert.deepEqual(await loadSeerTargets(working), BOTH);
  assert.deepEqual(await loadSeerTargets(working), BOTH);
  assert.equal(calls, 2);
  resetSeerTargetsCache();
});

test('a malformed answer is treated as no targets', async () => {
  resetSeerTargetsCache();
  assert.deepEqual(await loadSeerTargets(async () => ({ data: {} })), []);
  resetSeerTargetsCache();
});

test('the secondary choice exists only when the secondary is configured', () => {
  assert.equal(hasSecondaryTarget(BOTH), true);
  assert.equal(hasSecondaryTarget(PRIMARY_ONLY), false);
  assert.equal(hasSecondaryTarget([]), false);
  assert.equal(hasSecondaryTarget(null), false);
});

test('only configured targets are offered, primary first', () => {
  assert.deepEqual(configuredSeerTargets(BOTH).map(target => target.id), ['primary', 'secondary']);
  assert.deepEqual(configuredSeerTargets(PRIMARY_ONLY).map(target => target.id), ['primary']);
});

test('labels come from the targets, with the defaults as fallback', () => {
  assert.equal(seerTargetLabel(BOTH, 'secondary'), 'Remote');
  assert.equal(seerTargetLabel(BOTH, 'primary'), 'Home');
  assert.equal(seerTargetLabel(PRIMARY_ONLY, 'secondary'), 'Secondary');
  assert.equal(seerTargetLabel([], 'primary'), 'Primary');
  assert.equal(seerTargetLabel(null, 'secondary'), 'Secondary');
});
