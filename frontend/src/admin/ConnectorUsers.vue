<script setup lang="ts">
import { onMounted, shallowRef, useTemplateRef } from "vue";
import { adminApi } from "../api/client";
import type { ConnectorUser } from "../api/client";
import { useResource } from "../api/useResource";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import ModalDialog from "../components/ModalDialog.vue";
import Pagination from "../components/Pagination.vue";
import AdminSearch from "./AdminSearch.vue";

const props = defineProps<{ connectorId: string; label: string }>();
const emit = defineEmits<{ close: [] }>();
const dialog = useTemplateRef("users");
const accountSearch = shallowRef("");
const query = shallowRef("");
const page = shallowRef(1);
const { data, error, loading, refresh } = useResource(
  (signal) => adminApi.connectorUsers(props.connectorId, query.value, page.value, signal),
);
onMounted(() => {
  void refresh();
});

/** Selects and loads a page of users connected to the MCP. */
function changePage(next: number) {
  page.value = next;
  void refresh();
}

/** Applies a new account query and reloads the first connection-state page. */
function search(term: string) {
  if (query.value === term) return;
  query.value = term;
  changePage(1);
}

/** Formats a connection status for connector users. */
function statusLabel(status: string) {
  if (status === "reconnect") return "New token required";
  if (status === "disconnected") return "Not configured";
  return status.replaceAll(/[-_]/g, " ").replace(/^./, (character) => character.toUpperCase());
}

/** Returns the display name used by connector users. */
function accountName(account: ConnectorUser) {
  return account.display_name || account.login || account.principal_id;
}
</script>

<template>
  <ModalDialog ref="users" :title="`User connections for ${label}`" wide @close="emit('close')">
    <div class="stack compact">
      <AdminSearch v-model="accountSearch" label="Search users" autofocus @search="search" />
      <Feedback :error="error" />
      <button v-if="error" class="button" type="button" @click="refresh()">Retry</button>
      <LoadingStatus v-if="loading" label="Loading connection states…" />
      <table v-if="data?.items.length" class="connection-states" role="table" aria-label="User connection states" :aria-busy="loading">
        <thead class="connection-states-head" role="rowgroup">
          <tr role="row">
            <th scope="col" role="columnheader">Account</th>
            <th scope="col" role="columnheader">Configured</th>
            <th scope="col" role="columnheader">Enabled</th>
            <th scope="col" role="columnheader">Status</th>
          </tr>
        </thead>
        <tbody class="connection-states-body" role="rowgroup">
          <tr v-for="account in data.items" :key="account.principal_id" class="connection-state-row" role="row">
            <th class="connection-state-account" scope="row" role="rowheader">
              {{ accountName(account) }}
              <span v-if="account.login" class="small connection-state-login">{{ account.login }}</span>
              <span v-if="account.account_type === 'service_account'" class="badge">Service account</span>
            </th>
            <td class="connection-state-detail" role="cell">
              <span class="connection-state-label small" aria-hidden="true">Configured</span>
              {{ account.configured ? "Yes" : "No" }}
            </td>
            <td class="connection-state-detail" role="cell">
              <span class="connection-state-label small" aria-hidden="true">Enabled</span>
              {{ account.enabled ? "Yes" : "No" }}
            </td>
            <td class="connection-state-status" role="cell">
              <span class="badge" :class="{ 'badge-positive': account.enabled }">{{ statusLabel(account.status) }}</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else-if="data && !loading">No users match the search or have a connection for this MCP.</p>
      <Pagination v-if="data && data.page_count > 1" :page="data.page" :pages="data.page_count" label="Connection state pagination" @change="changePage" />
    </div>
    <template #footer>
      <button class="button" type="button" @click="dialog?.close()">Close</button>
    </template>
  </ModalDialog>
</template>

<style scoped>
.connection-states { table-layout: fixed; }

.connection-states-head { background-color: var(--page); }
.connection-states-head th:first-child { width: 40%; }
.connection-state-account, .connection-state-status { overflow-wrap: anywhere; }
.connection-state-login { display: block; font-weight: 450; }
.connection-state-account .badge { margin-block-start: .25rem; }
.connection-state-label { display: none; }

@media (max-width: 580px) {
  .connection-states, .connection-states-body { display: block; }

  .connection-states-head {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }

  .connection-state-row {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: .45rem .7rem;
    padding-block: .8rem;
    border-bottom: 1px solid var(--border);
  }

  .connection-state-row > * { min-width: 0; padding: 0; border: 0; }
  .connection-state-account { grid-area: 1 / 1; }
  .connection-state-status { grid-area: 1 / 2; justify-self: end; }
  .connection-state-detail { display: flex; gap: .35rem; align-items: baseline; }
  .connection-state-label { display: inline; }
}
</style>
