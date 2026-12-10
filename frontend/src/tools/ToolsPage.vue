<script setup lang="ts">
import { computed, shallowRef, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { connectionsApi } from "../api/client";
import type { ToolStatusFilter } from "../api/client";
import { useResource } from "../api/useResource";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import Pagination from "../components/Pagination.vue";
import UiIcon from "../components/UiIcon.vue";
import { useDebouncedSearch } from "../components/useDebouncedSearch";
import ToolSearch from "./ToolSearch.vue";
import ToolSection from "./ToolSection.vue";

const props = defineProps<{ connectorId: string }>();
const route = useRoute();
const router = useRouter();
const query = computed(() => typeof route.query.q === "string" ? route.query.q.slice(0, 120) : "");
const page = computed(() => typeof route.query.page === "string" && /^\d{1,6}$/.test(route.query.page)
  ? Math.max(1, Number(route.query.page)) : 1);
const toolStatus = computed<ToolStatusFilter>(() => route.query.status === "excluded" || route.query.status === "all"
  ? route.query.status : "available");
const draft = shallowRef(query.value);
const search = useDebouncedSearch((text) => {
  if (text === query.value) return;
  void router.replace({ query: routeQuery(text, toolStatus.value) });
});
const { data: response, error, loading, refresh } = useResource(async (signal) => {
  const requestedStatus = toolStatus.value;
  const catalog = await connectionsApi.tools(
    props.connectorId,
    query.value,
    page.value,
    requestedStatus,
    signal,
  );
  return { catalog, status: requestedStatus };
});
const data = computed(() => response.value?.catalog);
const resultsCurrent = computed(() => response.value?.status === toolStatus.value);
const availableTools = computed(() => resultsCurrent.value
  ? data.value?.items.filter((tool) => tool.status === "available") ?? [] : []);
const excludedTools = computed(() => resultsCurrent.value
  ? data.value?.items.filter((tool) => tool.status === "excluded") ?? [] : []);
const emptyCopy = computed(() => {
  if (query.value) return {
    title: "No tools match your search",
    description: "Try a different tool name or clear the search.",
  };
  if (toolStatus.value === "available") return {
    title: "No available tools",
    description: "This MCP has no tools allowed by the catalog.",
  };
  if (toolStatus.value === "excluded") return {
    title: "No excluded tools",
    description: "No safely displayable tools were excluded by catalog policy.",
  };
  return {
    title: "No discoverable tools",
    description: "This service did not return any tools that can be safely displayed.",
  };
});

watch([() => props.connectorId, query, page, toolStatus], (current, previous) => {
  search.cancel();
  draft.value = query.value;
  void refresh(previous?.[0] !== current[0]);
}, { immediate: true });

/** Builds the canonical tool route query, omitting default values and page one. */
function routeQuery(text: string, status: ToolStatusFilter, nextPage = 1) {
  return {
    ...(text ? { q: text } : {}),
    ...(status !== "available" ? { status } : {}),
    ...(nextPage > 1 ? { page: String(nextPage) } : {}),
  };
}

/** Updates the draft tool query and schedules route synchronization. */
function updateQuery(text: string) {
  draft.value = text;
  search.schedule(text);
}

/** Applies a status filter, preserves the current search draft, and resets pagination. */
function updateStatus(status: ToolStatusFilter) {
  search.cancel();
  const text = draft.value.trim();
  if (status === toolStatus.value && text === query.value) return;
  void router.push({ query: routeQuery(text, status) });
}

/** Submits a changed query or navigates to the requested result page. */
function goToPage(nextPage: number) {
  if (draft.value.trim() !== query.value) {
    search.submit(draft.value);
    return;
  }
  if (loading.value) return;
  void router.push({ query: routeQuery(query.value, toolStatus.value, nextPage) });
}
</script>

<template>
  <header class="page-heading">
    <RouterLink class="back-link tool-back" :to="{ name: 'connections' }"><UiIcon name="arrow-left" /> Back to connections</RouterLink>
    <h1>{{ data ? `Tools for ${data.connector.label}` : "Connector tools" }}</h1>
    <p v-if="data?.connector.description">{{ data.connector.description }}</p>
  </header>
  <Feedback :error="error" />
  <LoadingStatus v-if="loading && data?.status !== 'ready'" class="panel" label="Loading tools…" />
  <button v-if="error && data?.status !== 'unavailable'" class="button" @click="refresh()">Retry</button>
  <section v-if="data?.status === 'inactive'" class="panel">
    <h2>Connection inactive</h2>
    <p>Enable or configure this connection from My connections to view its tools.</p>
  </section>
  <section v-else-if="data?.status === 'unavailable'" class="panel">
    <h2>Catalog temporarily unavailable</h2>
    <p>Code Mode could not read this service’s tools.</p>
    <button class="button" :disabled="loading" @click="refresh()">Retry</button>
  </section>
  <div v-else-if="data" class="stack">
    <ToolSearch
      :model-value="draft"
      :total="data.total"
      :available-total="data.available_total"
      :excluded-total="data.excluded_total"
      :loading="loading"
      :status="toolStatus"
      @update:model-value="updateQuery"
      @update:status="updateStatus"
      @submit="search.submit(draft)"
    />
    <div class="stack" :aria-busy="loading">
      <LoadingStatus v-if="loading && !resultsCurrent" class="panel" label="Loading filtered tools…" />
      <template v-else-if="resultsCurrent && data.items.length">
        <ToolSection v-if="availableTools.length" status="available" :tools="availableTools" :total="data.available_total" />
        <ToolSection v-if="excludedTools.length" status="excluded" :tools="excludedTools" :total="data.excluded_total" />
      </template>
      <section v-else-if="resultsCurrent && !loading" class="panel">
        <h2>{{ emptyCopy.title }}</h2>
        <p>{{ emptyCopy.description }}</p>
      </section>
      <Pagination v-if="resultsCurrent" :page="data.page" :pages="data.page_count" label="Tool pagination" @change="goToPage" />
    </div>
  </div>
</template>

<style scoped>
.tool-back { display: inline-flex; align-items: center; gap: .35rem; }
</style>
