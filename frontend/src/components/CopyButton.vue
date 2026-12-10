<script setup lang="ts">
import { shallowRef, watch } from "vue";
import UiIcon from "./UiIcon.vue";

const props = defineProps<{ value: string; label: string }>();
const status = shallowRef("");
watch(() => props.value, () => { status.value = ""; });

/** Copies the configured value and briefly reports success or failure. */
async function copy() {
  try {
    await navigator.clipboard.writeText(props.value);
    status.value = "Copied.";
  } catch {
    status.value = "Select the text to copy it.";
  }
}
</script>

<template>
  <div class="actions">
    <button class="button" type="button" @click="copy"><UiIcon name="copy" /> {{ label }}</button>
    <span class="small" role="status">{{ status }}</span>
  </div>
</template>
