<script setup lang="ts">
import { computed, useId, useTemplateRef, watchPostEffect } from "vue";
import type { CatalogProfile } from "../api/client";
import Feedback from "../components/Feedback.vue";

const props = defineProps<{
  profiles: CatalogProfile[];
  error?: string;
}>();
const endpoint = defineModel<string>("endpoint", { required: true });
const endpointInput = useTemplateRef<HTMLInputElement>("endpoint-input");
const suggestionsId = useId();
const hintId = useId();
const errorId = useId();
const suggestions = computed(() => [...new Set(props.profiles.map((profile) => profile.endpoint))]);

/** Returns the explicit or protocol-default port for a URL. */
function effectivePort(url: URL | Location) {
  return url.port || (url.protocol === "https:" ? "443" : "80");
}

const portalError = computed(() => {
  const value = endpoint.value.trim();
  if (!/^https?:\/\/[^\\?#\s]+$/i.test(value)) return "";
  try {
    const url = new URL(value);
    const portal = window.location;
    const isPortalRoot = url.pathname === "/" && !url.username && !url.password
      && url.hostname === portal.hostname && effectivePort(url) === effectivePort(portal);
    return isPortalRoot
      ? "This is the Code Mode portal URL. Enter the URL of the MCP server to connect to."
      : "";
  } catch {
    return "";
  }
});

const endpointError = computed(() => portalError.value || props.error);
watchPostEffect(() => endpointInput.value?.setCustomValidity(portalError.value));

defineExpose({
  /** Focuses the MCP endpoint input after a validation failure. */
  focus: () => endpointInput.value?.focus(),
});
</script>

<template>
  <div class="endpoint-fields">
    <label>
      MCP endpoint
      <input
        ref="endpoint-input"
        v-model="endpoint"
        autofocus
        required
        type="url"
        pattern="[Hh][Tt][Tt][Pp][Ss]?://.+"
        placeholder="http://mcp.internal:8080/mcp"
        maxlength="2048"
        :list="suggestionsId"
        :aria-describedby="endpointError ? `${hintId} ${errorId}` : hintId"
        :aria-invalid="endpointError ? true : undefined"
        autocapitalize="none"
        autocomplete="off"
        spellcheck="false"
      >
    </label>
    <p :id="hintId" class="small">Enter the full URL of the MCP server, including its path if it has one. Approved origins can use HTTP or HTTPS.</p>
    <div v-if="endpointError" :id="errorId"><Feedback :error="endpointError" /></div>
    <datalist :id="suggestionsId">
      <option v-for="suggestion in suggestions" :key="suggestion" :value="suggestion"></option>
    </datalist>
  </div>
</template>

<style scoped>
.endpoint-fields { display: grid; gap: .65rem; min-width: 0; }
.endpoint-fields [aria-invalid="true"] { border-color: var(--danger); }
</style>
