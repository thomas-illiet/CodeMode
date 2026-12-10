<script setup lang="ts">
import UiIcon from "../components/UiIcon.vue";

defineProps<{ matches: number; total?: number }>();
const query = defineModel<string>("query", { required: true });
const status = defineModel<string>("status", { required: true });
const ownership = defineModel<"shared" | "user">("ownership", { required: true });
</script>

<template>
  <div class="catalog-filters">
    <label class="catalog-search">
      <span class="catalog-search-label">Search MCPs</span>
      <UiIcon name="search" />
      <input
        v-model="query"
        type="search"
        :placeholder="ownership === 'user' ? 'Search by name, owner or tag' : 'Search by name, ID or tag'"
        maxlength="120"
      >
    </label>
    <label>
      <span class="catalog-search-label">MCP ownership</span>
      <select v-model="ownership">
        <option value="shared">Shared MCPs</option>
        <option value="user">User MCPs</option>
      </select>
    </label>
    <label class="catalog-status">
      <span class="catalog-search-label">MCP status</span>
      <select v-model="status">
        <option value="">All statuses</option>
        <option value="enabled">Enabled</option>
        <option value="disabled">Disabled</option>
        <option value="archived">Archived</option>
      </select>
    </label>
    <p v-if="total !== undefined" class="catalog-result small" role="status">
      {{ matches === total ? matches : `${matches} of ${total}` }} {{ total === 1 ? "MCP" : "MCPs" }}
    </p>
  </div>
</template>

<style scoped>
.catalog-filters {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(8.5rem, 11rem) minmax(8rem, 10rem) auto;
  align-items: center;
  gap: .65rem;
  padding: .85rem var(--catalog-padding);
  border-block: 1px solid var(--border);
}

.catalog-search { position: relative; }

.catalog-search .ui-icon {
  position: absolute;
  inset: 50% auto auto .8rem;
  translate: 0 -50%;
  color: var(--muted);
  pointer-events: none;
}

.catalog-search input { padding-inline-start: 2.2rem; }

.catalog-search-label {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.catalog-result {
  justify-self: end;
  text-align: end;
}

@media (max-width: 660px) {
  .catalog-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .catalog-search, .catalog-result { grid-column: 1 / -1; }
}
</style>
