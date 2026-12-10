<script setup lang="ts">
import UiIcon from "./UiIcon.vue";

defineProps<{ steps: readonly string[]; active: number }>();
</script>

<template>
  <ol class="setup-steps" aria-label="Setup progress" role="list">
    <li v-for="(label, index) in steps" :key="label" :aria-current="index === active ? 'step' : undefined" :class="{ complete: index < active }">
      <span class="step-marker" aria-hidden="true"><UiIcon v-if="index < active" name="check" /><template v-else>{{ index + 1 }}</template></span>
      <span>{{ label }}</span>
    </li>
  </ol>
</template>

<style scoped>
.setup-steps {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(0, 1fr);
  gap: .55rem;
  margin: 0 0 1.15rem;
  padding: 0;
  list-style: none;
}
.setup-steps li {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: .48rem;
  padding: .5rem .3rem .6rem;
  border-bottom: 2px solid var(--border);
  color: var(--muted);
  font-size: .82rem;
  font-weight: 630;
  overflow-wrap: anywhere;
}
.step-marker { display: grid; flex: 0 0 1.4rem; width: 1.4rem; aspect-ratio: 1; place-items: center; border-radius: 50%; background: var(--surface-muted); }
.step-marker svg { width: .9rem; height: .9rem; }
.setup-steps li.complete { border-color: var(--green); color: var(--green); }
.setup-steps li[aria-current] { border-color: var(--green); color: var(--green); }
.complete .step-marker { background: var(--soft); }
li[aria-current] .step-marker { background: var(--green); color: white; }
@media (max-width: 560px) {
  .setup-steps li { flex-direction: column; align-items: flex-start; gap: .3rem; padding-inline: .12rem; font-size: .75rem; }
}
</style>
