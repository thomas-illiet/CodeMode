<script setup lang="ts">
import { useTemplateRef } from "vue";
import { adminApi } from "../api/client";
import type { UsagePeriod } from "../api/client";
import ModalDialog from "../components/ModalDialog.vue";
import UsageDashboard from "../usage/UsageDashboard.vue";

const props = defineProps<{ principalId: string; label: string }>();
const emit = defineEmits<{ close: [] }>();
const dialog = useTemplateRef<InstanceType<typeof ModalDialog>>("dialog");

/** Loads the usage report displayed by user statistics dialog. */
function loadUsage(days: UsagePeriod, signal: AbortSignal) {
  return adminApi.userUsage(props.principalId, days, signal);
}
</script>

<template>
  <ModalDialog
    ref="dialog"
    :title="`Usage for ${label}`"
    description="Daily activity across MCP tools · UTC"
    wide
    @close="emit('close')"
  >
    <UsageDashboard :load="loadUsage" embedded />
    <template #footer>
      <button class="button" type="button" @click="dialog?.close()">Close</button>
    </template>
  </ModalDialog>
</template>
