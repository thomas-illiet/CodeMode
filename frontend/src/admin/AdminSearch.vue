<script setup lang="ts">
import { computed, useTemplateRef } from "vue";
import UiIcon from "../components/UiIcon.vue";
import { useDebouncedSearch } from "../components/useDebouncedSearch";

withDefaults(defineProps<{ label: string; autofocus?: boolean; placeholder?: string }>(), {
  placeholder: "Name or email",
});
const draft = defineModel<string>({ required: true });
const emit = defineEmits<{ search: [query: string] }>();
const { schedule, submit } = useDebouncedSearch((query) => emit("search", query));
const value = computed({
  /** Returns the current search draft for input binding. */
  get: () => draft.value,
  /** Stores an input change and schedules its debounced search. */
  set(query: string) {
    draft.value = query;
    schedule(query);
  },
});
const input = useTemplateRef<HTMLInputElement>("query");

/** Moves keyboard focus to the primary admin search control. */
function focus() {
  input.value?.focus();
}

defineExpose({ focus });
</script>

<template>
  <form class="admin-search" role="search" @submit.prevent="submit(draft)">
    <label class="admin-search-field">
      <span class="admin-search-label">{{ label }}</span>
      <UiIcon name="search" />
      <input ref="query" v-model="value" type="search" maxlength="120" :placeholder="placeholder" :autofocus="autofocus">
    </label>
  </form>
</template>

<style scoped>
.admin-search {
  display: grid;
  width: var(--admin-search-width, min(100%, 25rem));
  min-width: 0;
}

.admin-search-field { position: relative; }

.admin-search-field .ui-icon {
  position: absolute;
  inset: 50% auto auto .8rem;
  translate: 0 -50%;
  color: var(--muted);
  pointer-events: none;
}

.admin-search-field input { padding-inline-start: 2.2rem; }

.admin-search-label {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
