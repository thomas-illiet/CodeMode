<script setup lang="ts">
import { computed, useId, useTemplateRef } from "vue";
import type { CatalogProfile, WebAuthPolicy } from "../api/client";
import Feedback from "../components/Feedback.vue";
import { authenticationLabel } from "../credentials/credentialInput";
import type { AuthenticationMethod } from "../credentials/credentialInput";
import UiIcon from "../components/UiIcon.vue";

const props = defineProps<{
  matchingProfiles: CatalogProfile[];
  privateMode?: boolean;
  managedByAdmin?: boolean;
  editing?: boolean;
  profileError?: string;
}>();
const method = defineModel<AuthenticationMethod | "deployment" | "none">("method", { required: true });
const scope = defineModel<WebAuthPolicy["scope"]>("scope", { required: true });
const profileId = defineModel<string>("profileId", { required: true });
const endpointKind = defineModel<"token" | "discovery">("endpointKind", { required: true });
const oauthEndpoint = defineModel<string>("oauthEndpoint", { required: true });
const oauthScope = defineModel<string>("oauthScope", { required: true });
const scopeName = useId();
const profileErrorId = useId();
const methodSelect = useTemplateRef<HTMLSelectElement>("method-select");
const profileSelect = useTemplateRef<HTMLSelectElement>("profile-select");
const showProfileSelect = computed(() => method.value === "deployment" && props.matchingProfiles.length > 1);
const methods = ["bearer", "oauth", "mtls"] as const;

defineExpose({
  /** Focuses the profile selector when visible, otherwise the authentication method. */
  focus: () => (profileSelect.value ?? methodSelect.value)?.focus(),
});
</script>

<template>
  <div class="authentication-fields">
    <label>Authentication method
      <select
        ref="method-select"
        v-model="method"
        :aria-describedby="profileError && !showProfileSelect ? profileErrorId : undefined"
        :aria-invalid="profileError && !showProfileSelect ? true : undefined"
      >
        <option v-if="!privateMode" value="deployment">Deployment defaults</option>
        <option v-if="privateMode || editing" value="none">No authentication</option>
        <option v-for="option in methods" :key="option" :value="option">{{ authenticationLabel(option) }}</option>
      </select>
    </label>
    <template v-if="method === 'deployment'">
      <p class="small">Use the approved deployment profile for this endpoint. New endpoints on approved origins can connect without credentials.</p>
      <label v-if="showProfileSelect">Connection profile
        <select
          ref="profile-select"
          v-model="profileId"
          :aria-describedby="profileError ? profileErrorId : undefined"
          :aria-invalid="profileError ? true : undefined"
          required
        >
          <option value="" disabled>Choose a profile for this endpoint</option>
          <option v-for="profile in matchingProfiles" :key="profile.id" :value="profile.id">{{ profile.label }} ({{ profile.id }})</option>
        </select>
      </label>
    </template>
    <div v-if="profileError" :id="profileErrorId"><Feedback :error="profileError" /></div>
    <template v-if="method !== 'deployment' && method !== 'none'">
      <p v-if="privateMode" class="small">
        {{ managedByAdmin ? "The owner manages their credentials from My connections." : "Set up your credentials after saving this MCP." }}
      </p>
      <fieldset v-else class="scope-picker">
        <legend>Who supplies the credentials?</legend>
        <div class="field-pair scope-options">
          <label class="scope-choice">
            <input v-model="scope" type="radio" :name="scopeName" value="shared">
            <UiIcon name="shield" />
            <span><strong>Shared by the organization</strong><small>Use one credential for this MCP.</small></span>
          </label>
          <label class="scope-choice">
            <input v-model="scope" type="radio" :name="scopeName" value="personal">
            <UiIcon name="key" />
            <span><strong>Configured by each user</strong><small>Each user supplies their own credentials.</small></span>
          </label>
        </div>
      </fieldset>
      <template v-if="method === 'oauth'">
        <label>OAuth endpoint source
          <select v-model="endpointKind">
            <option value="token">Token endpoint</option>
            <option value="discovery">Well-known discovery</option>
          </select>
        </label>
        <label>{{ endpointKind === "token" ? "Token endpoint URL" : "Well-known configuration URL" }}
          <input v-model="oauthEndpoint" type="url" pattern="https?://.+" maxlength="2048" :placeholder="endpointKind === 'token' ? 'https://identity.example.com/token' : 'https://identity.example.com/.well-known/openid-configuration'" autocomplete="off" required>
        </label>
        <label>OAuth scope (optional)
          <input v-model="oauthScope" maxlength="512" placeholder="mcp:read" autocomplete="off" spellcheck="false">
        </label>
      </template>
    </template>
  </div>
</template>

<style scoped>
.authentication-fields, .scope-picker { display: grid; gap: .7rem; min-width: 0; }
.authentication-fields [aria-invalid="true"] { border-color: var(--danger); }
.scope-picker { margin: 0; padding: 0; border: 0; }
.scope-picker legend { padding: 0 0 .4rem; font-size: .86rem; font-weight: 680; }
.scope-options { align-items: stretch; }
.scope-choice {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: start;
  gap: .62rem;
  padding: .8rem;
  border: 1px solid var(--border);
  border-radius: .65rem;
  background: var(--surface);
  cursor: pointer;
}
.scope-choice:has(input:checked) { border-color: var(--green); background: var(--soft); }
.scope-choice:has(input:focus-visible) { outline: 2px solid var(--green); outline-offset: 3px; }
.scope-choice input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
.scope-choice svg { margin-block-start: .12rem; color: var(--green); font-size: 1rem; }
.scope-choice strong, .scope-choice small { display: block; }
.scope-choice small { margin-block-start: .15rem; color: var(--muted); font-weight: 450; font-size: .75rem; }
</style>
