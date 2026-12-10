<script setup lang="ts">
import { MAX_CREDENTIAL_FILE_BYTES } from "./credentialInput";
import type { AuthenticationMethod, CredentialDraft, CredentialFile } from "./credentialInput";

defineProps<{ method: AuthenticationMethod }>();
const credentials = defineModel<CredentialDraft>({ required: true });

const files: { key: CredentialFile; label: string; required: boolean }[] = [
  { key: "certificate", label: "Client certificate", required: true },
  { key: "private_key", label: "Private key", required: true },
  { key: "ca_certificate", label: "CA bundle (optional)", required: false },
];

/** Replaces one credential field while preserving the other draft values. */
function update<K extends keyof CredentialDraft>(key: K, value: CredentialDraft[K]) {
  credentials.value = { ...credentials.value, [key]: value };
}

/** Copies a text input value into the corresponding credential field. */
function updateText(key: "token" | "client_id" | "client_secret", event: Event) {
  update(key, (event.target as HTMLInputElement).value);
}

/** Validates a PEM file size and stores or clears the selected credential file. */
function updateFile(key: CredentialFile, event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0] ?? null;
  input.setCustomValidity("");
  if (file && (file.size === 0 || file.size > MAX_CREDENTIAL_FILE_BYTES)) {
    input.setCustomValidity("Choose a non-empty PEM file up to 16 KiB.");
    update(key, null);
    input.reportValidity();
    return;
  }
  update(key, file);
}
</script>

<template>
  <div class="credential-fields">
    <label v-if="method === 'bearer'">Access token
      <input :value="credentials.token" type="password" maxlength="8192" autocomplete="new-password" spellcheck="false" required @input="updateText('token', $event)">
    </label>
    <div v-else-if="method === 'oauth'" class="field-pair">
      <label>Client ID
        <input :value="credentials.client_id" maxlength="512" autocomplete="off" spellcheck="false" required @input="updateText('client_id', $event)">
      </label>
      <label>Client secret
        <input :value="credentials.client_secret" type="password" maxlength="8192" autocomplete="new-password" spellcheck="false" required @input="updateText('client_secret', $event)">
      </label>
    </div>
    <template v-else>
      <p class="small">Use PEM files up to 16 KiB each. Use an unencrypted private key.</p>
      <label v-for="file in files" :key="file.key">{{ file.label }}
        <input type="file" accept=".pem,.crt,.cer,.key" :required="file.required" @change="updateFile(file.key, $event)">
      </label>
    </template>
  </div>
</template>

<style scoped>
.credential-fields { display: grid; gap: .7rem; min-width: 0; }
.credential-fields input[type="file"] { max-width: 100%; padding: .45rem; color: var(--muted); font-size: .82rem; }
.credential-fields input::file-selector-button { border: 0; border-radius: .4rem; background: var(--soft); color: var(--green); padding: .4rem .65rem; margin-inline-end: .55rem; font: inherit; font-weight: 650; cursor: pointer; }
</style>
