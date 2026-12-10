<script setup lang="ts">
import { useTemplateRef } from "vue";
import type { ToolStatusFilter } from "../api/client";
import LoadingStatus from "../components/LoadingStatus.vue";
import UiIcon from "../components/UiIcon.vue";

defineProps<{
  total: number;
  availableTotal: number;
  excludedTotal: number;
  loading: boolean;
}>();
const query = defineModel<string>({ required: true });
const status = defineModel<ToolStatusFilter>("status", { required: true });
const emit = defineEmits<{ submit: [] }>();
const input = useTemplateRef<HTMLInputElement>("input");

/** Clears the tool query and returns focus to the search input. */
function clearSearch() {
  query.value = "";
  input.value?.focus();
}
</script>

<template>
  <section class="panel tool-toolbar">
    <form class="tool-search" role="search" @submit.prevent="emit('submit')">
      <label>Search tools
        <span class="search-input">
          <UiIcon name="search" />
          <input ref="input" v-model="query" type="search" placeholder="Tool name or description" maxlength="120">
        </span>
      </label>
    </form>
    <label class="tool-status-filter">Tool status
      <select v-model="status">
        <option value="available">Available ({{ availableTotal }})</option>
        <option value="excluded">Excluded ({{ excludedTotal }})</option>
        <option value="all">All tools ({{ availableTotal + excludedTotal }})</option>
      </select>
    </label>
    <div class="tool-results">
      <LoadingStatus v-if="loading" label="Loading tools…" />
      <p v-else class="small" role="status">
        {{ total }} matching {{ total === 1 ? "tool" : "tools" }}
      </p>
      <button v-if="query" class="button button-quiet" type="button" @click="clearSearch">Clear search</button>
    </div>
  </section>
</template>

<style scoped>
.tool-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: end;
  flex-wrap: wrap;
  gap: .7rem 1rem;
  padding: clamp(.85rem, 2.5vw, 1.15rem);
}
.tool-search { flex: 1 1 23rem; max-width: 35rem; min-width: 0; }
.tool-status-filter { flex: 0 1 12rem; min-width: 10rem; }
.search-input { display: flex; position: relative; align-items: center; min-width: 0; }
.search-input svg { position: absolute; inset-inline-start: .7rem; width: 1.03rem; color: var(--muted); pointer-events: none; }
.search-input input { padding-inline-start: 2rem; }
.tool-results { display: flex; align-items: center; justify-content: space-between; gap: .5rem; min-height: 2.5rem; }
.tool-results > p { font-weight: 630; }
@media (max-width: 690px) {
  .tool-status-filter { flex: 1 1 10rem; }
  .tool-results { width: 100%; min-height: 1.6rem; }
  .tool-results .button { min-height: 1.85rem; padding-block: .2rem; }
}
</style>
