<script setup lang="ts">
import { useTemplateRef } from "vue";
import { serviceAccountsApi } from "../api/client";
import type { AdminServiceAccount, UsagePeriod } from "../api/client";
import ModalDialog from "../components/ModalDialog.vue";
import UsageDashboard from "../usage/UsageDashboard.vue";

const props = defineProps<{ account: AdminServiceAccount }>();
const emit = defineEmits<{ close: [] }>();
const dialog = useTemplateRef<InstanceType<typeof ModalDialog>>("dialog");

/** Loads the usage report displayed by service account statistics dialog. */
function loadUsage(days: UsagePeriod, signal: AbortSignal) {
  return serviceAccountsApi.usage(props.account.id, days, signal);
}
</script>

<template>
  <ModalDialog
    ref="dialog"
    :title="`Usage for ${account.display_name || account.login}`"
    :description="`Service account · ${account.login} · Daily activity in UTC`"
    wide
    @close="emit('close')"
  >
    <UsageDashboard :load="loadUsage" embedded />
    <template #footer>
      <button class="button" type="button" @click="dialog?.close()">Close</button>
    </template>
  </ModalDialog>
</template>
