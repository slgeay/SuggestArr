import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const source = readFileSync(new URL('./MediaDetailsModal.vue', import.meta.url), 'utf8');

test('the director row sits below cast and above the streaming providers', () => {
  const castAt = source.indexOf('v-if="details.cast.length"');
  const directorAt = source.indexOf('v-if="details.directors.length"');
  const streamAt = source.indexOf('v-if="streamLogos.length"');
  assert.ok(castAt > -1 && directorAt > -1 && streamAt > -1);
  assert.ok(castAt < directorAt && directorAt < streamAt, 'Director must render between Cast and Stream on');
  assert.match(source, /<dt class="text-ink-4">Director<template v-if="details\.directors\.length > 1">s<\/template><\/dt>/);
  assert.match(source, /\{\{ directorNames \}\}/);
});

test('the director row counts toward the extra-details section and defaults to an empty list', () => {
  const hasExtra = source.slice(source.indexOf('hasExtraDetails() {'), source.indexOf('streamLogos() {'));
  assert.match(hasExtra, /this\.details\.directors\.length/);
  const load = source.slice(source.indexOf('async loadDetails() {'), source.indexOf('async toggleTrailer('));
  assert.match(load, /directors: details\.directors \|\| \[\]/);
  const names = source.slice(source.indexOf('directorNames() {'), source.indexOf('genreLabel() {'));
  assert.match(names, /this\.details\.directors\.map\(person => person\.name\)\.join\(', '\)/);
});
