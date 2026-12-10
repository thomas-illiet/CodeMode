<script setup lang="ts">
import { computed, nextTick, shallowRef, useTemplateRef, watch } from "vue";
import { adminApi } from "../api/client";
import type { AdminUserConnector, CatalogDraft } from "../api/client";
import { useMutation } from "../api/useMutation";
import { useResource } from "../api/useResource";
import DeleteConfirmation from "../components/DeleteConfirmation.vue";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import UiIcon from "../components/UiIcon.vue";
import CatalogEditor from "../catalog/CatalogEditor.vue";
import CatalogFilters from "./CatalogFilters.vue";
import CatalogItem from "./CatalogItem.vue";
import ConnectorUsers from "./ConnectorUsers.vue";
import UserCatalogEditor from "./UserCatalogEditor.vue";

type Modal =
  | { type: "editor"; item?: CatalogDraft }
  | { type: "users" | "delete"; item: CatalogDraft }
  | { type: "user-editor"; item: AdminUserConnector; trigger: HTMLButtonElement };
const modal = shallowRef<Modal>();
const ownership = shallowRef<"shared" | "user">("shared");
const { data, error, loading, refresh } = useResource(async (signal) => ownership.value === "user"
  ? adminApi.userCatalog(signal)
  : adminApi.catalog(signal));
const { pending, error: deleteError, notice, run } = useMutation();
const title = useTemplateRef<HTMLHeadingElement>("title");
const query = shallowRef("");
const status = shallowRef("");
const sharedCatalog = computed(() => data.value && "profiles" in data.value ? data.value : undefined);
const items = computed(() => data.value?.items ?? []);
const matches = computed(() => {
  const search = query.value.trim().toLocaleLowerCase();
  return items.value.filter((item) => {
    const itemStatus = item.archived ? "archived" : item.enabled ? "enabled" : "disabled";
    if (status.value && itemStatus !== status.value) return false;
    if (!search) return true;
    const fields = [item.label, item.id, item.description, ...item.tags];
    if ("owner_id" in item) fields.push(item.owner_id, item.owner_name ?? "", item.owner_email ?? "");
    return fields.some((value) => value.toLocaleLowerCase().includes(search));
  });
});
watch(ownership, () => {
  notice.value = "";
  void refresh(true);
}, { immediate: true });

/** Clears the catalog text and status filters. */
function clearFilters() {
  query.value = "";
  status.value = "";
}

/** Handles a saved MCP by clearing hidden filters, notifying, and reloading. */
function saved(message: string) {
  if (modal.value?.type === "editor" && !modal.value.item) clearFilters();
  notice.value = message;
  void refresh();
}

/** Selects a shared MCP and opens its deletion confirmation. */
function confirmDelete(item: CatalogDraft) {
  deleteError.value = "";
  modal.value = { type: "delete", item };
}

/** Opens a user-owned MCP editor and remembers its trigger for focus restoration. */
function openUserEditor(item: AdminUserConnector, trigger: HTMLButtonElement) {
  modal.value = { type: "user-editor", item, trigger };
}

/** Closes the user-owned editor and restores focus to its trigger or heading. */
async function closeUserEditor() {
  if (modal.value?.type !== "user-editor") return;
  const { trigger } = modal.value;
  modal.value = undefined;
  await nextTick();
  if (trigger.isConnected) trigger.focus();
  else title.value?.focus();
}

/** Deletes the selected shared MCP, updates local rows, and restores heading focus. */
function removeMcp() {
  if (modal.value?.type !== "delete") return;
  const { item } = modal.value;
  void run(() => adminApi.deleteConnector(item.id, item.revision), async () => {
    const catalog = sharedCatalog.value;
    if (catalog) data.value = { ...catalog, items: catalog.items.filter((entry) => entry.id !== item.id) };
    modal.value = undefined;
    await nextTick();
    title.value?.focus();
    await refresh();
  }, "MCP deleted.");
}
</script>

<template>
  <section class="panel admin-catalog">
    <header class="section-row catalog-header">
      <h2 ref="title" tabindex="-1">MCP catalog</h2>
      <button v-if="ownership === 'shared'" class="button button-primary" type="button" :disabled="!sharedCatalog || pending" @click="modal = { type: 'editor' }">
        <UiIcon name="plus" />
        Add MCP
      </button>
    </header>
    <div v-if="error || notice || loading" class="catalog-feedback">
      <Feedback :error="error" :notice="notice" />
      <LoadingStatus v-if="loading" label="Loading the catalog…" />
      <button v-if="error" class="button" type="button" @click="refresh()">Retry</button>
    </div>
    <CatalogFilters
      v-model:query="query"
      v-model:status="status"
      v-model:ownership="ownership"
      :matches="matches.length"
      :total="data?.items.length"
    />
    <p v-if="data && !items.length" class="catalog-empty">
      {{ ownership === "user" ? "No user MCPs have been added." : "The MCP catalog is empty." }}
    </p>
    <div v-else-if="data && !matches.length" class="catalog-empty">
      <p>No MCPs match your filters.</p>
      <button class="button" type="button" @click="clearFilters">Clear filters</button>
    </div>
    <ul v-else-if="data" class="catalog-list" aria-label="MCPs" :aria-busy="loading">
      <CatalogItem
        v-for="item in matches"
        :key="item.id"
        :item="item"
        :locked="pending"
        @edit="(draft) => modal = { type: 'editor', item: draft }"
        @edit-user="openUserEditor"
        @users="(draft) => modal = { type: 'users', item: draft }"
        @delete="confirmDelete"
      />
    </ul>
    <CatalogEditor v-if="modal?.type === 'editor' && sharedCatalog" :draft="modal.item" :profiles="sharedCatalog.profiles" @close="modal = undefined" @saved="saved" />
    <UserCatalogEditor
      v-else-if="modal?.type === 'user-editor'"
      :connector-id="modal.item.id"
      :label="modal.item.label"
      @close="closeUserEditor"
      @saved="saved"
    />
    <ConnectorUsers v-else-if="modal?.type === 'users'" :connector-id="modal.item.id" :label="modal.item.label" @close="modal = undefined" />
    <DeleteConfirmation
      v-else-if="modal?.type === 'delete'"
      :title="`Delete ${modal.item.label}?`"
      description="This permanently removes the MCP, saved credentials, and its users’ connections."
      action="Delete MCP"
      :pending="pending"
      :error="deleteError"
      @confirm="removeMcp"
      @close="modal = undefined"
    />
  </section>
</template>

<style scoped>
.admin-catalog {
  --catalog-padding: clamp(1rem, 3.2vw, 1.45rem);
  gap: 0;
  padding: 0;
}

.catalog-header { padding: .9rem var(--catalog-padding); }

.catalog-feedback, .catalog-empty {
  display: grid;
  gap: .65rem;
  padding: .9rem var(--catalog-padding);
}

.catalog-empty { padding-block: 1.45rem; }

.catalog-list {
  padding: 0;
  list-style: none;
}
</style>
