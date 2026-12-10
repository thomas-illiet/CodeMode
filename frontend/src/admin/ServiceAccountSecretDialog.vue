<script setup lang="ts">
import { computed } from "vue";
import type { IssuedServiceAccount } from "../api/client";
import OneTimeSecretDialog from "../components/OneTimeSecretDialog.vue";

const props = defineProps<{ issued: IssuedServiceAccount; rotated?: boolean }>();
const emit = defineEmits<{ close: [] }>();
const title = computed(() => props.rotated ? "Password replaced" : "Service account created");
const description = computed(() => props.rotated
  ? "Copy the new password before closing. Existing browser sessions and MCP tokens remain active."
  : "Copy this password before closing. It is shown only once.");
</script>

<template>
  <OneTimeSecretDialog
    :title="title"
    :description="description"
    :secret="issued.password"
    :secret-label="`Password for ${issued.account.login}`"
    copy-label="Copy password"
    @close="emit('close')"
  >
    <div class="service-account-details">
      <p class="small">Login</p>
      <code>{{ issued.account.login }}</code>
    </div>
  </OneTimeSecretDialog>
</template>

<style scoped>
.service-account-details { display: grid; gap: .25rem; min-width: 0; }
.service-account-details > code { overflow-wrap: anywhere; color: var(--green); }
</style>
