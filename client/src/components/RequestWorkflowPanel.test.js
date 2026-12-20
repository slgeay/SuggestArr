import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const source = readFileSync(new URL('./RequestWorkflowPanel.vue', import.meta.url), 'utf8');
const settings = readFileSync(
  new URL('./HomePage.vue', import.meta.url), 'utf8');

// `confirmAction(` also appears in the template, so anchor on the script-block form.
const markSeen = source.slice(source.indexOf('async markSeen('), source.indexOf('async decideOne('));

test('pending cards here offer the same already-seen action as the other UI', () => {
  assert.match(source, /aria-label="Already seen it"/);
  assert.match(source, /@click\.stop="openSeen\(item\)"/);
});

test('already-seen opens the star picker only when the rating reaches Trakt', () => {
  const method = source.slice(source.indexOf('openSeen(item) {'), source.indexOf('async saveSeenRating('));
  assert.match(method, /if \(this\.seenRatingMode\) this\.seenRatingItem = item;/);
  assert.match(method, /else this\.seenMenuId = item\.id;/);
  assert.match(source, /<SeenRatingDialog v-if="seenRatingItem"/);
});

test('both pending UIs read their options from the shared module', () => {
  for (const file of [source, settings]) {
    assert.match(file, /from '@\/utils\/suggestionFeedback\.js'/);
    assert.match(file, /seenOptions: SEEN_OPTIONS/);
  }
});

test('rating a card does not also open the detail view', () => {
  // The <article> carries @click="openItem(item)", so every action must stop propagation.
  const actions = source.slice(source.indexOf('seenMenuId === item.id'), source.indexOf('media-card-body'));
  for (const handler of actions.match(/@click[.\w]*="(markSeen|seenMenuId)[^"]*"/g) || []) {
    assert.match(handler, /@click\.stop=/);
  }
});

test('marking a suggestion seen saves feedback before clearing the card', () => {
  const feedbackCall = markSeen.indexOf('saveSeenFeedback(');
  const rejectCall = markSeen.indexOf("this.decideOne('reject'");
  assert.ok(feedbackCall > -1, 'markSeen should save feedback');
  assert.ok(rejectCall > -1, 'markSeen should clear the pending card');
  assert.ok(feedbackCall < rejectCall, 'feedback must be saved before the request is rejected');
});

test('a failed feedback save leaves the suggestion in the queue', () => {
  assert.match(markSeen, /catch \(error\)[\s\S]*?return false;/);
  assert.match(markSeen, /return true;/);
});

test('a failed save keeps the star picker open with its choices', () => {
  const method = source.slice(source.indexOf('async saveSeenRating('), source.indexOf('async decideOne('));
  assert.match(method, /if \(await this\.markSeen\([^)]*\)[^)]*\)\) \{\s*this\.seenRatingItem = null;\s*\}/);
});

test('switching to bulk mode closes an open rating row', () => {
  assert.match(source, /bulkMode\(value\) \{[^}]*this\.seenMenuId = null;[^}]*\}/);
  assert.match(source, /bulkMode\(value\) \{[^}]*this\.seenRatingItem = null;[^}]*\}/);
});


test('approve all and reject all appear only on the approval queue outside bulk mode', () => {
  assert.match(source, /<div v-if="!bulkMode && status === 'awaiting_approval' && total > 0"/);
  assert.match(source, /@click="confirmAll\('approve'\)"[^>]*>.*Approve all \(\{\{ total \}\}\)/);
  assert.match(source, /@click="confirmAll\('reject'\)"[^>]*>.*Reject all \(\{\{ total \}\}\)/);
});

test('acting on all uses one server snapshot and drops it when the filters changed', () => {
  const method = source.slice(source.indexOf('async confirmAll('), source.indexOf('observeLoadMore() {'));
  assert.match(method, /\/api\/automation\/requests\/workflow\/pending/);
  assert.match(method, /!== filters \|\| this\.bulkMode \|\| this\.confirmation \|\| this\.seenRatingItem\) return;/);
  assert.match(method, /this\.confirmAction\(action, items,/);
  assert.match(source, /confirmAction\(action, items = this\.selectedItems, note = ''\) \{/);
});

test('a page-one reload is never skipped and superseded list responses are dropped', () => {
  const method = source.slice(source.indexOf('async load('), source.indexOf('observeLoadMore() {'));
  assert.match(method, /if \(this\.loading && page !== 1\) return;/);
  assert.match(method, /if \(seq !== this\.loadSeq\) return;/);
});

test('decisions go out in chunks and the dialog cannot be dismissed meanwhile', () => {
  const method = source.slice(source.indexOf('async decide('), source.indexOf('async runJob('));
  assert.match(method, /for \(const chunk of chunkIds\(ids\)\)/);
  assert.ok(method.indexOf('this.confirmation.items') < method.indexOf('await'), 'confirmation is read before any await');
  assert.match(source, /<AppDialog v-if="confirmation"[^>]*:busy="actionLoading"/);
  assert.match(source, /:disabled="actionLoading" @click="confirmation = null">Cancel</);
  const dialog = readFileSync(new URL('./ui/AppDialog.vue', import.meta.url), 'utf8');
  assert.match(dialog, /@cancel="busy && \$event\.preventDefault\(\)"/);
  assert.match(dialog, /if \(!this\.busy\) this\.\$refs\.dialog\.close\(\);/);
});

test('the Seer target choice sits in the confirmation dialog and only with a secondary configured', () => {
  assert.match(source, /<SeerTargetChoice v-if="confirmationOffersTarget" v-model="confirmTarget" :targets="seerTargets" \/>/);
  const computed = source.slice(source.indexOf('confirmationOffersTarget()'), source.indexOf('confirmationOffersTarget()') + 300);
  assert.match(computed, /this\.hasSecondaryTarget && \['approve', 'retry', 'request-again'\]\.includes\(this\.confirmation\?\.action\)/);
  assert.match(source, /hasSecondaryTarget\(this\.seerTargets\)/);
});

test('both pending UIs read the targets from the shared cached module', () => {
  for (const file of [source, settings]) {
    assert.match(file, /import \{ hasSecondaryTarget, loadSeerTargets, seerTargetLabel \} from '@\/utils\/seerTargets\.js'/);
    assert.match(file, /loadSeerTargets\(\)/);
  }
});

test('deciding sends the chosen target only for the actions that deliver to Seer', () => {
  const method = source.slice(source.indexOf('async decide('), source.indexOf('async runJob('));
  assert.match(method, /const seerTarget = this\.hasSecondaryTarget && \['approve', 'retry', 'request-again'\]\.includes\(action\) \? this\.confirmTarget : null;/);
  assert.ok(method.includes('await workflowRequestAction(action, { ids: chunk, remove_blacklist: removeBlacklist, ...(profile ? { profile } : {}) }, seerTarget)'));
});

test('approving and retrying ask for a target when a second Seer exists', () => {
  const method = source.slice(source.indexOf('async decideOne('), source.indexOf('refreshAfterLostResponse()'));
  assert.match(method, /const needsTarget = this\.hasSecondaryTarget && \(action === 'approve' \|\| action === 'retry'\);/);
  assert.match(method, /\|\| needsTarget\) \{ this\.confirmSingle\(action, id\); return; \}/);
});

test('every dialog resets the target choice to primary', () => {
  for (const opener of ['confirmAction(action, items = this.selectedItems', 'confirmSingle(action, id) {', 'confirmRequestAgain(item) {']) {
    const start = source.indexOf(opener);
    assert.ok(start > -1, `${opener} exists`);
    const body = source.slice(start, start + 1200);
    assert.match(body, /this\.confirmTarget = 'primary';/);
  }
});

test('rows routed to the secondary Seer carry a badge with its label', () => {
  assert.match(source, /v-if="item\.seer_target === 'secondary'"[\s\S]*?\{\{ secondaryTargetLabel \}\}/);
  assert.match(source, /secondaryTargetLabel\(\) \{ return seerTargetLabel\(this\.seerTargets, 'secondary'\); \}/);
});

test('pending cards show the recorded source, falling back to the job name', () => {
  // The backend resolves the source recorded in the payload; the job name is
  // only a fallback for rows that recorded no source at all.
  const requestsPage = readFileSync(new URL('./RequestsPage.vue', import.meta.url), 'utf8');
  assert.match(source, /v-if="item\.source_title \|\| item\.name"[^>]*>From \{\{ item\.source_title \|\| item\.name \}\}/);
  assert.match(source, /Suggested from \{\{ item\.source_title \|\| item\.name \}\}/);
  assert.match(settings, /source_title: item\.source_title \|\| item\.name/);
  assert.match(requestsPage, /source_title: item\.source_title \|\| item\.name/);
});
