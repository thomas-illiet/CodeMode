<script setup lang="ts">
defineProps<{ variant: "sign-in" | "workspace" | "navigation" | "product" }>();
</script>

<template>
  <span class="portal-grid" :class="`portal-grid--${variant}`" aria-hidden="true"></span>
</template>

<style scoped>
.portal-grid {
  --grid-line: #d0f9e916;
  position: absolute;
  inset: 0;
  pointer-events: none;
  background-image:
    linear-gradient(to right, var(--grid-line) 1px, transparent 1px),
    linear-gradient(to bottom, var(--grid-line) 1px, transparent 1px);
  background-size: 46px 46px;
}

.portal-grid--sign-in {
  mask-image: radial-gradient(ellipse at 16% 24%, #000 4%, transparent 69%);
}

.portal-grid--product {
  z-index: -1;
  mask-image: radial-gradient(ellipse at 80% 6%, #000, transparent 78%);
}

.portal-grid--workspace {
  --grid-line: #24624b0b;
  z-index: -1;
  mask-image: linear-gradient(to bottom, #000, #0008 40rem);
}

.portal-grid--navigation {
  --grid-line: #d0f9e90a;
  z-index: -1;
  mask-image: linear-gradient(to bottom, #000, #0005 75%);
}

@media (forced-colors: active) {
  .portal-grid { display: none; }
}
</style>
