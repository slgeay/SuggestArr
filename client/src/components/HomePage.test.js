import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const source = readFileSync(new URL('./HomePage.vue', import.meta.url), 'utf8');

test('pending cards offer an already-seen action beside approve and reject', () => {
  assert.match(source, /aria-label="Already seen it"/);
  assert.match(source, /@click="openSeen\(request\)"/);
});

test('already-seen opens the star picker only when the rating reaches Trakt', () => {
  const method = source.slice(source.indexOf('openSeen(request) {'), source.indexOf('async saveSeenRating('));
  assert.match(method, /if \(this\.seenRatingMode\) this\.seenRatingItem = request;/);
  assert.match(method, /else this\.seenMenuId = request\.id;/);
  assert.match(source, /loadSeenRatingMode\(axios\)/);
  assert.match(source, /<SeenRatingDialog v-if="seenRatingItem"/);
});

test('a star rating is saved through the same markSeen path as the icons', () => {
  const method = source.slice(source.indexOf('async saveSeenRating('), source.indexOf('async decidePending('));
  assert.match(method, /this\.markSeen\(request, ratedSeenOption\(rating\), \{ rating, markWatched \}\)/);
});

test('a failed save keeps the star picker open with its choices', () => {
  const method = source.slice(source.indexOf('async saveSeenRating('), source.indexOf('async decidePending('));
  assert.match(method, /if \(await this\.markSeen\([^)]*\)[^)]*\)\) \{\s*this\.seenRatingItem = null;\s*\}/);
  assert.doesNotMatch(method.replace(/if \(await[\s\S]*?\}\s*\}/, ''), /seenRatingItem = null/);
});

test('the rating options come from the shared module, not a local copy', () => {
  // Both pending UIs must offer the same actions; duplicating the list is how they drift.
  assert.match(source, /import \{ SEEN_OPTIONS, loadSeenRatingMode, ratedSeenOption, saveSeenFeedback \} from '@\/utils\/suggestionFeedback\.js'/);
  assert.match(source, /seenOptions: SEEN_OPTIONS/);
});

test('marking a suggestion seen saves feedback before clearing the card', () => {
  const method = source.slice(source.indexOf('async markSeen('), source.indexOf('async decidePending('));
  const feedbackCall = method.indexOf('saveSeenFeedback(');
  const rejectCall = method.indexOf("this.decidePending('reject'");
  assert.ok(feedbackCall > -1, 'markSeen should save feedback');
  assert.ok(rejectCall > -1, 'markSeen should clear the pending card');
  assert.ok(feedbackCall < rejectCall, 'feedback must be saved before the request is rejected');
});

test('a failed feedback save leaves the suggestion in the queue', () => {
  const method = source.slice(source.indexOf('async markSeen('), source.indexOf('async decidePending('));
  assert.match(method, /catch \(error\)[\s\S]*?return false;/);
  assert.match(method, /return true;/);
});

test('a failed load of recent requests says so instead of showing the empty state', () => {
  assert.match(source, /<p v-else-if="recentError" role="alert"/);
  assert.match(source, /recentError" role="alert"[\s\S]*?Try again[\s\S]*?v-else-if="!recentShown\.length"/);
  const method = source.slice(source.indexOf('async loadRecentRequests('), source.indexOf('async loadReadyToWatch('));
  assert.match(method, /this\.recentError = false;/);
  assert.match(method, /catch \(error\) \{[\s\S]*this\.recentError = true;/);
});

test('the approve dialog offers the Seer target only when a secondary is configured', () => {
  assert.match(source, /<SeerTargetChoice v-if="hasSecondaryTarget" v-model="seerTarget" :targets="seerTargets" \/>/);
  assert.match(source, /hasSecondaryTarget\(\) \{\s*return hasSecondaryTarget\(this\.seerTargets\);\s*\}/);
});

test('approving asks for a target when a second Seer exists', () => {
  const method = source.slice(source.indexOf('requestApprove(request)'), source.indexOf('async confirmApprove('));
  assert.match(method, /\|\| this\.hasSecondaryTarget\) \{ this\.seerTarget = 'primary'; this\.approveItem = request; return; \}/);
});

test('the chosen target travels with the approval', () => {
  const confirm = source.slice(source.indexOf('async confirmApprove('), source.indexOf('async markSeen('));
  assert.match(confirm, /this\.decidePending\('approve', this\.approveItem\.id, profile, this\.hasSecondaryTarget \? this\.seerTarget : null\)/);
  const decide = source.slice(source.indexOf('async decidePending('), source.indexOf('openDetails(request) {'));
  assert.ok(decide.includes('await workflowRequestAction(action, { ids: [id], ...(profile ? { profile } : {}) }, target)'));
});

test('only the actions that deliver to Seer send a target, never reject', () => {
  const decide = source.slice(source.indexOf('async decidePending('), source.indexOf('openDetails(request) {'));
  assert.match(decide, /const target = \['approve', 'retry', 'request-again'\]\.includes\(action\) \? seerTarget : null;/);
  // The inline two-click reject and the seen flow call decidePending without a target.
  assert.match(source, /@click="decidePending\('reject', request\.id\)"/);
  assert.match(source, /await this\.decidePending\('reject', request\.id\);/);
});

test('rows routed to the secondary Seer carry a badge with its label', () => {
  assert.match(source, /v-if="request\.seer_target === 'secondary'"[\s\S]*?\{\{ secondaryTargetLabel \}\}/);
});

test('pending cards prefer the recorded source title over the job name', () => {
  const method = source.slice(source.indexOf('async loadPendingRequests('), source.indexOf('async loadApprovalState('));
  assert.match(method, /source_title: item\.source_title \|\| item\.name/);
});
