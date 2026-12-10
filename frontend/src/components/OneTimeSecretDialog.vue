<script setup lang="ts">
import { useTemplateRef } from "vue";
import CopyButton from "./CopyButton.vue";
import ModalDialog from "./ModalDialog.vue";

defineProps<{
  title: string;
  description: string;
  secret: string;
  secretLabel: string;
  copyLabel: string;
}>();
const emit = defineEmits<{ close: [] }>();
const dialog = useTemplateRef<InstanceType<typeof ModalDialog>>("dialog");
</script>

<template>
  <ModalDialog ref="dialog" :title="title" :description="description" @close="emit('close')">
    <div class="one-time-secret">
      <slot />
      <pre tabindex="0" :aria-label="secretLabel"><code>{{ secret }}</code></pre>
      <CopyButton :value="secret" :label="copyLabel" />
    </div>
    <template #footer>
      <button class="button button-primary" type="button" autofocus @click="dialog?.close()">Done</button>
    </template>
  </ModalDialog>
</template>

<style scoped>
.one-time-secret { display: grid; gap: .65rem; min-width: 0; }
.one-time-secret pre { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
