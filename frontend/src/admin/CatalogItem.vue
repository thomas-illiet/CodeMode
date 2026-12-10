<script setup lang="ts">
import { computed, shallowRef } from "vue";
import { adminApi } from "../api/client";
import type { AdminUserConnector, CatalogDraft } from "../api/client";
import { useMutation } from "../api/useMutation";
import Feedback from "../components/Feedback.vue";
import UiIcon from "../components/UiIcon.vue";
import AdminActions from "./AdminActions.vue";

const props = defineProps<{ item: CatalogDraft | AdminUserConnector; locked: boolean }>();
const emit = defineEmits<{
  edit: [item: CatalogDraft];
  editUser: [item: AdminUserConnector, trigger: HTMLButtonElement];
  users: [item: CatalogDraft];
  delete: [item: CatalogDraft];
}>();
const sharedItem = computed(() => "revision" in props.item ? props.item : undefined);
const ownerLabel = computed(() => {
  if (!("owner_id" in props.item)) return;
  const { owner_name, owner_email, owner_id } = props.item;
  if (owner_name && owner_email && owner_name !== owner_email) return `${owner_name} (${owner_email})`;
  return owner_name || owner_email || owner_id;
});
const tested = shallowRef<{
  revision: number;
  result: Awaited<ReturnType<typeof adminApi.probeConnector>>;
}>();
const probe = computed(() => tested.value?.revision === sharedItem.value?.revision ? tested.value?.result : undefined);
const { pending, error, run } = useMutation();

/** Probes a shared connector and associates the result with its current revision. */
function testConnector() {
  if (!sharedItem.value) return;
  const { id, revision } = sharedItem.value;
  tested.value = undefined;
  void run(() => adminApi.probeConnector(id), (result) => { tested.value = { revision, result }; });
}

/** Requests editing for a user-owned connector with its focus-restoration trigger. */
function editUserConnector(event: MouseEvent) {
  if ("owner_id" in props.item && event.currentTarget instanceof HTMLButtonElement) {
    emit("editUser", props.item, event.currentTarget);
  }
}
</script>

<template>
  <li class="catalog-item">
    <div class="catalog-row">
      <div class="catalog-identity">
        <span class="catalog-mark" :data-icon="item.icon ?? 'link'"><UiIcon :name="item.icon ?? 'link'" /></span>
        <div class="catalog-copy">
          <h3>{{ item.label }}</h3>
          <p v-if="ownerLabel" class="catalog-owner">
            <UiIcon name="users" />
            <span>Owner · {{ ownerLabel }}</span>
          </p>
          <p v-if="item.description">{{ item.description }}</p>
          <div v-if="item.tags.length" class="tags">
            <span v-for="tag in item.tags" :key="tag" class="tag">{{ tag }}</span>
          </div>
        </div>
      </div>
      <span class="badge catalog-status" :class="{ 'badge-positive': item.enabled && !item.archived }">
        {{ item.archived ? "Archived" : item.enabled ? "Enabled" : "Disabled" }}
      </span>
      <div v-if="sharedItem" class="catalog-row-actions">
        <button class="button" type="button" :aria-label="`User connections for ${item.label}`" @click="emit('users', sharedItem)">
          <UiIcon name="users" />
          User connections
        </button>
        <AdminActions :label="`More actions for ${item.label}`">
          <button v-if="!item.archived" type="button" :disabled="locked" :aria-label="`Edit ${item.label}`" @click="emit('edit', sharedItem)">
            <UiIcon name="edit" /> Edit MCP
          </button>
          <button v-if="!item.archived" type="button" :disabled="pending || locked" :aria-label="`Test ${item.label}`" @click="testConnector">
            <UiIcon name="check" /> Test connection
          </button>
          <button class="admin-menu-danger" type="button" :disabled="locked" :aria-label="`Delete ${item.label}`" @click="emit('delete', sharedItem)">
            <UiIcon name="trash" /> Delete MCP
          </button>
        </AdminActions>
      </div>
      <div v-else-if="!item.archived" class="catalog-row-actions">
        <button class="button" type="button" :disabled="locked" :aria-label="`Edit ${item.label}`" @click="editUserConnector">
          <UiIcon name="edit" /> Edit MCP
        </button>
      </div>
    </div>
    <Feedback :error="error" />
    <p v-if="pending" class="catalog-probe small" role="status">Testing connection…</p>
    <div v-else-if="probe" class="catalog-probe stack compact">
      <p v-if="probe.status === 'ready'" role="status">Connection verified. {{ probe.tools.length }} approved {{ probe.tools.length === 1 ? "tool" : "tools" }} found.</p>
      <p v-else-if="probe.status === 'personal'" role="status">Users can test this connector with their own credentials.</p>
      <p v-else role="status">Code Mode could not reach the connector or verify its tools.</p>
      <ul v-if="probe.tools.length" class="catalog-probe-tools">
        <li v-for="name in probe.tools" :key="name"><code>{{ name }}</code></li>
      </ul>
    </div>
  </li>
</template>

<style scoped>
.catalog-item {
  display: grid;
  gap: .7rem;
  padding: .9rem var(--catalog-padding);
}

.catalog-item + .catalog-item { border-top: 1px solid var(--border); }

.catalog-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 6.25rem auto;
  align-items: start;
  gap: .55rem 1rem;
}

.catalog-identity {
  display: flex;
  align-items: flex-start;
  gap: .7rem;
  min-width: 0;
}

.catalog-mark {
  display: grid;
  flex: 0 0 2.45rem;
  height: 2.45rem;
  place-items: center;
  border-radius: .65rem;
  color: var(--green);
  background-color: var(--soft);
}

.catalog-copy {
  min-width: 0;
  display: grid;
  gap: .25rem;
  overflow-wrap: anywhere;
}

.catalog-copy p { font-size: .88rem; }
.catalog-copy .tags { margin-block-start: .08rem; }
.catalog-owner {
  display: flex;
  align-items: baseline;
  gap: .35rem;
  color: var(--muted);
}
.catalog-owner .ui-icon { flex: 0 0 auto; }
.catalog-status { align-self: start; justify-self: start; margin-top: .42rem; }

.catalog-row-actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: .3rem;
}

.catalog-row-actions .button { gap: .4rem; }

.catalog-probe {
  padding: .65rem .8rem;
  background-color: var(--page);
  border-radius: .55rem;
  font-size: .85rem;
}

.catalog-probe-tools {
  display: flex;
  flex-wrap: wrap;
  gap: .35rem .7rem;
  list-style: none;
  padding: 0;
  max-height: 7rem;
  overflow: auto;
  overflow-wrap: anywhere;
}

@media (max-width: 760px) {
  .catalog-row { grid-template-columns: minmax(0, 1fr) auto; gap: .65rem .45rem; }
  .catalog-row-actions { grid-column: 1 / -1; }
}
</style>
