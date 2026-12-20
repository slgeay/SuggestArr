<template>
  <div class="min-w-0 px-5 py-4 max-sm:px-4">
    <ServiceCardHeader icon="fas fa-server" title="Secondary media server" description="Optional. Titles present on this server are treated as already owned and never requested, exactly like the primary server. Users and watch history are still read from the primary server only." :status="getSecondaryStatus" :status-text="getSecondaryStatusText" :folded="isFolded(getSecondaryStatus)" :summary="foldSummary" @toggle="editing = !editing" />
    <div v-show="!isFolded(getSecondaryStatus)">
      <div class="mb-4 flex flex-col gap-1.5 last:mb-0 [&>label]:text-[0.8125rem] [&>label]:font-semibold [&>label]:text-ink-2">
        <label for="secondaryService">Service</label>
        <select id="secondaryService" v-model="localConfig.SECONDARY_SERVICE" class="ui-input" :disabled="isLoading">
          <option value="">None (disabled)</option>
          <option v-for="option in serviceOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
        <span class="text-xs text-ink-4">Leave on “None” to ignore a second server. Changing the service clears the connection test below.</span>
      </div>

      <template v-if="localConfig.SECONDARY_SERVICE">
        <div class="mb-4 flex flex-col gap-1.5 last:mb-0 [&>label]:text-[0.8125rem] [&>label]:font-semibold [&>label]:text-ink-2">
          <label for="secondaryApiUrl">{{ serviceLabel }} URL</label>
          <input id="secondaryApiUrl" v-model="localConfig.SECONDARY_API_URL" type="url" :placeholder="urlPlaceholder" class="ui-input" :disabled="isLoading" />
        </div>
        <div class="mb-4 flex flex-col gap-1.5 last:mb-0 [&>label]:text-[0.8125rem] [&>label]:font-semibold [&>label]:text-ink-2">
          <label for="secondaryToken">API token</label>
          <div class="flex gap-2">
            <input
              id="secondaryToken"
              v-model="localConfig.SECONDARY_TOKEN"
              :type="showToken ? 'text' : 'password'"
              placeholder="Enter your API token"
              class="ui-input"
              :disabled="isLoading"
            />
            <button @click="showToken = !showToken" type="button" :aria-label="showToken ? 'Hide token' : 'Show token'" :aria-pressed="showToken.toString()" class="ui-btn w-[42px] shrink-0 px-0" :disabled="isLoading">
              <i aria-hidden="true" :class="showToken ? 'fas fa-eye-slash' : 'fas fa-eye'"></i>
            </button>
          </div>
        </div>
        <button
          @click="testAndFetch"
          class="ui-btn mt-4"
          :disabled="isLoading || !localConfig.SECONDARY_API_URL || !localConfig.SECONDARY_TOKEN || fetching"
        >
          <i aria-hidden="true" v-if="fetching" class="fas fa-spinner fa-spin"></i>
          <i aria-hidden="true" v-else-if="connected" class="fas fa-check"></i>
          <i aria-hidden="true" v-else class="fas fa-plug"></i>
          {{ fetching ? 'Connecting…' : (connected ? 'Connected' : 'Test & load') }}
        </button>
      </template>

      <!-- Libraries -->
      <div v-if="connected && libraries.length > 0" class="mt-5 overflow-hidden rounded-ctl border border-edge bg-panel-2">
        <section class="p-4">
          <div class="flex items-baseline justify-between gap-3">
            <h4 class="m-0 text-[0.8125rem] font-bold text-ink">Libraries</h4>
            <button v-if="selectedLibraries.length > 0" type="button" class="flex cursor-pointer items-center gap-1.5 rounded-md border-0 bg-transparent px-2 py-1 text-xs font-semibold text-brand-ink hover:enabled:bg-raised disabled:cursor-not-allowed disabled:opacity-50" @click="clearLibraries">Clear</button>
          </div>
          <p class="mt-1 mb-3.5 text-xs leading-normal text-ink-4">Libraries to check for already-owned titles. None selected means every library is checked.</p>
          <div class="flex flex-wrap gap-2">
            <div
              v-for="lib in libraries"
              :key="lib._id"
              role="checkbox"
              tabindex="0"
              :aria-checked="String(isLibSelected(lib._id))"
              class="inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1.5 text-[0.8125rem] [&>i]:text-[0.6875rem] [&>i]:opacity-70"
              :class="isLibSelected(lib._id) ? 'border-brand-ink bg-brand-soft/60 text-ink' : 'border-edge-strong bg-canvas text-ink-3 hover:border-ink-4 hover:text-ink'"
              @click="toggleLibrary(lib)"
              @keydown.space.prevent="toggleLibrary(lib)"
            >
              <i aria-hidden="true" :class="isLibSelected(lib._id) ? 'fas fa-check' : getLibraryIcon(lib._type)"></i>
              <span>{{ lib._name }}</span>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<script>
import ServiceCardHeader from '../ServiceCardHeader.vue';
import { fetchJellyfinLibraries, fetchPlexLibraries } from '@/api/api';
import serviceCard from './serviceCard.js';

/**
 * Optional secondary media server (Plex, Jellyfin or Emby). Its libraries only
 * widen the "already owned" set so nothing present on it gets requested again.
 * Shares the page's settings through the `serviceCard` mixin; saving stays in
 * SettingsServices.
 */
export default {
  name: 'SecondaryMediaServerCard',
  mixins: [serviceCard],
  components: { ServiceCardHeader },
  data() {
    return {
      showToken: false,
      fetching: false,
      connected: false,
      libraries: [],
      selectedLibraries: [],
      serviceOptions: [
        { value: 'plex', label: 'Plex' },
        { value: 'jellyfin', label: 'Jellyfin' },
        { value: 'emby', label: 'Emby' }
      ],
    };
  },
  computed: {
    serviceLabel() {
      return { plex: 'Plex', emby: 'Emby', jellyfin: 'Jellyfin' }[this.localConfig.SECONDARY_SERVICE] || '';
    },
    urlPlaceholder() {
      return this.localConfig.SECONDARY_SERVICE === 'plex' ? 'http://localhost:32400' : 'http://localhost:8096';
    },
    foldSummary() {
      return [this.serviceLabel, this.localConfig.SECONDARY_API_URL].filter(Boolean).join(' · ');
    },
    getSecondaryStatus() {
      if (!this.localConfig.SECONDARY_SERVICE) return 'status-disconnected';
      if (this.connected) return 'status-connected';
      return 'status-warning';
    },
    getSecondaryStatusText() {
      if (!this.localConfig.SECONDARY_SERVICE) return 'Disabled';
      if (this.connected) return 'Connected';
      return 'Not tested';
    },
  },
  watch: {
    'localConfig.SECONDARY_SERVICE'() {
      // A different provider invalidates the previous connection test.
      this.onReset();
    },
  },
  mounted() {
    // Silent connection check of the saved secondary server.
    if (this.localConfig.SECONDARY_SERVICE && this.localConfig.SECONDARY_API_URL && this.localConfig.SECONDARY_TOKEN) {
      this.testAndFetch(true);
    }
  },
  methods: {
    onReset() {
      this.connected = false;
      this.libraries = [];
      this.selectedLibraries = [];
    },
    async testAndFetch(silent = false) {
      const service = this.localConfig.SECONDARY_SERVICE;
      if (!service || !this.localConfig.SECONDARY_API_URL || !this.localConfig.SECONDARY_TOKEN) return;
      try {
        const url = this.localConfig.SECONDARY_API_URL.trim();
        new URL(url.startsWith('http') ? url : `http://${url}`);
      } catch {
        if (!silent) this._notifyError('Invalid URL format.', { position: 'top-right', duration: 4000 });
        return;
      }
      this.fetching = true;
      this.connected = false;
      try {
        // The library endpoints take explicit credentials in the request body,
        // so the secondary server is tested without touching the primary one.
        const res = service === 'plex'
          ? await fetchPlexLibraries({
            PLEX_API_URL: this.localConfig.SECONDARY_API_URL,
            PLEX_TOKEN: this.localConfig.SECONDARY_TOKEN,
          })
          : await fetchJellyfinLibraries({
            JELLYFIN_API_URL: this.localConfig.SECONDARY_API_URL,
            JELLYFIN_TOKEN: this.localConfig.SECONDARY_TOKEN,
          });
        const items = res.data.items || [];
        this.libraries = service === 'plex'
          ? items.map(lib => ({ _id: lib.key, _name: lib.title, _type: lib.type, _raw: lib }))
          : items.map(lib => ({ _id: lib.ItemId, _name: lib.Name, _type: lib.CollectionType, _raw: lib }));
        this.connected = true;
        this.loadSavedLibraries();
        if (!silent && this.$toast) this.$toast.success(`Connected! Found ${this.libraries.length} libraries.`, { position: 'top-right', duration: 3000 });
      } catch (error) {
        console.error('Secondary media server connection failed:', error);
        this.connected = false;
        this.libraries = [];
        if (!silent) this._notifyError('Failed to connect. Check your URL and token.');
      } finally {
        this.fetching = false;
      }
    },
    isLibSelected(id) {
      return this.selectedLibraries.some(l => l.id === id);
    },
    toggleLibrary(lib) {
      const idx = this.selectedLibraries.findIndex(l => l.id === lib._id);
      if (idx >= 0) {
        this.selectedLibraries.splice(idx, 1);
      } else {
        this.selectedLibraries.push({ id: lib._id, name: lib._name });
      }
      this.localConfig.SECONDARY_LIBRARIES = [...this.selectedLibraries];
    },
    clearLibraries() {
      this.selectedLibraries = [];
      this.localConfig.SECONDARY_LIBRARIES = [];
    },
    loadSavedLibraries() {
      const saved = this.localConfig.SECONDARY_LIBRARIES || [];
      this.selectedLibraries = saved.filter(lib => typeof lib === 'object' && lib.id).map(lib => ({ id: lib.id, name: lib.name }));
    },
    getLibraryIcon(type) {
      const icons = { movies: 'fas fa-film', movie: 'fas fa-film', tvshows: 'fas fa-tv', show: 'fas fa-tv', music: 'fas fa-music', artist: 'fas fa-music', books: 'fas fa-book', photo: 'fas fa-images', photos: 'fas fa-images' };
      return icons[type] || 'fas fa-folder';
    },
  },
};
</script>
