<script setup lang="ts">
import { useTemplateRef } from "vue";
import type { AdminServiceAccount } from "../api/client";
import Feedback from "../components/Feedback.vue";
import ModalDialog from "../components/ModalDialog.vue";
import UiIcon from "../components/UiIcon.vue";

defineProps<{ account: AdminServiceAccount; pending: boolean; error?: string }>();
const emit = defineEmits<{ close: []; confirm: [] }>();
const dialog = useTemplateRef<InstanceType<typeof ModalDialog>>("dialog");
</script>

<template>
  <ModalDialog
    ref="dialog"
    :title="`Generate a new password for ${account.display_name || account.login}?`"
    description="The current password stops working immediately. Existing browser sessions and MCP tokens remain active."
    :pending="pending"
    @close="emit('close')"
  >
    <Feedback :error="error" />
    <template #footer>
      <button class="button" type="button" :disabled="pending" autofocus @click="dialog?.close()">Cancel</button>
      <button class="button button-primary" type="button" :disabled="pending" @click="emit('confirm')">
        <UiIcon name="key" />
        {{ pending ? "Generating…" : "Generate new password" }}
      </button>
    </template>
  </ModalDialog>
</template>
