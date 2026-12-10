<script setup lang="ts">
import { nextTick, onMounted, shallowRef, useTemplateRef } from "vue";
import { adminApi } from "../api/client";
import type { AdminUser } from "../api/client";
import { useResource } from "../api/useResource";
import { useMutation } from "../api/useMutation";
import { useSession } from "../api/session";
import DeleteConfirmation from "../components/DeleteConfirmation.vue";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import Pagination from "../components/Pagination.vue";
import AdminSearch from "./AdminSearch.vue";
import AdminUserTable from "./AdminUserTable.vue";
import UserStatisticsDialog from "./UserStatisticsDialog.vue";

const { user } = useSession();
const draft = shallowRef("");
const query = shallowRef("");
const page = shallowRef(1);
const { data, error, loading, refresh } = useResource((signal) => adminApi.users(query.value, page.value, signal));
const { pending, error: actionError, notice, run } = useMutation();
const { pending: deleting, error: deleteError, run: runDelete } = useMutation();
const deleteTarget = shallowRef<AdminUser>();
const statisticsTarget = shallowRef<AdminUser>();
const searchInput = useTemplateRef("search");
onMounted(() => { void refresh(); });

/** Applies a new user query and reloads the first result page. */
function search(term: string) {
  if (query.value === term) return;
  query.value = term;
  changePage(1);
}

/** Selects and loads the requested user-directory page. */
function changePage(next: number) {
  page.value = next;
  void refresh();
}

/** Toggles administrator access and reloads the user directory. */
function changeRole(account: AdminUser) {
  const role = account.role === "admin" ? "user" : "admin";
  void run(
    () => adminApi.setRole(account.id, role),
    () => refresh(),
    role === "admin" ? "Administrator role granted." : "Administrator role removed.",
  );
}

/** Returns the display name used by admin users. */
function name(account: AdminUser) {
  return account.display_name || account.email || account.id;
}

/** Selects a user for deletion after clearing prior delete errors. */
function confirmDelete(account: AdminUser) {
  deleteError.value = "";
  deleteTarget.value = account;
}

/** Deletes the selected user, restores search focus, and reconciles pagination. */
function removeUser() {
  const account = deleteTarget.value;
  if (!account) return;
  void runDelete(() => adminApi.deleteUser(account.id), async () => {
    if (data.value) data.value = { ...data.value, items: data.value.items.filter((entry) => entry.id !== account.id) };
    deleteTarget.value = undefined;
    await nextTick();
    searchInput.value?.focus();
    notice.value = "User deleted.";
    await refresh();
    if (data.value && !loading.value) page.value = data.value.page;
  });
}
</script>

<template>
  <section class="panel admin-users">
    <header class="user-directory-header">
      <h2 class="user-directory-title">Users</h2>
    </header>
    <div v-if="actionError || error || notice" class="user-directory-feedback">
      <Feedback :error="actionError || error" :notice="notice" />
      <button v-if="error" class="button" type="button" @click="refresh()">Retry</button>
    </div>
    <div class="user-directory-filters">
      <AdminSearch ref="search" v-model="draft" class="user-directory-search" label="Search accounts" @search="search" />
      <LoadingStatus v-if="loading" class="user-directory-count" label="Loading accounts…" />
      <p v-else-if="data" class="small user-directory-count" role="status">
        {{ data.total }} {{ data.total === 1 ? "account" : "accounts" }}
      </p>
    </div>
    <div :aria-busy="loading">
      <AdminUserTable
        v-if="data?.items.length"
        :accounts="data.items"
        :own-id="user?.id"
        :locked="pending || deleting"
        @statistics="statisticsTarget = $event"
        @role="changeRole"
        @delete="confirmDelete"
      />
      <p v-else-if="data && !loading" class="user-directory-empty">
        {{ query ? "No accounts match your search." : "No users have signed in yet." }}
      </p>
      <Pagination v-if="data && data.page_count > 1" class="user-directory-pagination" :page="data.page" :pages="data.page_count" label="Account pagination" @change="changePage" />
    </div>
    <DeleteConfirmation
      v-if="deleteTarget"
      :title="`Delete ${name(deleteTarget)}?`"
      description="This removes the user’s connections and revokes their MCP tokens."
      action="Delete user"
      :pending="deleting"
      :error="deleteError"
      @confirm="removeUser"
      @close="deleteTarget = undefined"
    />
    <UserStatisticsDialog
      v-if="statisticsTarget"
      :key="statisticsTarget.id"
      :principal-id="statisticsTarget.id"
      :label="name(statisticsTarget)"
      @close="statisticsTarget = undefined"
    />
  </section>
</template>

<style scoped>
.admin-users {
  --users-padding: clamp(1rem, 3.2vw, 1.45rem);
  gap: 0;
  padding: 0;
}

.user-directory-header, .user-directory-feedback, .user-directory-pagination {
  padding: .9rem var(--users-padding);
}

.user-directory-title {
  display: flex;
  align-items: center;
  min-block-size: 2.6rem;
}

.user-directory-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: .65rem;
  padding: .85rem var(--users-padding);
  border-block: 1px solid var(--border);
}

.user-directory-search {
  --admin-search-width: 100%;
  flex: 1 1 10rem;
}

.user-directory-count { margin-inline-start: auto; text-align: end; }
.user-directory-feedback { display: grid; gap: .65rem; }
.user-directory-empty { padding: 1.45rem var(--users-padding); }
.user-directory-pagination { border-top: 1px solid var(--border); }

@media (max-width: 680px) {
  .user-directory-title { min-block-size: 2.75rem; }
}
@media (max-width: 660px) {
  .user-directory-search { flex-basis: 100%; }
}
</style>
