<script setup lang="ts">
import { computed, nextTick, reactive, shallowRef, useId, useTemplateRef, watch } from "vue";
import { adminApi, catalogEndpointErrorField, failureMessage, isCatalogAccessResetRequired, privateConnectorsApi } from "../api/client";
import type { CatalogCreate, CatalogDraft, CatalogProfile } from "../api/client";
import { useMutation } from "../api/useMutation";
import Feedback from "../components/Feedback.vue";
import ModalDialog from "../components/ModalDialog.vue";
import SetupSteps from "../components/SetupSteps.vue";
import CredentialFields from "../credentials/CredentialFields.vue";
import { serializeCredentials } from "../credentials/credentialInput";
import AllowlistEditor from "./AllowlistEditor.vue";
import CatalogAuthenticationFields from "./CatalogAuthenticationFields.vue";
import CatalogEndpointField from "./CatalogEndpointField.vue";
import CatalogIconPicker from "./CatalogIconPicker.vue";
import { useCatalogConnectionForm } from "./useCatalogConnectionForm";

const props = withDefaults(defineProps<{
  profiles?: CatalogProfile[];
  draft?: CatalogDraft;
  privateMode?: boolean;
  updatePrivate?: typeof privateConnectorsApi.update;
}>(), {
  /** Supplies the deployment profiles available to a new or edited catalog entry. */
  profiles: () => [],
  draft: undefined,
  updatePrivate: undefined,
});
const emit = defineEmits<{ close: []; saved: [message: string] }>();
const privateMode = computed(() => props.privateMode || Boolean(props.updatePrivate));
const dialog = useTemplateRef("editor");
const wizard = useTemplateRef<HTMLFormElement>("wizard");
const endpointField = useTemplateRef("endpoint-field");
const authenticationFields = useTemplateRef("authentication-fields");
const formId = useId();
const portalIdentifierHint = useId();
const toolPrefixHint = useId();
const identifierFormatHint = useId();
const resetHint = useId();
const steps = ["Server", "Authentication", "Tools", "Review"] as const;
const step = shallowRef(0);
const icon = shallowRef<NonNullable<CatalogCreate["icon"]> | null>(props.draft?.icon ?? null);
const form = reactive({
  endpoint: props.draft?.endpoint ?? "",
  connector_id: props.draft?.id ?? "",
  namespace: props.draft?.namespace ?? "",
  label: props.draft?.label ?? "",
  description: props.draft?.description ?? "",
  tags: props.draft?.tags.join("\n") ?? (privateMode.value ? "personal" : ""),
  enabled: props.draft?.enabled ?? false,
});
const {
  auth,
  authentication,
  authSummary,
  confirmReset,
  connection,
  connectionChanged,
  connectorIdChanged,
  credentials,
  credentialVersion,
  effectiveMethod,
  matchingProfile,
  matchingProfiles,
  replaceCredentials,
  requestResetConfirmation,
  requiresReset,
  scopeSummary,
  sharedAuthentication,
  showSharedCredentials,
} = useCatalogConnectionForm({
  draft: props.draft,
  privateMode: privateMode.value,
  /** Returns the endpoint currently entered in the catalog form. */
  endpoint: () => form.endpoint,
  /** Returns the portal identifier currently entered in the catalog form. */
  connectorId: () => form.connector_id,
  /** Returns the deployment profiles supplied to the editor. */
  profiles: () => props.profiles,
});
const selectors = shallowRef<CatalogCreate["allowed_tools"]>(props.draft?.allowed_tools ?? []);
const selectorPreset = shallowRef(0);
const exampleToolName = computed(() => `${form.namespace.trim() || "jira-finance"}___get_ticket`);
const fieldError = shallowRef<{ field: "endpoint" | "profile"; message: string }>();
const { pending, error, run } = useMutation((reason) => {
  if (props.draft && isCatalogAccessResetRequired(reason)) requestResetConfirmation();
  const field = catalogEndpointErrorField(reason);
  if (!field) return false;
  fieldError.value = { field, message: failureMessage(reason) };
  if (!props.draft) step.value = field === "endpoint" ? 0 : 1;
  return true;
});
const finalStep = computed(() => Boolean(props.draft) || step.value === steps.length - 1);
let selectorsEdited = false;

watch(fieldError, async (issue) => {
  if (!issue) return;
  await nextTick();
  if (fieldError.value !== issue) return;
  if (issue.field === "endpoint") endpointField.value?.focus();
  else authenticationFields.value?.focus();
});
watch(() => form.endpoint, () => { fieldError.value = undefined; });
watch([() => auth.method, () => auth.profileId], () => {
  if (fieldError.value?.field === "profile") fieldError.value = undefined;
});

watch(matchingProfile, (profile) => {
  if (props.draft || selectorsEdited) return;
  selectors.value = profile ? [...profile.allowed_tools] : [];
  selectorPreset.value += 1;
});

/** Marks tool selectors as user-edited and replaces the current selector list. */
function updateSelectors(value: CatalogCreate["allowed_tools"]) {
  selectorsEdited = true;
  selectors.value = value;
}

/** Activates a wizard step, clears submission errors, and focuses its heading. */
async function showStep(index: number) {
  step.value = index;
  error.value = "";
  await nextTick();
  wizard.value?.querySelector<HTMLHeadingElement>(`[data-step-title="${index}"]`)?.focus();
}

/** Validates the wizard and creates or updates the shared or private MCP draft. */
function submit() {
  if (!selectors.value.length && (finalStep.value || step.value === 2)) {
    error.value = "Add at least one approved tool selector.";
    return;
  }
  if (!finalStep.value) {
    void showStep(step.value + 1);
    return;
  }
  if (requiresReset.value && !confirmReset.value) {
    error.value = "Confirm the access reset to save these changes.";
    return;
  }
  const mutable = {
    label: form.label.trim(),
    description: form.description.trim(),
    tags: form.tags.split("\n").map((tag) => tag.trim()).filter(Boolean),
    allowed_tools: selectors.value,
    icon: icon.value,
  };
  const draft = props.draft;
  const policy = authentication.value;
  const profileId = !policy && matchingProfiles.value.length > 1 ? matchingProfile.value?.id : undefined;
  const changes = {
    ...(connectionChanged.value ? { connection: connection.value } : {}),
    ...(requiresReset.value ? { reset_access: true } : {}),
  };
  const identity = {
    ...(connectorIdChanged.value ? { new_connector_id: form.connector_id } : {}),
    ...(draft && draft.namespace !== form.namespace ? { namespace: form.namespace } : {}),
  };
  fieldError.value = undefined;
  void run(
    async () => {
      if (privateMode.value) {
        const updatePrivate = props.updatePrivate ?? privateConnectorsApi.update;
        return draft
          ? updatePrivate(draft.id, { ...mutable, ...changes, expected_revision: draft.revision })
          : privateConnectorsApi.create({ ...mutable, endpoint: form.endpoint.trim(), ...(policy ? { authentication: policy } : {}) });
      }
      const method = effectiveMethod.value;
      const secret = showSharedCredentials.value && method ? await serializeCredentials(method, credentials.value) : undefined;
      const settings = { ...mutable, enabled: form.enabled, ...(secret ? { credentials: secret } : {}) };
      return draft
        ? adminApi.updateDraft(draft.id, { ...settings, ...changes, ...identity, expected_revision: draft.revision })
        : adminApi.createDraft({
          ...settings,
          endpoint: form.endpoint.trim(),
          ...(profileId ? { profile_id: profileId } : {}),
          ...(policy ? { authentication: policy } : {}),
          connector_id: form.connector_id,
          namespace: form.namespace,
        });
    },
    () => {
      if (privateMode.value) emit("saved", draft ? "Private MCP updated." : "Private MCP added.");
      else emit("saved", draft ? "MCP updated." : "MCP added.");
      dialog.value?.close();
    },
  );
}
</script>

<template>
  <ModalDialog
    ref="editor"
    :title="draft ? `Edit ${draft.label}` : privateMode ? 'Add private MCP' : 'Add MCP'"
    :pending="pending"
    wide
    @close="emit('close')"
  >
    <SetupSteps v-if="!draft" :steps="steps" :active="step" />
    <form :id="formId" ref="wizard" class="catalog-form" @submit.prevent="submit">
      <Feedback :error="error" />
      <fieldset v-show="draft || step === 0" class="step-fields" :disabled="pending || (!draft && step !== 0)">
        <h3 v-if="!draft" data-step-title="0" tabindex="-1">Identify the server</h3>
        <CatalogEndpointField
          ref="endpoint-field"
          v-model:endpoint="form.endpoint"
          :profiles="profiles"
          :error="fieldError?.field === 'endpoint' ? fieldError.message : undefined"
        />
        <label>Display name <input v-model="form.label" maxlength="80" required></label>
        <CatalogIconPicker v-model="icon" />
        <div v-if="!privateMode" class="catalog-identity-fields">
          <div class="field-pair">
            <div class="identity-field">
              <label>Portal identifier
                <input
                  v-model="form.connector_id"
                  placeholder="jira-finance"
                  maxlength="32"
                  pattern="[a-z][a-z0-9\-]{0,31}"
                  :aria-describedby="`${portalIdentifierHint} ${identifierFormatHint}`"
                  autocomplete="off"
                  autocapitalize="none"
                  spellcheck="false"
                  required
                >
              </label>
              <p :id="portalIdentifierHint" class="small">A unique ID that keeps saved access linked to this MCP in the portal.</p>
            </div>
            <div class="identity-field">
              <label>Tool name prefix
                <input
                  v-model="form.namespace"
                  placeholder="jira-finance"
                  maxlength="32"
                  pattern="[a-z][a-z0-9\-]{0,31}"
                  :aria-describedby="`${toolPrefixHint} ${identifierFormatHint}`"
                  autocomplete="off"
                  autocapitalize="none"
                  spellcheck="false"
                  required
                >
              </label>
              <p :id="toolPrefixHint" class="small">MCP clients show tool names such as <code>{{ exampleToolName }}</code>.</p>
            </div>
          </div>
          <p :id="identifierFormatHint" class="small">You can use the same value for both. Start with a lowercase letter, then use lowercase letters, numbers or hyphens.</p>
        </div>
        <div class="field-pair">
          <label>Description <textarea v-model="form.description" rows="2" maxlength="500"></textarea></label>
          <label>Tags, one per line <textarea v-model="form.tags" rows="2"></textarea></label>
        </div>
      </fieldset>
      <fieldset v-show="draft || step === 1" class="step-fields" :disabled="pending || (!draft && step !== 1)">
        <h3 data-step-title="1" tabindex="-1">Configure authentication</h3>
        <CatalogAuthenticationFields
          ref="authentication-fields"
          v-model:method="auth.method"
          v-model:scope="auth.scope"
          v-model:profile-id="auth.profileId"
          v-model:endpoint-kind="auth.endpointKind"
          v-model:oauth-endpoint="auth.oauthEndpoint"
          v-model:oauth-scope="auth.oauthScope"
          :matching-profiles="matchingProfiles"
          :private-mode="privateMode"
          :managed-by-admin="Boolean(updatePrivate)"
          :editing="Boolean(draft)"
          :profile-error="fieldError?.field === 'profile' ? fieldError.message : undefined"
        />
        <label v-if="draft && sharedAuthentication && !requiresReset" class="inline-label">
          <input v-model="replaceCredentials" type="checkbox"> Replace shared credentials
        </label>
        <CredentialFields v-if="showSharedCredentials && effectiveMethod" :key="credentialVersion" v-model="credentials" :method="effectiveMethod" />
      </fieldset>
      <fieldset v-show="draft || step === 2" class="step-fields" :disabled="pending || (!draft && step !== 2)">
        <h3 v-if="!draft" data-step-title="2" tabindex="-1">Choose the tools to expose</h3>
        <AllowlistEditor :key="selectorPreset" :model-value="selectors" @update:model-value="updateSelectors" />
      </fieldset>
      <fieldset v-if="!draft && step === 3" class="step-fields" :disabled="pending">
        <h3 data-step-title="3" tabindex="-1">Review this MCP</h3>
        <dl class="catalog-review">
          <dt>Server</dt><dd>{{ form.label }}</dd>
          <dt>Endpoint</dt><dd>{{ form.endpoint }}</dd>
          <dt>Authentication</dt><dd>{{ authSummary }}<template v-if="effectiveMethod && !privateMode"> · {{ scopeSummary }}</template></dd>
          <dt>Allowed tools</dt><dd>{{ selectors.length }} {{ selectors.length === 1 ? "selector" : "selectors" }}</dd>
          <template v-if="!privateMode">
            <dt>Portal identifier</dt><dd><code>{{ form.connector_id }}</code></dd>
            <dt>Tool name example</dt><dd><code>{{ exampleToolName }}</code></dd>
          </template>
        </dl>
        <p v-if="privateMode" class="catalog-publication small">This MCP is available only to you. Enable it from My connections after saving.</p>
        <p v-else class="catalog-publication small">New MCPs start disabled. You can enable this MCP after saving.</p>
      </fieldset>
      <div v-if="draft && !privateMode" class="catalog-publication">
        <label class="inline-label">
          <input v-model="form.enabled" type="checkbox">
          Enabled in the catalog
        </label>
      </div>
      <div v-if="requiresReset" class="catalog-access-reset">
        <p :id="resetHint" class="small">
          <template v-if="draft?.authentication?.method === 'mtls'">
            Saving these changes removes saved TLS certificates and private keys and clears active connections for this MCP.
          </template>
          <template v-else>
            Saving these changes clears saved credentials and active connections for this MCP.
          </template>
        </p>
        <label class="inline-label">
          <input v-model="confirmReset" type="checkbox" required :disabled="pending" :aria-describedby="resetHint">
          Reset existing access
        </label>
      </div>
    </form>
    <template #footer>
      <button class="button" type="button" :disabled="pending" @click="dialog?.close()">Cancel</button>
      <button v-if="!draft && step > 0" class="button" type="button" :disabled="pending" @click="showStep(step - 1)">Back</button>
      <button class="button button-primary" type="submit" :form="formId" :disabled="pending">{{ finalStep ? (pending ? "Saving…" : "Save MCP") : "Continue" }}</button>
    </template>
  </ModalDialog>
</template>

<style scoped>
.catalog-form {
  display: grid;
  gap: .9rem;
  min-width: 0;
}

.catalog-form .field-pair { align-items: start; }
.step-fields { display: grid; gap: .85rem; min-width: 0; margin: 0; padding: 0; border: 0; }
.step-fields + .step-fields > h3 { margin-top: .1rem; }
.step-fields h3:focus { outline: none; }
.catalog-review { display: grid; grid-template-columns: minmax(0, 7rem) minmax(0, 1fr); gap: .65rem; margin: 0; padding: .8rem; border: 1px solid var(--border); border-radius: .65rem; }
.catalog-review dt { color: var(--muted); font-weight: 640; }
.catalog-review dd { margin: 0; overflow-wrap: anywhere; }
@media (max-width: 440px) {
  .catalog-review { grid-template-columns: 1fr; gap: .25rem; }
  .catalog-review dd + dt { margin-top: .4rem; }
}

.catalog-identity-fields, .catalog-publication {
  padding: .8rem;
  border: 1px solid var(--border);
  border-radius: .65rem;
  background-color: var(--page);
}
.catalog-identity-fields { display: grid; gap: .65rem; }
.identity-field { display: grid; gap: .3rem; min-width: 0; }
.identity-field code { overflow-wrap: anywhere; }
.catalog-access-reset { display: grid; gap: .55rem; padding: .8rem; border: 1px solid var(--warning); border-radius: .65rem; background: var(--warning-soft); }
.catalog-access-reset .small { color: var(--warning); }
</style>
