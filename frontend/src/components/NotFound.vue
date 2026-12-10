<script setup lang="ts">
import { RouterLink } from "vue-router";
</script>

<template>
  <section class="panel">
    <h1>Page not found</h1>
    <RouterLink class="button" :to="{ name: 'connections' }">Back to connections</RouterLink>
  </section>
</template>
