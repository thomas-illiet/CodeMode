<script setup lang="ts">
import UiIcon from "./UiIcon.vue";

defineProps<{ error?: string; notice?: string }>();
</script>

<template>
  <p v-if="error" class="feedback feedback-error" role="alert"><UiIcon name="warning" /> <span>{{ error }}</span></p>
  <p v-if="notice" class="feedback feedback-success" role="status"><UiIcon name="check" /> <span>{{ notice }}</span></p>
</template>
