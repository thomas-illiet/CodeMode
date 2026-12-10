<script setup lang="ts">
defineProps<{ label: string }>();
</script>

<template>
  <p class="loading-status" role="status">
    <span class="spinner" aria-hidden="true"></span>
    {{ label }}
  </p>
</template>

<style scoped>
.loading-status {
  display: flex;
  align-items: center;
  gap: .55rem;
  min-height: 1.5rem;
  font-size: .88rem;
}
.spinner {
  flex: 0 0 1rem;
  width: 1rem;
  height: 1rem;
  border: 2px solid var(--border);
  border-inline-start-color: var(--green);
  border-radius: 50%;
  animation: spin .75s linear infinite;
}
@keyframes spin { to { transform: rotate(1turn); } }
@media (prefers-reduced-motion: reduce) {
  .spinner { animation: none; }
}
</style>
