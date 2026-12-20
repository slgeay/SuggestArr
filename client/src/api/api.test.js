import test from 'node:test';
import assert from 'node:assert/strict';
import axios from 'axios';
import { aiSearchRequest, getSeerTargets, listTraktJobUsers, testSecondarySeerApi, workflowRequestAction } from './api.js';

test('Trakt job users are scoped by role', async () => {
  const originalAdapter = axios.defaults.adapter;
  const requested = [];
  axios.defaults.adapter = async (config) => {
    requested.push(config.url);
    const mediaUser = { external_user_id: 'mine', trakt: { connected: true } };
    return {
      data: config.url === '/api/trakt/me' ? { media_user: mediaUser } : { media_users: [mediaUser] },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    };
  };

  try {
    assert.deepEqual(await listTraktJobUsers('user'), [
      { external_user_id: 'mine', trakt: { connected: true } },
    ]);
    assert.equal((await listTraktJobUsers('admin')).length, 1);
    assert.deepEqual(requested, ['/api/trakt/me', '/api/trakt/media-users']);
  } finally {
    axios.defaults.adapter = originalAdapter;
  }
});

test('workflow actions send seer_target only when a target is chosen', async () => {
  const originalAdapter = axios.defaults.adapter;
  const bodies = [];
  axios.defaults.adapter = async (config) => {
    bodies.push({ url: config.url, body: JSON.parse(config.data) });
    return { data: { status: 'success' }, status: 200, statusText: 'OK', headers: {}, config };
  };

  try {
    await workflowRequestAction('approve', { ids: [1, 2] });
    await workflowRequestAction('retry', { ids: [3] }, 'secondary');
    await workflowRequestAction('request-again', { ids: [4], remove_blacklist: true }, 'primary');
    assert.deepEqual(bodies, [
      { url: '/api/automation/requests/workflow/approve', body: { ids: [1, 2] } },
      { url: '/api/automation/requests/workflow/retry', body: { ids: [3], seer_target: 'secondary' } },
      { url: '/api/automation/requests/workflow/request-again', body: { ids: [4], remove_blacklist: true, seer_target: 'primary' } },
    ]);
  } finally {
    axios.defaults.adapter = originalAdapter;
  }
});

test('the AI Search request carries seer_target only when a target is chosen', async () => {
  const originalAdapter = axios.defaults.adapter;
  const bodies = [];
  axios.defaults.adapter = async (config) => {
    bodies.push(JSON.parse(config.data));
    return { data: { status: 'success' }, status: 200, statusText: 'OK', headers: {}, config };
  };

  try {
    await aiSearchRequest(1399, 'movie', 'because', { title: 'Gap' }, 'gap');
    await aiSearchRequest(1399, 'movie', 'because', { title: 'Gap' }, 'gap', 'secondary');
    assert.deepEqual(bodies[0], { tmdb_id: 1399, media_type: 'movie', rationale: 'because', metadata: { title: 'Gap' }, search_query: 'gap' });
    assert.equal(bodies[1].seer_target, 'secondary');
  } finally {
    axios.defaults.adapter = originalAdapter;
  }
});

test('the Seer target and secondary-test helpers hit their endpoints', async () => {
  const originalAdapter = axios.defaults.adapter;
  const requested = [];
  axios.defaults.adapter = async (config) => {
    requested.push({ url: config.url, method: config.method, body: config.data ? JSON.parse(config.data) : null });
    return { data: { targets: [] }, status: 200, statusText: 'OK', headers: {}, config };
  };

  try {
    await getSeerTargets();
    await testSecondarySeerApi();
    await testSecondarySeerApi({ SECONDARY_SEER_API_URL: 'http://secondary:5055', SECONDARY_SEER_TOKEN: 'token' });
    assert.deepEqual(requested, [
      { url: '/api/seer/targets', method: 'get', body: null },
      { url: '/api/seer/test-secondary', method: 'post', body: {} },
      { url: '/api/seer/test-secondary', method: 'post', body: { SECONDARY_SEER_API_URL: 'http://secondary:5055', SECONDARY_SEER_TOKEN: 'token' } },
    ]);
  } finally {
    axios.defaults.adapter = originalAdapter;
  }
});
