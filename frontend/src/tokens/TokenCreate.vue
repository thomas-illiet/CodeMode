<script setup lang="ts">
import { onUnmounted, shallowRef } from "vue";
import type { IssuedToken } from "../api/client";
import { tokensApi } from "../api/client";
import { useMutation } from "../api/useMutation";
import Feedback from "../components/Feedback.vue";
import OneTimeSecretDialog from "../components/OneTimeSecretDialog.vue";
import UiIcon from "../components/UiIcon.vue";

const emit = defineEmits<{ created: [] }>();
const label = shallowRef("");
const fresh = shallowRef<IssuedToken>();
const { pending, error, run } = useMutation();

/** Removes the one-time token secret from memory and resets its label. */
function clearSecret() {
  fresh.value = undefined;
}

onUnmounted(clearSecret);

/** Creates a labeled MCP token, exposes it once, and notifies the token list. */
function create() {
  void run(() => tokensApi.create(label.value.trim()), (issued) => {
    fresh.value = issued;
    label.value = "";
    emit("created");
  });
}
</script>

<template>
  <section class="panel token-create">
    <header class="create-header">
      <span class="key-mark"><UiIcon name="key" /></span>
      <div>
        <h2>New token</h2>
        <p>Tokens expire after 365 days.</p>
      </div>
    </header>
    <Feedback :error="error" />
    <form class="create-form" @submit.prevent="create">
      <label>Token label <input v-model="label" placeholder="OpenCode · workstation" maxlength="80" required></label>
      <button class="button button-primary" type="submit" :disabled="pending"><UiIcon name="plus" /> {{ pending ? "Generating…" : "Generate token" }}</button>
    </form>
    <OneTimeSecretDialog
      v-if="fresh"
      title="Your token is ready"
      description="Copy this value before closing. It is shown only once."
      :secret="fresh.token"
      secret-label="New MCP token"
      copy-label="Copy token"
      @close="clearSecret"
    />
  </section>
</template>

<style scoped>
.token-create { gap: .85rem; }
.create-header { display: flex; align-items: center; gap: .65rem; }
.create-header p { margin-block-start: .2rem; font-size: .87rem; }
.key-mark { display: grid; place-items: center; flex: none; width: 2.45rem; aspect-ratio: 1; background: var(--feature-fill, var(--soft)); color: var(--green); border-radius: .65rem; }
.key-mark svg { width: 1.15rem; height: 1.15rem; }
.create-form { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: .55rem; align-items: end; }
@media (max-width: 450px) {
  .create-form { grid-template-columns: minmax(0, 1fr); }
  .create-form .button { justify-self: stretch; }
}
</style>
