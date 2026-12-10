<script setup lang="ts">
import type { AdminServiceAccount } from "../api/client";
import UiIcon from "../components/UiIcon.vue";
import AdminActions from "./AdminActions.vue";

defineProps<{ accounts: AdminServiceAccount[]; locked: boolean }>();
const emit = defineEmits<{
  statistics: [account: AdminServiceAccount];
  edit: [account: AdminServiceAccount];
  rotate: [account: AdminServiceAccount];
  suspension: [account: AdminServiceAccount];
  delete: [account: AdminServiceAccount];
}>();

/** Returns the display name used by service account table. */
function accountName(account: AdminServiceAccount) {
  return account.display_name || account.login;
}

/** Builds accessible initials for an account shown by service account table. */
function initials(account: AdminServiceAccount) {
  return accountName(account).trim().split(/\s+/).slice(0, 2)
    .map((part) => part.charAt(0)).join("").toUpperCase();
}

/** Formats an account timestamp for service account table. */
function dateLabel(value: string | null) {
  if (!value) return "Never";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(value));
}
</script>

<template>
  <table class="service-account-table" role="table" aria-label="Service accounts">
    <thead class="service-account-table-head" role="rowgroup">
      <tr role="row">
        <th scope="col" role="columnheader">Account</th>
        <th class="password-column" scope="col" role="columnheader">Password changed</th>
        <th class="status-column" scope="col" role="columnheader">Status</th>
        <th class="actions-column" scope="col" role="columnheader">Actions</th>
      </tr>
    </thead>
    <tbody class="service-account-table-body" role="rowgroup">
      <tr v-for="account in accounts" :key="account.id" class="service-account-row" role="row">
        <th class="account-column" scope="row" role="rowheader">
          <div class="service-account-identity">
            <span class="service-account-mark" aria-hidden="true">{{ initials(account) }}</span>
            <span class="service-account-name">
              {{ accountName(account) }}
              <span class="small service-account-login">{{ account.login }}</span>
            </span>
          </div>
        </th>
        <td class="password-column" role="cell">
          <span class="mobile-label small" aria-hidden="true">Password changed</span>
          {{ dateLabel(account.password_changed_at) }}
        </td>
        <td class="status-column" role="cell">
          <span class="badge" :class="{ 'badge-positive': !account.suspended }">
            {{ account.suspended ? "Suspended" : "Active" }}
          </span>
        </td>
        <td class="actions-column" role="cell">
          <AdminActions :label="`More actions for ${accountName(account)}`">
            <button type="button" @click="emit('statistics', account)">
              <UiIcon name="activity" />
              View statistics
            </button>
            <button type="button" :disabled="locked" @click="emit('edit', account)">
              <UiIcon name="edit" />
              Edit display name
            </button>
            <button type="button" :disabled="locked" @click="emit('rotate', account)">
              <UiIcon name="key" />
              Generate new password
            </button>
            <button type="button" :disabled="locked" @click="emit('suspension', account)">
              <UiIcon name="shield" />
              {{ account.suspended ? "Activate account" : "Suspend account" }}
            </button>
            <button
              class="admin-menu-danger"
              type="button"
              :disabled="locked"
              :aria-label="`Delete ${accountName(account)}`"
              @click="emit('delete', account)"
            >
              <UiIcon name="trash" />
              Delete service account
            </button>
          </AdminActions>
        </td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped>
.service-account-table { table-layout: fixed; }
.service-account-table-head { background-color: var(--page); border-top: 1px solid var(--border); }
.service-account-table th, .service-account-table td { padding: .65rem var(--service-accounts-padding); }
.service-account-table-head th { font-weight: 650; }
.service-account-table .password-column { width: 12rem; }
.service-account-table .status-column { width: 8rem; }
.service-account-table .actions-column { width: 7rem; text-align: end; }
.actions-column :deep(.admin-actions) { display: inline-block; vertical-align: middle; }
.service-account-identity { display: flex; align-items: center; min-width: 0; gap: .65rem; }
.service-account-mark {
  display: grid;
  flex: 0 0 2.3rem;
  height: 2.3rem;
  place-items: center;
  border-radius: .65rem;
  background-color: var(--soft);
  color: var(--green);
  font-size: .73rem;
  font-weight: 750;
}
.service-account-name { min-width: 0; overflow-wrap: anywhere; }
.service-account-login { display: block; font-weight: 450; }
.mobile-label { display: none; }

@media (max-width: 780px) {
  .service-account-table, .service-account-table-body { display: block; }
  .service-account-table-head {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
  .service-account-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas: "account actions" "password status";
    align-items: center;
    gap: .45rem .7rem;
    padding: .8rem var(--service-accounts-padding);
    border-top: 1px solid var(--border);
  }
  .service-account-table .service-account-row > * { width: auto; min-width: 0; padding: 0; border: 0; }
  .account-column { grid-area: account; }
  .password-column { grid-area: password; }
  .status-column { grid-area: status; }
  .actions-column { grid-area: actions; align-self: start; }
  .mobile-label { display: inline; margin-inline-end: .25rem; }
}
</style>
