<script setup lang="ts">
import { useTemplateRef } from "vue";
import Feedback from "./Feedback.vue";
import ModalDialog from "./ModalDialog.vue";
import UiIcon from "./UiIcon.vue";

defineProps<{ title: string; description: string; action: string; pending: boolean; error?: string }>();
const emit = defineEmits<{ close: []; confirm: [] }>();
const dialog = useTemplateRef("dialog");
</script>

<template>
  <ModalDialog ref="dialog" :title="title" :description="description" :pending="pending" danger @close="emit('close')">
    <template v-if="error" #default>
      <Feedback :error="error" />
    </template>
    <template #footer>
      <button class="button" type="button" :disabled="pending" autofocus @click="dialog?.close()">Cancel</button>
      <button class="button confirm-danger" type="button" :disabled="pending" @click="emit('confirm')">
        <UiIcon name="trash" />
        {{ pending ? "Working…" : action }}
      </button>
    </template>
  </ModalDialog>
</template>

<style scoped>
.confirm-danger {
  color: #fff;
  background-color: var(--danger);
  border-color: var(--danger);
}
.confirm-danger:enabled:hover {
  color: #fff;
  background-color: color-mix(in srgb, var(--danger), #000 14%);
}
</style>
