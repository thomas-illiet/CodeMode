<script setup lang="ts">
import { computed, nextTick, shallowRef, useTemplateRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { connectionsApi } from "../api/client";
import type { ConnectionList, Connector } from "../api/client";
import { useResource } from "../api/useResource";
import CatalogEditor from "../catalog/CatalogEditor.vue";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import UiIcon from "../components/UiIcon.vue";
import { useDebouncedSearch } from "../components/useDebouncedSearch";
import ConnectionCard from "./ConnectionCard.vue";
import ConnectionFilters from "./ConnectionFilters.vue";
import PrivateConnectorManagement from "./PrivateConnectorManagement.vue";

type PrivateAction = { type: "create" } | { type: "edit" | "delete"; connectorId: string; label: string };

const route = useRoute();
const router = useRouter();
const notice = shallowRef("");
const privateAction = shallowRef<PrivateAction>();
const addPrivateButton = useTemplateRef<HTMLButtonElement>("addPrivateButton");
let dialogOpener: HTMLElement | null = null;
const controlKeys = ["q", "tag", "type", "status"] as const;
const routeFilters = computed(() => ({
  q: typeof route.query.q === "string" ? route.query.q.slice(0, 120) : "",
  tag: typeof route.query.tag === "string" ? route.query.tag.slice(0, 40) : "",
  type: typeof route.query.type === "string" ? route.query.type : "",
  status: typeof route.query.status === "string" ? route.query.status : "",
}));
const draft = shallowRef(routeFilters.value.q);
const { data, error, loading, refresh } = useResource((signal) => connectionsApi.list(routeFilters.value, signal));
const filters = computed(() => loading.value ? routeFilters.value : data.value?.filters ?? routeFilters.value);
const { schedule, submit, cancel } = useDebouncedSearch((q) => {
  if (q !== routeFilters.value.q) navigate({ ...routeFilters.value, q }, "replace");
});

const search = computed({
  /** Returns the current connection search draft for input binding. */
  get: () => draft.value,
  /** Stores a connection query change and schedules route synchronization. */
  set: (value: string) => {
    draft.value = value;
    schedule(value);
  },
});

watch(() => routeFilters.value.q, (q) => {
  if (q === draft.value.trim()) return;
  cancel();
  draft.value = q;
});
watch(routeFilters, () => { void refresh(); }, { immediate: true });

/** Writes non-empty connection filters to the route with push or replace semantics. */
function navigate(values: ConnectionList["filters"], method: "push" | "replace") {
  const query = Object.fromEntries(controlKeys.filter((key) => values[key]).map((key) => [key, values[key]]));
  void router[method]({ name: "connections", query });
}

/** Cancels pending search, trims the query, and pushes the selected filters. */
function apply(values: ConnectionList["filters"]) {
  cancel();
  draft.value = values.q;
  navigate({ ...values, q: values.q.trim() }, "push");
}

/** Applies a tag while preserving the current route filters and draft query. */
function selectTag(tag: string) {
  apply({ ...routeFilters.value, q: draft.value, tag });
}

/** Displays a success notice and reloads the connection directory. */
function updated(message: string) {
  notice.value = message;
  void refresh();
}

/** Opens a private MCP action and remembers the focused opener. */
function showPrivateAction(action: PrivateAction) {
  dialogOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  privateAction.value = action;
}

/** Opens edit or delete management for the selected private connector. */
function managePrivate(connector: Connector, type: "edit" | "delete") {
  showPrivateAction({ type, connectorId: connector.id, label: connector.label });
}

/** Handles a saved private MCP, clearing filters when a new item would be hidden. */
function privateSaved(message: string) {
  if (privateAction.value?.type === "delete") dialogOpener = null;
  if (privateAction.value?.type === "create" && controlKeys.some((key) => routeFilters.value[key])) {
    notice.value = message;
    apply({ q: "", tag: "", type: "", status: "" });
    return;
  }
  updated(message);
}

/** Closes private management and restores focus to its opener or add button. */
async function closePrivateAction() {
  privateAction.value = undefined;
  const opener = dialogOpener;
  dialogOpener = null;
  await nextTick();
  (opener?.isConnected ? opener : addPrivateButton.value)?.focus();
}
</script>

<template>
  <header class="page-heading">
    <div class="section-row">
      <h1>My connections</h1>
      <button ref="addPrivateButton" class="button button-primary" type="button" @click="showPrivateAction({ type: 'create' })">
        <UiIcon name="plus" /> Add private MCP
      </button>
    </div>
    <p>Enable the MCPs you want to use. Their catalog-approved tools become available to your clients automatically.</p>
  </header>
  <Feedback :error="error" :notice="notice" />
  <LoadingStatus v-if="loading && !data" label="Loading connections…" />
  <button v-if="error" class="button" :disabled="loading" @click="refresh()">Retry</button>
  <div v-if="data" class="catalog-content">
    <ConnectionFilters
      v-model:query="search"
      :filters="filters"
      :options="data.options"
      :count="data.items.length"
      :total="data.total"
      :loading="loading"
      @apply="apply"
      @search="submit"
    />
    <div :aria-busy="loading">
      <div v-if="data.items.length" class="connection-grid">
        <ConnectionCard
          v-for="connector in data.items"
          :key="connector.id"
          :connector="connector"
          :selected-tag="filters.tag"
          @changed="updated"
          @tag="selectTag"
          @manage="managePrivate(connector, $event)"
        />
      </div>
      <section v-else-if="!loading" class="panel catalog-empty">
        <span class="empty-mark"><UiIcon :name="data.total ? 'search' : 'link'" /></span>
        <h2>{{ data.total ? "No MCPs match your filters" : "No MCPs available" }}</h2>
        <p>{{ data.total ? "Try a different search or clear the active filters." : "Add a private MCP to get started." }}</p>
      </section>
    </div>
  </div>
  <CatalogEditor v-if="privateAction?.type === 'create'" private-mode @close="closePrivateAction" @saved="privateSaved" />
  <PrivateConnectorManagement
    v-else-if="privateAction"
    :key="privateAction.connectorId"
    :action="privateAction.type"
    :connector-id="privateAction.connectorId"
    :label="privateAction.label"
    @close="closePrivateAction"
    @saved="privateSaved"
  />
</template>

<style scoped>
.catalog-content { display: grid; gap: .9rem; min-width: 0; }
.connection-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 17.5rem), 1fr));
  gap: .85rem;
}
.catalog-empty {
  min-height: 12rem;
  justify-items: center;
  align-content: center;
  gap: .45rem;
  text-align: center;
}
.empty-mark {
  display: grid;
  place-items: center;
  width: 2.45rem;
  aspect-ratio: 1;
  border-radius: .7rem;
  background: var(--soft);
  color: var(--green);
  margin-block-end: .25rem;
}
.empty-mark svg { width: 1.15rem; }
</style>
