<script setup lang="ts">
import type { AdminUser } from "../api/client";
import UiIcon from "../components/UiIcon.vue";
import AdminActions from "./AdminActions.vue";

defineProps<{ accounts: AdminUser[]; ownId?: string; locked: boolean }>();
const emit = defineEmits<{
  statistics: [account: AdminUser];
  role: [account: AdminUser];
  delete: [account: AdminUser];
}>();

/** Returns the display name used by admin user table. */
function accountName(account: AdminUser) {
  return account.display_name || account.email || account.id;
}

/** Builds accessible initials for an account shown by admin user table. */
function initials(account: AdminUser) {
  return accountName(account).trim().split(/\s+/).slice(0, 2).map((part) => part.charAt(0)).join("").toUpperCase();
}
</script>

<template>
  <table class="user-table" role="table" aria-label="User accounts">
    <thead class="user-table-head" role="rowgroup">
      <tr role="row">
        <th scope="col" role="columnheader">Account</th>
        <th class="user-table-role" scope="col" role="columnheader">Role</th>
        <th class="user-table-status" scope="col" role="columnheader">Status</th>
        <th class="user-table-actions" scope="col" role="columnheader">Actions</th>
      </tr>
    </thead>
    <tbody class="user-table-body" role="rowgroup">
      <tr v-for="account in accounts" :key="account.id" class="user-table-row" role="row">
        <th class="user-table-account" scope="row" role="rowheader">
          <div class="user-identity">
            <span class="user-mark" aria-hidden="true">{{ initials(account) }}</span>
            <span class="user-name">
              {{ accountName(account) }}
              <span v-if="account.display_name && account.email" class="small account-email">{{ account.email }}</span>
            </span>
          </div>
        </th>
        <td class="user-table-role" role="cell">
          <span class="user-role" :class="{ 'user-role-admin': account.role === 'admin' }">
            <UiIcon v-if="account.role === 'admin'" name="shield" />
            {{ account.role === 'admin' ? "Administrator" : "User" }}
          </span>
        </td>
        <td class="user-table-status" role="cell">
          <span class="badge" :class="{ 'badge-positive': !account.suspended }">{{ account.suspended ? "Suspended" : "Active" }}</span>
        </td>
        <td class="user-table-actions" role="cell">
          <div class="user-account-actions">
            <span v-if="account.id === ownId" class="small">Your account</span>
            <AdminActions :label="`More actions for ${accountName(account)}`">
              <button type="button" @click="emit('statistics', account)">
                <UiIcon name="activity" />
                View statistics
              </button>
              <template v-if="account.id !== ownId">
                <button type="button" :disabled="locked" @click="emit('role', account)">
                  <UiIcon name="shield" />
                  {{ account.role === 'admin' ? "Remove admin role" : "Make administrator" }}
                </button>
                <button class="admin-menu-danger" type="button" :disabled="locked" :aria-label="`Delete ${accountName(account)}`" @click="emit('delete', account)">
                  <UiIcon name="trash" />
                  Delete user
                </button>
              </template>
            </AdminActions>
          </div>
        </td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped>
.user-table { table-layout: fixed; }

.user-table-head {
  background-color: var(--page);
  border-top: 1px solid var(--border);
}

.user-table th, .user-table td { padding: .65rem var(--users-padding); }
.user-table-head th { font-weight: 650; }
.user-table .user-table-role { width: 10rem; }
.user-table .user-table-status { width: 8rem; }
.user-table .user-table-actions { width: 10rem; text-align: end; }

.user-table-actions :deep(.admin-actions) {
  display: inline-block;
  vertical-align: middle;
}

.user-account-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: .55rem;
}

.user-identity {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: .65rem;
}

.user-mark {
  display: grid;
  flex: 0 0 2.3rem;
  height: 2.3rem;
  place-items: center;
  border-radius: 50%;
  background-color: var(--soft);
  color: var(--green);
  font-size: .73rem;
  font-weight: 750;
}

.user-name { min-width: 0; overflow-wrap: anywhere; }
.user-name .account-email { font-weight: 450; }

.user-role {
  display: inline-flex;
  align-items: center;
  gap: .3rem;
  color: var(--muted);
  font-size: .86rem;
}

.user-role-admin { color: var(--green); font-weight: 650; }
.user-role .ui-icon { width: .9rem; height: .9rem; }

@media (max-width: 780px) {
  .user-table, .user-table-body { display: block; }

  .user-table-head {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }

  .user-table-row {
    display: grid;
    grid-template-columns: minmax(0, auto) minmax(0, 1fr) auto;
    grid-template-areas: "account account actions" "role status actions";
    align-items: center;
    gap: .4rem .65rem;
    padding: .8rem var(--users-padding);
    border-top: 1px solid var(--border);
  }

  .user-table .user-table-row > * { width: auto; min-width: 0; padding: 0; border: 0; }
  .user-table-account { grid-area: account; }
  .user-table-role { grid-area: role; }
  .user-table-status { grid-area: status; }
  .user-table-actions { grid-area: actions; align-self: start; }
}
</style>
