<script setup lang="ts">
import { computed, shallowRef } from "vue";
import type { Tool } from "../api/client";
import UiIcon from "../components/UiIcon.vue";

const props = defineProps<{
  inputSchema: Tool["input_schema"];
  outputSchema: Tool["output_schema"];
}>();
const expanded = shallowRef(false);
const previews = computed(() => {
  const result = [];
  if (props.inputSchema) result.push({ label: "Input schema", schema: props.inputSchema });
  if (props.outputSchema) result.push({ label: "Output schema", schema: props.outputSchema });
  return result;
});
</script>

<template>
  <div v-if="previews.length" class="tool-schemas">
    <details v-for="{ label, schema } in previews" :key="label" class="schema tool-schema" :open="expanded">
      <summary @click.prevent="expanded = !expanded"><UiIcon name="chevron-down" /> {{ label }}</summary>
      <pre tabindex="0"><code>{{ schema.text }}</code></pre>
      <p v-if="schema.truncated" class="small">Preview truncated.</p>
    </details>
  </div>
  <p v-else class="small tool-schema-unavailable">Schema previews are unavailable for this tool.</p>
</template>

<style scoped>
.tool-schemas { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); gap: .5rem; min-width: 0; }
.tool-schema { border: 1px solid var(--border); border-radius: .6rem; padding: 0; }
.tool-schema summary { display: flex; align-items: center; gap: .38rem; justify-content: start; padding: .5rem .65rem; list-style: none; }
.tool-schema summary::-webkit-details-marker { display: none; }
.tool-schema summary svg { transform: rotate(-90deg); }
.tool-schema[open] summary svg { transform: none; }
.tool-schema pre, .tool-schema p { margin: 0 .45rem .45rem; }
.tool-schema-unavailable { color: var(--muted); }
</style>
