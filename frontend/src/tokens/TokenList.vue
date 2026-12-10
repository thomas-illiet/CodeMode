<script setup lang="ts">
import { computed, nextTick, shallowRef, useTemplateRef } from "vue";
import type { Token } from "../api/client";
import { tokensApi } from "../api/client";
import { useMutation } from "../api/useMutation";
import DeleteConfirmation from "../components/DeleteConfirmation.vue";
import Feedback from "../components/Feedback.vue";
import UiIcon from "../components/UiIcon.vue";

const props = defineProps<{ items: Token[] }>();
const emit = defineEmits<{ changed: [message: string] }>();
const target = shallowRef<Token>();
const heading = useTemplateRef<HTMLHeadingElement>("heading");
let opener: HTMLElement | null = null;
const { pending, error, run } = useMutation();
const dateFormat = new Intl.DateTimeFormat("en-CA", { dateStyle: "medium", timeZone: "UTC" });
const rows = computed(() => props.items.map((token) => ({
  token,
  status: state(token),
  expires: dateFormat.format(new Date(token.expires_at)),
})));

/** Derives the visible lifecycle state for an MCP token. */
function state(token: Token) {
  if (token.revoked_at) return "Revoked";
  return Date.parse(token.expires_at) <= Date.now() ? "Expired" : "Active";
}

/** Opens revocation confirmation and remembers the initiating token button. */
function askToRevoke(token: Token, event: MouseEvent) {
  opener = event.currentTarget as HTMLElement;
  target.value = token;
  error.value = "";
}

/** Cancels revocation and restores focus to the token’s revoke button. */
function cancel() {
  target.value = undefined;
  opener?.focus();
  opener = null;
}

/** Revokes the selected token, closes confirmation, and reports success. */
function revoke() {
  const token = target.value;
  if (!token) return;
  void run(() => tokensApi.revoke(token.id), async () => {
    target.value = undefined;
    opener = null;
    emit("changed", "MCP token revoked.");
    await nextTick();
    heading.value?.focus();
  });
}
</script>

<template>
  <section class="panel token-list">
    <h2 ref="heading" tabindex="-1">Existing tokens</h2>
    <Feedback v-if="!target" :error="error" />
    <div v-if="items.length" class="table-wrap">
      <table class="token-table" role="table">
        <thead class="token-head" role="rowgroup">
          <tr role="row">
            <th class="token-name" scope="col" role="columnheader">Label</th>
            <th scope="col" role="columnheader">Expires (UTC)</th>
            <th scope="col" role="columnheader">Status</th>
            <th scope="col" role="columnheader">Action</th>
          </tr>
        </thead>
        <tbody class="token-rows" role="rowgroup">
          <tr v-for="row in rows" :key="row.token.id" class="token-row" role="row">
            <th class="token-name" scope="row" role="rowheader">{{ row.token.label }}</th>
            <td class="token-expires" role="cell"><span class="mobile-expires" aria-hidden="true">Expires </span>{{ row.expires }}</td>
            <td class="token-state" role="cell"><span class="badge" :class="{ 'badge-positive': row.status === 'Active' }">{{ row.status }}</span></td>
            <td class="token-action" role="cell">
              <button v-if="row.status === 'Active'" class="button button-danger" type="button" :disabled="pending" :aria-label="`Revoke ${row.token.label}`" @click="askToRevoke(row.token, $event)">Revoke</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-else class="token-empty">
      <UiIcon name="key" />
      <p>No tokens have been generated.</p>
    </div>
    <DeleteConfirmation v-if="target" :title="`Revoke ${target.label}?`"
                        description="Clients using this token will lose access immediately."
                        action="Revoke token" :pending="pending" :error="error" @close="cancel" @confirm="revoke" />
  </section>
</template>

<style scoped>
.token-list { min-width: 0; }
.token-name { width: 36%; overflow-wrap: anywhere; }
.token-expires { color: var(--muted); font-size: .83rem; }
.token-action { text-align: end; }
.token-head th:last-child { text-align: end; }
.token-action .button { min-height: 2rem; padding: .3rem .6rem; font-size: .8rem; }
.token-empty {
  display: flex;
  align-items: center;
  gap: .55rem;
  padding: .85rem;
  border: 1px dashed var(--border);
  border-radius: .6rem;
}
.token-empty svg { color: var(--green); }
.mobile-expires { display: none; }
@media (max-width: 570px) {
  .token-table, .token-rows { display: block; min-width: 0; }
  .token-head { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .token-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas: "label status" "expiry action";
    align-items: center;
    gap: .3rem .7rem;
    padding-block: .62rem;
    border-bottom: 1px solid var(--border);
  }
  .token-row:last-child { border-bottom: 0; }
  .token-row > * { padding: 0; border: 0; }
  .token-name { grid-area: label; width: auto; }
  .token-expires { grid-area: expiry; }
  .token-state { grid-area: status; justify-self: end; }
  .token-action { grid-area: action; justify-self: end; }
  .mobile-expires { display: inline; }
}
</style>
