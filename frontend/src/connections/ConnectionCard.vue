<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, shallowRef, useTemplateRef } from "vue";
import { RouterLink } from "vue-router";
import { connectionsApi, privateConnectorsApi } from "../api/client";
import type { Connector } from "../api/client";
import { useMutation } from "../api/useMutation";
import DeleteConfirmation from "../components/DeleteConfirmation.vue";
import Feedback from "../components/Feedback.vue";
import UiIcon from "../components/UiIcon.vue";
import { authenticationLabel } from "../credentials/credentialInput";
import CredentialDialog from "./CredentialDialog.vue";
import ManagedCredentialDialog from "./ManagedCredentialDialog.vue";

const props = defineProps<{ connector: Connector; selectedTag: string }>();
const emit = defineEmits<{
  changed: [notice: string];
  tag: [tag: string];
  manage: [action: "edit" | "delete"];
}>();
const personal = computed(() => props.connector.credential_mode === "personal");
const method = computed(() => props.connector.authentication_method);
const disconnected = computed(() => props.connector.status === "disconnected");
const reconnect = computed(() => props.connector.status === "reconnect");
const canManageCredentials = computed(() => personal.value && props.connector.globally_enabled);
const canEnable = computed(() => props.connector.globally_enabled && props.connector.status === "connected");
const ready = computed(() => canEnable.value && props.connector.enabled);
const hasPersonalConnection = computed(() => personal.value && !disconnected.value);
const hasMenu = computed(() => ready.value || hasPersonalConnection.value || props.connector.private_connector);
const canTestAnonymous = computed(() => props.connector.private_connector && !personal.value && props.connector.globally_enabled);
const tokenAction = computed(() => disconnected.value ? "Add token" : "Replace token");
const credentialAction = computed(() => method.value
  ? (disconnected.value || reconnect.value ? "Set up access" : "Manage credentials")
  : tokenAction.value);
const removeAction = computed(() => method.value ? "Remove credentials" : "Remove token");
const status = computed(() => {
  if (!props.connector.globally_enabled) return "Unavailable";
  if (reconnect.value) return method.value ? "New credentials required" : "New token required";
  if (disconnected.value) return "Not configured";
  return ready.value ? "Enabled" : "Disabled";
});
const mode = computed(() => {
  if (method.value) return `${authenticationLabel(method.value)} · ${personal.value ? "Personal" : "Shared"}`;
  if (personal.value) return "Personal token";
  if (props.connector.credential_mode === "configured") return "Managed token";
  return "No user authentication";
});
const mark = computed(() => {
  if (props.connector.icon) return props.connector.icon;
  if (personal.value) return "key";
  return props.connector.credential_mode === "anonymous" ? "plug" : "shield";
});
const needsCredentials = computed(() => canManageCredentials.value && (disconnected.value || reconnect.value));
const hasActions = computed(() => canEnable.value || needsCredentials.value || hasMenu.value);
const toolRoute = computed(() => ({ name: "tools", params: { connectorId: props.connector.id } }));
const heading = useTemplateRef<HTMLHeadingElement>("heading");
const menu = useTemplateRef<HTMLDetailsElement>("menu");
const more = useTemplateRef<HTMLElement>("more");
const dialogOpen = shallowRef(false);
const removing = shallowRef(false);
const { pending, error, notice, run } = useMutation();
let restoreFocus: HTMLElement | null = null;

/** Opens credential setup and records the element that should regain focus. */
function openCredentials(event: MouseEvent) {
  const opener = event.currentTarget as HTMLElement;
  restoreFocus = menu.value?.contains(opener) ? more.value : opener;
  if (menu.value) menu.value.open = false;
  dialogOpen.value = true;
}

/** Closes credential setup and restores focus to its opener. */
function closeCredentials() {
  dialogOpen.value = false;
  restoreFocus?.focus();
  restoreFocus = null;
}

/** Collapses the action menu after a click outside the card menu. */
function outside(event: MouseEvent) {
  if (menu.value?.open && event.target instanceof Node && !menu.value.contains(event.target)) menu.value.open = false;
}

/** Collapses the action menu on Escape and returns focus to its trigger. */
function escape(event: KeyboardEvent) {
  if (!menu.value?.open) return;
  event.stopPropagation();
  menu.value.open = false;
  more.value?.focus();
}

onMounted(() => document.addEventListener("click", outside));
onUnmounted(() => document.removeEventListener("click", outside));

/** Compares a connector tag with the active normalized tag filter. */
function sameTag(tag: string) {
  return props.selectedTag.normalize("NFC").toLocaleLowerCase() === tag.normalize("NFC").toLocaleLowerCase();
}

/** Changes connection availability, focuses its heading, and reports success. */
function setEnabled(enabled: boolean) {
  closeMenuFromAction();
  void run(
    () => connectionsApi.setEnabled(props.connector.id, enabled),
    () => {
      heading.value?.focus();
      emit("changed", enabled ? "Connection enabled." : "Connection disabled.");
    },
  );
}

/** Opens credential-removal confirmation after clearing prior errors. */
function confirmRemove() {
  closeMenuFromAction();
  error.value = "";
  removing.value = true;
}

/** Cancels credential removal and restores focus to the action menu trigger. */
function cancelRemove() {
  removing.value = false;
  more.value?.focus();
}

/** Removes saved access, closes confirmation, and focuses the connection heading. */
function removeCredentials() {
  void run(
    () => connectionsApi.remove(props.connector.id),
    async () => {
      removing.value = false;
      emit("changed", method.value ? "Connection credentials removed." : "Connection token removed.");
      await nextTick();
      heading.value?.focus();
    },
  );
}

/** Tests the appropriate shared or private endpoint and reports verification status. */
function testConnection() {
  closeMenuFromAction();
  void run(async () => canTestAnonymous.value
    ? (await privateConnectorsApi.test(props.connector.id)).status === "ready"
    : (await connectionsApi.test(props.connector.id)).ok, (ok) => {
    if (ok) notice.value = "Connection verified.";
    else error.value = "Code Mode could not verify the connection.";
  });
}

/** Closes the action menu and requests a private-connector management action. */
function manage(action: "edit" | "delete") {
  closeMenuFromAction();
  emit("manage", action);
}

/** Collapses an open action menu and restores focus to its trigger. */
function closeMenuFromAction() {
  if (!menu.value?.open) return;
  menu.value.open = false;
  more.value?.focus();
}
</script>

<template>
  <article class="panel connection-card" :aria-labelledby="`connector-${connector.id}`">
    <header class="connection-header">
      <span class="connection-icon" :data-icon="mark"><UiIcon :name="mark" /></span>
      <div class="connection-title">
        <h2 :id="`connector-${connector.id}`" ref="heading" tabindex="-1">{{ connector.label }}</h2>
        <p>{{ mode }}</p>
      </div>
      <div class="connection-badges">
        <span class="badge connection-status" :class="{ 'badge-positive': ready, 'needs-credentials': needsCredentials }">
          <span class="status-dot" aria-hidden="true"></span>{{ status }}
        </span>
        <span v-if="connector.private_connector" class="badge private-badge"><UiIcon name="lock" /> Private</span>
      </div>
    </header>
    <div class="connection-description">
      <p v-if="connector.description">{{ connector.description }}</p>
      <p v-if="!connector.globally_enabled" class="small">{{ connector.private_connector ? "This endpoint is unavailable." : "Your organization has disabled this service." }}</p>
      <div v-if="connector.tags.length" class="tags" :aria-label="`Tags for ${connector.label}`">
        <button v-for="tag in connector.tags" :key="tag" type="button" class="tag" :aria-pressed="sameTag(tag)" @click="emit('tag', sameTag(tag) ? '' : tag)">{{ tag }}</button>
      </div>
    </div>
    <Feedback :error="removing ? undefined : error" :notice="notice" />
    <footer v-if="hasActions || (!connector.private_connector && connector.active_count !== null)" class="connection-footer">
      <p v-if="!connector.private_connector && connector.active_count !== null" class="small connection-users"><UiIcon name="users" /> {{ connector.active_count }} active {{ connector.active_count === 1 ? "user" : "users" }}</p>
      <div v-if="hasActions" class="actions connection-actions">
        <RouterLink v-if="ready" class="button" :to="toolRoute">Explore tools <UiIcon name="arrow-right" /></RouterLink>
        <button v-else-if="needsCredentials" class="button button-primary" type="button" @click="openCredentials"><UiIcon name="key" /> {{ credentialAction }}</button>
        <button v-else-if="canEnable" class="button button-primary" type="button" :disabled="pending" @click="setEnabled(true)"><UiIcon name="check" /> Enable</button>
        <details v-if="hasMenu" ref="menu" class="action-menu" name="connection-actions" @keydown.esc.prevent="escape">
          <summary ref="more" class="button button-icon" :aria-label="`More actions for ${connector.label}`"><UiIcon name="more" /></summary>
          <div class="action-menu-panel connection-menu">
            <button v-if="canManageCredentials && !reconnect" type="button" :disabled="pending" @click="openCredentials">{{ credentialAction }}</button>
            <button v-if="(personal && ready) || canTestAnonymous" type="button" :disabled="pending" @click="testConnection">Test connection</button>
            <button v-if="ready" type="button" :disabled="pending" @click="setEnabled(false)">Disable connection</button>
            <button v-if="hasPersonalConnection" class="danger-text" type="button" :disabled="pending" @click="confirmRemove">{{ canManageCredentials ? removeAction : "Remove my access" }}</button>
            <template v-if="connector.private_connector">
              <button type="button" :disabled="pending" @click="manage('edit')">Edit private MCP</button>
              <button class="danger-text" type="button" :disabled="pending" @click="manage('delete')">Delete private MCP</button>
            </template>
          </div>
        </details>
      </div>
    </footer>
    <ManagedCredentialDialog
      v-if="canManageCredentials && method && dialogOpen"
      :connector-id="connector.id"
      :label="connector.label"
      :method="method"
      :action="credentialAction"
      @close="closeCredentials"
      @saved="emit('changed', 'Connection credentials saved.')"
    />
    <CredentialDialog
      v-if="canManageCredentials && !method"
      :connector-id="connector.id"
      :label="connector.label"
      :action="tokenAction"
      :open="dialogOpen"
      @close="closeCredentials"
      @saved="emit('changed', 'Connection token saved.')"
    />
    <DeleteConfirmation
      v-if="removing"
      :title="`${removeAction} for ${connector.label}?`"
      :description="method ? 'Your saved credentials and connection for this MCP will be cleared.' : 'Your saved token and connection for this MCP will be cleared.'"
      :action="removeAction"
      :pending="pending"
      :error="error"
      @close="cancelRemove"
      @confirm="removeCredentials"
    />
  </article>
</template>

<style scoped>
.connection-card {
  display: flex;
  min-height: 12.5rem;
  flex-direction: column;
  gap: .85rem;
  padding: clamp(.95rem, 2.2vw, 1.25rem);
}
.connection-header { display: grid; grid-template-columns: auto minmax(0, 1fr); align-items: center; gap: .62rem .75rem; }
.connection-icon {
  display: grid;
  place-items: center;
  width: 2.6rem;
  aspect-ratio: 1;
  border-radius: .75rem;
  color: var(--green);
  background: var(--feature-fill, var(--soft));
}
.connection-icon svg { width: 1.25rem; height: 1.25rem; }
.connection-title h2 { font-size: 1.12rem; overflow-wrap: anywhere; }
.connection-title p { margin-block-start: .13rem; font-size: .79rem; }
.connection-badges { grid-column: 2; display: flex; flex-wrap: wrap; gap: .35rem; }
.connection-status, .private-badge { align-items: center; gap: .38rem; }
.private-badge { color: var(--green); background: var(--soft); }
.status-dot { flex: none; width: .32rem; aspect-ratio: 1; background: currentColor; border-radius: 50%; }
.connection-status.needs-credentials { color: #775020; background: #faefd9; }
.connection-description { display: grid; gap: .58rem; min-width: 0; overflow-wrap: anywhere; }
.connection-description > p:first-child { font-size: .9rem; }
.connection-footer {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(1.25rem, auto) minmax(2.28rem, auto);
  align-items: center;
  gap: .6rem;
  margin-block-start: auto;
  padding-block-start: .7rem;
  border-top: 1px solid var(--border);
}
.connection-users { grid-row: 1; display: flex; align-items: center; gap: .3rem; }
.connection-actions { grid-row: 2; justify-self: end; justify-content: flex-end; }
.connection-actions .button { min-height: 2.28rem; font-size: .8rem; }
.connection-actions .button-icon { min-width: 2.28rem; padding: 0; }
.connection-menu { inset-inline: auto 0; }
</style>
