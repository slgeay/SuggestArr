<template>
  <label class="flex flex-col gap-1.5">
    <span class="text-[0.8125rem] font-semibold text-ink-2">{{ label }}</span>
    <select :value="modelValue" class="ui-input" :aria-label="label" @change="$emit('update:modelValue', $event.target.value)">
      <option v-for="target in options" :key="target.id" :value="target.id">{{ target.label }}</option>
    </select>
    <span v-if="hint" class="text-xs text-ink-4">{{ hint }}</span>
  </label>
</template>

<script>
import { configuredSeerTargets } from '@/utils/seerTargets.js';

// The Seer target choice shown while approving or requesting, next to the
// profile choice. The host renders it only when a secondary target is
// configured (hasSecondaryTarget), so a single-Seer install never sees it.
export default {
  name: 'SeerTargetChoice',
  props: {
    // The targets from GET /api/seer/targets (loadSeerTargets).
    targets: { type: Array, default: () => [] },
    modelValue: { type: String, default: 'primary' },
    label: { type: String, default: 'Seer target' },
    hint: { type: String, default: 'Which Seer instance receives the request.' },
  },
  emits: ['update:modelValue'],
  computed: {
    options() { return configuredSeerTargets(this.targets); },
  },
};
</script>
