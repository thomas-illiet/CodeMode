<script setup lang="ts">
import { computed, useId } from "vue";
import type { Tool } from "../api/client";
import ToolCard from "./ToolCard.vue";

const props = defineProps<{
  status: Tool["status"];
  tools: Tool[];
  total: number;
}>();
const titleId = useId();
const content = computed(() => props.status === "available" ? {
  title: "Available tools",
  description: "Allowed by the catalog and available automatically while this MCP connection is active.",
} : {
  title: "Excluded tools",
  description: "Discovered by the MCP but blocked by catalog policy. These tools cannot be called through Code Mode.",
});
</script>

<template>
  <section class="tool-section" :aria-labelledby="titleId">
    <header class="tool-section-heading">
      <div>
        <h2 :id="titleId">{{ content.title }}</h2>
        <p>{{ content.description }}</p>
      </div>
      <span class="badge" :class="status === 'available' ? 'badge-positive' : 'badge-warning'">
        {{ total }} {{ total === 1 ? "tool" : "tools" }}
      </span>
    </header>
    <div class="tool-list">
      <ToolCard v-for="tool in tools" :key="tool.discovery_id" :tool="tool" />
    </div>
  </section>
</template>

<style scoped>
.tool-section { display: grid; gap: .65rem; min-width: 0; }
.tool-section-heading { display: flex; align-items: start; justify-content: space-between; gap: .75rem 1rem; padding-inline: .1rem; }
.tool-section-heading h2 { font-size: 1.12rem; }
.tool-section-heading p { max-width: 52rem; margin: .2rem 0 0; color: var(--muted); font-size: .88rem; }
.tool-section-heading .badge { flex: none; margin-block-start: .1rem; }
.tool-list { display: grid; min-width: 0; gap: .65rem; }
@media (max-width: 560px) {
  .tool-section-heading { display: grid; }
  .tool-section-heading .badge { justify-self: start; }
}
</style>
