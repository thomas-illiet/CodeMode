<script setup lang="ts">
import { onMounted, useId, useTemplateRef } from "vue";
import UiIcon from "./UiIcon.vue";

const props = defineProps<{
  title: string;
  description?: string;
  pending?: boolean;
  danger?: boolean;
  wide?: boolean;
}>();
const emit = defineEmits<{ close: [] }>();
const dialog = useTemplateRef<HTMLDialogElement>("dialog");
const titleId = useId();
const descriptionId = useId();

onMounted(() => dialog.value?.showModal());

/** Closes the dialog unless an operation is pending, then restores opener focus. */
function close() {
  if (!dialog.value?.open) return;
  dialog.value.close();
  emit("close");
}

/** Dismisses the dialog only when the native close event is not blocked. */
function dismiss() {
  if (!props.pending) close();
}

defineExpose({ close });
</script>

<template>
  <dialog
    ref="dialog"
    class="admin-dialog"
    :class="{ 'admin-dialog-wide': wide }"
    :aria-labelledby="titleId"
    :aria-describedby="description ? descriptionId : undefined"
    @cancel.prevent="dismiss"
  >
    <header class="admin-dialog-header">
      <span v-if="danger" class="admin-dialog-warning">
        <UiIcon name="trash" />
      </span>
      <div class="admin-dialog-intro">
        <h2 :id="titleId">{{ title }}</h2>
        <p v-if="description" :id="descriptionId">{{ description }}</p>
      </div>
      <button class="button button-quiet admin-dialog-close" type="button" aria-label="Dismiss dialog" :disabled="pending" @click="dismiss">
        <UiIcon name="close" />
      </button>
    </header>
    <div v-if="$slots.default" class="admin-dialog-body">
      <slot />
    </div>
    <footer v-if="$slots.footer" class="admin-dialog-footer">
      <slot name="footer" />
    </footer>
  </dialog>
</template>

<style scoped>
.admin-dialog {
  width: min(100% - 1.5rem, 29rem);
  max-width: none;
  max-height: min(94dvh, 52rem);
  margin: auto;
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface);
  color: var(--ink);
  box-shadow: 0 1.4rem 4rem #13282036;
}

.admin-dialog[open] { display: flex; flex-direction: column; }
.admin-dialog-wide { width: min(100% - 1.5rem, 43rem); }

.admin-dialog-header {
  display: flex;
  align-items: flex-start;
  gap: .8rem;
  padding: 1.2rem clamp(1rem, 4vw, 1.55rem);
  border-bottom: 1px solid var(--border);
}

.admin-dialog-intro {
  flex: 1;
  min-width: 0;
  display: grid;
  gap: .35rem;
  overflow-wrap: anywhere;
}

.admin-dialog-intro p { font-size: .91rem; }

.admin-dialog-warning {
  display: grid;
  flex: 0 0 2.5rem;
  height: 2.5rem;
  place-items: center;
  border-radius: .65rem;
  background-color: var(--danger-soft);
  color: var(--danger);
}

.admin-dialog-close {
  width: 2.45rem;
  min-height: 2.45rem;
  padding: 0;
}

.admin-dialog-body {
  min-height: 0;
  padding: 1.2rem clamp(1rem, 4vw, 1.55rem);
  overflow: auto;
  overscroll-behavior: contain;
}

.admin-dialog-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: .55rem;
  flex-wrap: wrap;
  padding: .9rem clamp(1rem, 4vw, 1.55rem);
  background-color: var(--page);
  border-top: 1px solid var(--border);
}

.admin-dialog-header:has(+ .admin-dialog-footer) { border-bottom: 0; }

@media (max-width: 480px) {
  .admin-dialog-header { padding-block: .9rem; }
  .admin-dialog-warning { display: none; }
}
</style>
