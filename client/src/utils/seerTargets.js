import { getSeerTargets } from '../api/api.js';

// The Seer instances manual requests can be routed to, asked once per page load
// (the same caching rule as seerLink.js: a failure is retried on the next view).
let targetsPromise = null;

/**
 * The Seer targets, primary first: [{id, label, configured, web_url}, ...].
 *
 * @param {Function} fetchTargets - GET /api/seer/targets, injectable for tests.
 * @returns {Promise<Array>} The targets, or [] when they cannot be asked.
 */
export function loadSeerTargets(fetchTargets = getSeerTargets) {
  targetsPromise ??= fetchTargets()
    .then(({ data }) => (Array.isArray(data?.targets) ? data.targets : []))
    .catch(() => {
      targetsPromise = null; // try again on the next view
      return [];
    });
  return targetsPromise;
}

/** Drop the cached answer (tests, or after the configuration changed). */
export function resetSeerTargetsCache() {
  targetsPromise = null;
}

/** Whether a second, configured Seer target exists — the choice is hidden without one. */
export function hasSecondaryTarget(targets) {
  return (targets || []).some(target => target?.id === 'secondary' && target?.configured === true);
}

/** The configured targets, primary first, for a selector. */
export function configuredSeerTargets(targets) {
  return (targets || []).filter(target => target?.configured === true);
}

/** The display label of a target id; unknown ids fall back to the default labels. */
export function seerTargetLabel(targets, id) {
  const target = (targets || []).find(item => item?.id === id);
  return target?.label || (id === 'secondary' ? 'Secondary' : 'Primary');
}
