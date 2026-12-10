<script setup lang="ts">
import { computed, shallowRef } from "vue";
import CopyButton from "../components/CopyButton.vue";
import UiIcon from "../components/UiIcon.vue";

const props = defineProps<{ v1: string; v2: string }>();
const version = shallowRef<"v1" | "v2">("v2");
const configuration = computed(() => props[version.value]);
</script>

<template>
  <section class="panel opencode">
    <h2><UiIcon name="terminal" /> Configure OpenCode</h2>
    <p>Set <code>CODEMODE_MCP_TOKEN</code> to your token in the client environment, then copy the configuration for your version.</p>
    <div class="version-select" role="group" aria-label="OpenCode version">
      <button type="button" :aria-pressed="version === 'v2'" @click="version = 'v2'">OpenCode v2</button>
      <button type="button" :aria-pressed="version === 'v1'" @click="version = 'v1'">OpenCode v1</button>
    </div>
    <CopyButton :value="configuration" :label="`Copy ${version} configuration`" />
    <details class="schema config-preview">
      <summary><UiIcon name="chevron-down" /> View configuration</summary>
      <pre tabindex="0"><code>{{ configuration }}</code></pre>
    </details>
  </section>
</template>

<style scoped>
.opencode h2 { display: flex; align-items: center; gap: .48rem; }
.opencode h2 svg { color: var(--green); }
.opencode p { font-size: .88rem; overflow-wrap: anywhere; }
.opencode p code { color: var(--green); }
.version-select {
  display: flex;
  flex-wrap: wrap;
  gap: .25rem;
  padding: .23rem;
  align-items: center;
  justify-self: start;
  background: var(--page);
  border: 1px solid var(--border);
  border-radius: .65rem;
}
.version-select button {
  padding: .36rem .62rem;
  color: var(--muted);
  background: transparent;
  border: 1px solid transparent;
  border-radius: .48rem;
  font-size: .8rem;
  font-weight: 650;
}
.version-select button[aria-pressed="true"] { color: var(--green); background: var(--surface); border-color: var(--border); }
.version-select button:hover { color: var(--green); }
.config-preview summary { display: flex; align-items: center; gap: .32rem; list-style: none; }
.config-preview summary::-webkit-details-marker { display: none; }
.config-preview summary svg { transform: rotate(-90deg); }
.config-preview[open] summary svg { transform: none; }
.config-preview pre { white-space: pre; }
</style>
