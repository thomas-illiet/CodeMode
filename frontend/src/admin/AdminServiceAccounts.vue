<script setup lang="ts">
import { computed, nextTick, onMounted, shallowRef, useTemplateRef } from "vue";
import { serviceAccountsApi } from "../api/client";
import type { AdminServiceAccount, IssuedServiceAccount } from "../api/client";
import { useMutation } from "../api/useMutation";
import { useResource } from "../api/useResource";
import DeleteConfirmation from "../components/DeleteConfirmation.vue";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import Pagination from "../components/Pagination.vue";
import UiIcon from "../components/UiIcon.vue";
import AdminSearch from "./AdminSearch.vue";
import ServiceAccountCreateDialog from "./ServiceAccountCreateDialog.vue";
import ServiceAccountEditDialog from "./ServiceAccountEditDialog.vue";
import ServiceAccountPasswordDialog from "./ServiceAccountPasswordDialog.vue";
import ServiceAccountSecretDialog from "./ServiceAccountSecretDialog.vue";
import ServiceAccountStatisticsDialog from "./ServiceAccountStatisticsDialog.vue";
import ServiceAccountTable from "./ServiceAccountTable.vue";

const draft = shallowRef("");
const query = shallowRef("");
const page = shallowRef(1);
const notice = shallowRef("");
const showCreate = shallowRef(false);
const editTarget = shallowRef<AdminServiceAccount>();
const passwordTarget = shallowRef<AdminServiceAccount>();
const deleteTarget = shallowRef<AdminServiceAccount>();
const statisticsTarget = shallowRef<AdminServiceAccount>();
const issued = shallowRef<IssuedServiceAccount>();
const issuedAfterRotation = shallowRef(false);
const createButton = useTemplateRef<HTMLButtonElement>("create-button");
const searchInput = useTemplateRef<InstanceType<typeof AdminSearch>>("search");

const { data, error, loading, refresh } = useResource(
  (signal) => serviceAccountsApi.list(query.value, page.value, signal),
);
const { pending: editing, error: editError, run: runEdit } = useMutation();
const { pending: rotating, error: passwordError, run: runPassword } = useMutation();
const { pending: changingStatus, error: statusError, run: runStatus } = useMutation();
const { pending: deleting, error: deleteError, run: runDelete } = useMutation();
const locked = computed(() => editing.value || rotating.value || changingStatus.value || deleting.value);
const actionError = computed(() => statusError.value);

onMounted(() => { void refresh(); });

/** Returns the display name used by admin service accounts. */
function name(account: AdminServiceAccount) {
  return account.display_name || account.login;
}

/** Applies a new service-account query and reloads the first result page. */
function search(term: string) {
  if (query.value === term) return;
  query.value = term;
  changePage(1);
}

/** Selects and loads the requested service-account page. */
function changePage(next: number) {
  page.value = next;
  void refresh();
}

/** Makes the create button the native dialog’s focus return target. */
function openCreate() {
  createButton.value?.focus();
  showCreate.value = true;
}

/** Shows the newly issued password once and reloads the directory. */
function created(value: IssuedServiceAccount) {
  notice.value = "Service account created.";
  issuedAfterRotation.value = false;
  issued.value = value;
  void refresh();
}

/** Clears the issued password and its rotation context from memory. */
function closeSecret() {
  issued.value = undefined;
  issuedAfterRotation.value = false;
}

/** Opens display-name editing for an account after clearing prior errors. */
function openEdit(account: AdminServiceAccount) {
  editError.value = "";
  editTarget.value = account;
}

/** Saves the selected account’s display name and reloads the directory. */
function saveDisplayName(displayName: string) {
  const account = editTarget.value;
  if (!account) return;
  void runEdit(() => serviceAccountsApi.update(account.id, displayName), async () => {
    editTarget.value = undefined;
    notice.value = "Service account updated.";
    await refresh();
  });
}

/** Opens password rotation for an account after clearing prior errors. */
function openPassword(account: AdminServiceAccount) {
  passwordError.value = "";
  passwordTarget.value = account;
}

/** Rotates the selected password and exposes the replacement once. */
function replacePassword() {
  const account = passwordTarget.value;
  if (!account) return;
  void runPassword(() => serviceAccountsApi.rotatePassword(account.id), async (value) => {
    passwordTarget.value = undefined;
    issuedAfterRotation.value = true;
    issued.value = value;
    notice.value = "Password replaced. Existing sessions and MCP tokens remain active.";
    await refresh();
  });
}

/** Toggles account suspension and reloads the directory with a status notice. */
function changeSuspension(account: AdminServiceAccount) {
  const suspended = !account.suspended;
  void runStatus(() => serviceAccountsApi.setSuspended(account.id, suspended), async () => {
    notice.value = suspended ? "Service account suspended." : "Service account activated.";
    await refresh();
  });
}

/** Selects a service account for deletion after clearing prior delete errors. */
function confirmDelete(account: AdminServiceAccount) {
  deleteError.value = "";
  deleteTarget.value = account;
}

/** Deletes the selected account, restores search focus, and reconciles pagination. */
function removeAccount() {
  const account = deleteTarget.value;
  if (!account) return;
  void runDelete(() => serviceAccountsApi.delete(account.id), async () => {
    if (data.value) {
      data.value = { ...data.value, items: data.value.items.filter((entry) => entry.id !== account.id) };
    }
    deleteTarget.value = undefined;
    notice.value = "Service account deleted.";
    await nextTick();
    searchInput.value?.focus();
    await refresh();
    if (data.value && !loading.value) page.value = data.value.page;
  });
}
</script>

<template>
  <section class="panel service-accounts-directory">
    <header class="service-accounts-header">
      <h2 class="service-accounts-title">Service accounts</h2>
      <button ref="create-button" class="button button-primary service-accounts-create" type="button" aria-haspopup="dialog" @click="openCreate">
        <UiIcon name="plus" />
        Create service account
      </button>
    </header>
    <div v-if="actionError || error || notice" class="service-accounts-feedback">
      <Feedback :error="actionError || error" :notice="notice" />
      <button v-if="error" class="button" type="button" @click="refresh()">Retry</button>
    </div>
    <div class="service-accounts-filters">
      <AdminSearch ref="search" v-model="draft" class="service-accounts-search" label="Search service accounts" placeholder="Name or login" @search="search" />
      <LoadingStatus v-if="loading" class="service-accounts-count" label="Loading service accounts…" />
      <p v-else-if="data" class="small service-accounts-count" role="status">
        {{ data.total }} {{ data.total === 1 ? "account" : "accounts" }}
      </p>
    </div>
    <div :aria-busy="loading">
      <ServiceAccountTable
        v-if="data?.items.length"
        :accounts="data.items"
        :locked="locked"
        @statistics="statisticsTarget = $event"
        @edit="openEdit"
        @rotate="openPassword"
        @suspension="changeSuspension"
        @delete="confirmDelete"
      />
      <p v-else-if="data && !loading" class="service-accounts-empty">
        {{ query ? "No service accounts match your search." : "No service accounts have been created yet." }}
      </p>
      <Pagination
        v-if="data && data.page_count > 1"
        class="service-accounts-pagination"
        :page="data.page"
        :pages="data.page_count"
        label="Service account pagination"
        @change="changePage"
      />
    </div>
  </section>

  <ServiceAccountCreateDialog v-if="showCreate" @created="created" @close="showCreate = false" />
  <ServiceAccountSecretDialog
    v-if="issued"
    :issued="issued"
    :rotated="issuedAfterRotation"
    @close="closeSecret"
  />
  <ServiceAccountEditDialog
    v-if="editTarget"
    :key="editTarget.id"
    :account="editTarget"
    :pending="editing"
    :error="editError"
    @save="saveDisplayName"
    @close="editTarget = undefined"
  />
  <ServiceAccountPasswordDialog
    v-if="passwordTarget"
    :account="passwordTarget"
    :pending="rotating"
    :error="passwordError"
    @confirm="replacePassword"
    @close="passwordTarget = undefined"
  />
  <DeleteConfirmation
    v-if="deleteTarget"
    :title="`Delete ${name(deleteTarget)}?`"
    description="This removes the service account, its sessions, MCP tokens, and connections."
    action="Delete service account"
    :pending="deleting"
    :error="deleteError"
    @confirm="removeAccount"
    @close="deleteTarget = undefined"
  />
  <ServiceAccountStatisticsDialog
    v-if="statisticsTarget"
    :key="statisticsTarget.id"
    :account="statisticsTarget"
    @close="statisticsTarget = undefined"
  />
</template>

<style scoped>
.service-accounts-directory {
  --service-accounts-padding: clamp(1rem, 3.2vw, 1.45rem);
  gap: 0;
  padding: 0;
}
.service-accounts-header, .service-accounts-feedback, .service-accounts-pagination {
  padding: .9rem var(--service-accounts-padding);
}
.service-accounts-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: .65rem;
}
.service-accounts-title { overflow-wrap: anywhere; }
.service-accounts-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: .65rem;
  padding: .85rem var(--service-accounts-padding);
  border-block: 1px solid var(--border);
}
.service-accounts-search {
  --admin-search-width: 100%;
  flex: 1 1 10rem;
}
.service-accounts-count { margin-inline-start: auto; text-align: end; }
.service-accounts-feedback { display: grid; gap: .65rem; }
.service-accounts-empty { padding: 1.45rem var(--service-accounts-padding); }
.service-accounts-pagination { border-top: 1px solid var(--border); }

@media (max-width: 660px) {
  .service-accounts-search { flex-basis: 100%; }
}
@media (max-width: 400px) {
  .service-accounts-create { max-inline-size: 10rem; }
}
</style>
