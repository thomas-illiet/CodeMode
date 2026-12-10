<script setup lang="ts">
import { onMounted, shallowRef } from "vue";
import { tokensApi } from "../api/client";
import { useResource } from "../api/useResource";
import CopyButton from "../components/CopyButton.vue";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import UiIcon from "../components/UiIcon.vue";
import OpenCodeConfig from "./OpenCodeConfig.vue";
import TokenCreate from "./TokenCreate.vue";
import TokenList from "./TokenList.vue";

const notice = shallowRef("");
const { data, error, loading, refresh } = useResource(tokensApi.list);
onMounted(() => { void refresh(); });

/** Updates the optional notice and reloads token data after a child action. */
function updated(message?: string) {
  notice.value = message ?? "";
  void refresh();
}
</script>

<template>
  <header class="page-heading">
    <h1>My MCP tokens</h1>
    <p>Create a separate access token for each client so you can revoke them independently.</p>
  </header>
  <Feedback :error="error" :notice="notice" />
  <LoadingStatus v-if="loading" label="Loading MCP tokens…" />
  <button v-if="error" class="button" @click="refresh()">Retry</button>
  <div v-if="data" class="token-workspace" :aria-busy="loading">
    <div class="token-management">
      <TokenCreate @created="updated()" />
      <TokenList :items="data.items" @changed="updated" />
    </div>
    <aside class="token-setup" aria-label="Client setup">
      <section class="panel endpoint-panel">
        <h2><UiIcon name="link" /> MCP endpoint</h2>
        <code>{{ data.mcp_url }}</code>
        <CopyButton :value="data.mcp_url" label="Copy endpoint" />
      </section>
      <OpenCodeConfig :v1="data.opencode_v1" :v2="data.opencode_v2" />
    </aside>
  </div>
</template>

<style scoped>
.token-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1.65fr) minmax(17rem, 1fr);
  gap: .9rem;
  align-items: start;
  min-width: 0;
}
.token-management, .token-setup { display: grid; gap: .8rem; min-width: 0; }
.endpoint-panel { gap: .65rem; }
.endpoint-panel h2 { display: flex; align-items: center; gap: .48rem; }
.endpoint-panel h2 svg { color: var(--green); }
.endpoint-panel > code {
  padding: .6rem .7rem;
  overflow-wrap: anywhere;
  background: var(--soft);
  color: var(--green);
  border: 1px solid var(--border);
  border-radius: .55rem;
}
@media (max-width: 1080px) {
  .token-workspace { grid-template-columns: minmax(0, 1fr); }
}
</style>
