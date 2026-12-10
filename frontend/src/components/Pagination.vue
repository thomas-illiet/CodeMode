<script setup lang="ts">
import UiIcon from "./UiIcon.vue";

defineProps<{ page: number; pages: number; label: string }>();
const emit = defineEmits<{ change: [page: number] }>();
</script>

<template>
  <nav v-if="pages > 1" class="pagination" :aria-label="label">
    <button type="button" class="button" :disabled="page <= 1" @click="emit('change', page - 1)"><UiIcon name="chevron-left" /> Previous</button>
    <span>Page {{ page }} of {{ pages }}</span>
    <button type="button" class="button" :disabled="page >= pages" @click="emit('change', page + 1)">Next <UiIcon name="chevron-right" /></button>
  </nav>
</template>
