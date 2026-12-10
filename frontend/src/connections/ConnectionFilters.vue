<script setup lang="ts">
import { computed } from "vue";
import type { ConnectionList } from "../api/client";
import LoadingStatus from "../components/LoadingStatus.vue";
import UiIcon from "../components/UiIcon.vue";

type Filters = ConnectionList["filters"];
type FilterKey = keyof Filters;

const props = defineProps<{
  filters: Filters;
  options: ConnectionList["options"];
  count: number;
  total: number;
  loading: boolean;
}>();
const query = defineModel<string>("query", { required: true });
const emit = defineEmits<{ apply: [values: Filters]; search: [query: string] }>();
const activeFilters = computed(() => {
  const { q, tag, type, status } = props.filters;
  const chips: { key: FilterKey; text: string }[] = [];
  if (q) chips.push({ key: "q", text: q });
  if (tag) chips.push({ key: "tag", text: props.options.tags.find((item) => item.value === tag)?.label ?? tag });
  if (type) chips.push({ key: "type", text: props.options.types.find((item) => item.value === type)?.label ?? type });
  if (status) chips.push({ key: "status", text: props.options.statuses.find((item) => item.value === status)?.label ?? status });
  return chips;
});

/** Applies one selected filter while preserving the active query and other filters. */
function changeFilter(key: Exclude<FilterKey, "q">, event: Event) {
  const { value } = event.target as HTMLSelectElement;
  emit("apply", { ...props.filters, q: query.value, [key]: value });
}

/** Clears every catalog filter in a single apply event. */
function reset() {
  emit("apply", { q: "", tag: "", type: "", status: "" });
}

/** Clears one active filter while preserving the others and the draft query. */
function remove(key: FilterKey) {
  emit("apply", { ...props.filters, q: query.value, [key]: "" });
}
</script>

<template>
  <section class="catalog-filters" aria-label="Filter MCP catalog">
    <form class="catalog-controls panel" role="search" @submit.prevent="emit('search', query)">
      <label class="catalog-search">Search MCPs
        <span class="search-input">
          <UiIcon name="search" />
          <input v-model="query" type="search" placeholder="Name, description, or tag" maxlength="120">
        </span>
      </label>
      <label class="filter-field">Tag
        <select :value="filters.tag" @change="changeFilter('tag', $event)">
          <option value="">All tags</option>
          <option v-for="choice in options.tags" :key="choice.value" :value="choice.value">{{ choice.label }}</option>
        </select>
      </label>
      <label class="filter-field">Authentication
        <select :value="filters.type" @change="changeFilter('type', $event)">
          <option value="">All types</option>
          <option v-for="choice in options.types" :key="choice.value" :value="choice.value">{{ choice.label }}</option>
        </select>
      </label>
      <label class="filter-field">Status
        <select :value="filters.status" @change="changeFilter('status', $event)">
          <option value="">All statuses</option>
          <option v-for="choice in options.statuses" :key="choice.value" :value="choice.value">{{ choice.label }}</option>
        </select>
      </label>
    </form>
    <div class="catalog-results">
      <LoadingStatus v-if="loading" label="Loading connections…" />
      <p v-else class="small result-count" role="status">{{ count }} {{ count === 1 ? "MCP" : "MCPs" }}<span v-if="count !== total"> of {{ total }}</span></p>
      <div v-if="activeFilters.length" class="applied-filters" aria-label="Active filters">
        <button v-for="chip in activeFilters" :key="chip.key" type="button" class="tag applied-filter" :aria-label="`Remove filter ${chip.text}`" @click="remove(chip.key)">
          <span>{{ chip.text }}</span><UiIcon name="close" />
        </button>
        <button type="button" class="button button-quiet clear-all" @click="reset">Clear filters</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.catalog-filters { min-width: 0; }
.catalog-controls {
  display: grid;
  grid-template-columns: minmax(0, 2.3fr) repeat(3, minmax(0, 1fr));
  align-items: end;
  gap: .85rem;
  padding: clamp(.85rem, 2.5vw, 1.15rem);
}
.search-input { display: flex; position: relative; align-items: center; min-width: 0; }
.search-input svg { position: absolute; inset-inline-start: .7rem; width: 1.03rem; color: var(--muted); pointer-events: none; }
.search-input input { padding-inline-start: 2rem; }
.catalog-results {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: .3rem 1rem;
  margin-block-start: .75rem;
}
.result-count { min-height: 1.5rem; font-weight: 630; }
.applied-filters { display: flex; flex-wrap: wrap; align-items: center; gap: .4rem; min-width: 0; }
.applied-filter { display: inline-flex; gap: .35rem; align-items: center; min-width: 0; max-width: 100%; }
.applied-filter span { overflow-wrap: anywhere; }
.applied-filter svg { width: .75rem; flex-shrink: 0; }
.clear-all { min-height: 1.85rem; padding-block: .2rem; }
@media (max-width: 1080px) {
  .catalog-controls { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .catalog-search { grid-column: 1 / -1; }
}
@media (max-width: 430px) {
  .catalog-controls { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem; }
  .filter-field:last-of-type { grid-column: 1 / -1; }
}
</style>
