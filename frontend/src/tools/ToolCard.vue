<script setup lang="ts">
import { useId } from "vue";
import type { Tool } from "../api/client";
import UiIcon from "../components/UiIcon.vue";
import ToolSchemas from "./ToolSchemas.vue";

defineProps<{ tool: Tool }>();
const titleId = useId();
type ExclusionReason = Tool["exclusion_reasons"][number];

const exclusionLabels: Record<ExclusionReason, string> = {
  duplicate_name: "Duplicate upstream name",
  invalid_name: "Invalid upstream name",
  not_read_only: "Not marked read-only",
  destructive: "Marked destructive",
  not_allowlisted: "Not in the catalog allowlist",
  invalid_public_name: "Invalid public name",
  invalid_input_schema: "Invalid input schema",
  invalid_output_schema: "Invalid output schema",
  invalid_metadata: "Invalid metadata",
  sensitive_metadata: "Sensitive metadata",
};

/** Returns the user-facing label for one ordered exclusion reason. */
function exclusionLabel(reason: ExclusionReason) {
  return exclusionLabels[reason];
}
</script>

<template>
  <article class="panel tool-card" :class="`tool-card--${tool.status}`" :aria-labelledby="titleId">
    <header class="tool-header">
      <div class="tool-identity">
        <span class="tool-mark"><UiIcon name="code" /></span>
        <h3 :id="titleId"><code>{{ tool.name }}</code></h3>
      </div>
      <span class="badge tool-status" :class="tool.status === 'available' ? 'badge-positive' : 'badge-warning'">
        <span class="status-dot" aria-hidden="true"></span>{{ tool.status === "available" ? "Available" : "Excluded" }}
      </span>
    </header>
    <p v-if="tool.description" class="tool-description">{{ tool.description }}</p>
    <p v-if="tool.redacted" class="small tool-redacted">Some metadata was redacted because it may contain sensitive values.</p>
    <div v-if="tool.exclusion_reasons.length" class="tool-exclusions">
      <p class="small"><strong>Why this tool is excluded</strong></p>
      <ul class="tool-reasons" aria-label="Exclusion reasons">
        <li v-for="reason in tool.exclusion_reasons" :key="reason">{{ exclusionLabel(reason) }}</li>
      </ul>
    </div>
    <ToolSchemas :input-schema="tool.input_schema" :output-schema="tool.output_schema" />
  </article>
</template>

<style scoped>
.tool-card { padding: clamp(.95rem, 2.5vw, 1.2rem); }
.tool-card--excluded { border-color: color-mix(in srgb, var(--warning) 35%, var(--border)); }
.tool-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: .64rem 1rem; }
.tool-identity { display: flex; align-items: center; gap: .65rem; min-width: 0; }
.tool-identity h3 { font-size: 1.05rem; overflow-wrap: anywhere; }
.tool-mark { display: grid; flex: none; place-items: center; width: 2rem; aspect-ratio: 1; background: var(--feature-fill, var(--soft)); color: var(--green); border-radius: .55rem; }
.tool-mark svg { width: 1rem; height: 1rem; }
.tool-status { align-items: center; gap: .35rem; }
.status-dot { flex: none; width: .32rem; aspect-ratio: 1; background: currentColor; border-radius: 50%; }
.tool-description { font-size: .9rem; overflow-wrap: anywhere; }
.tool-redacted { color: var(--muted); }
.tool-exclusions { display: grid; gap: .35rem; }
.tool-exclusions p { margin: 0; }
.tool-reasons { display: flex; flex-wrap: wrap; gap: .35rem; margin: 0; padding: 0; list-style: none; }
.tool-reasons li { padding: .2rem .45rem; color: var(--warning); background: var(--warning-soft); border-radius: .4rem; font-size: .78rem; font-weight: 650; }
</style>
