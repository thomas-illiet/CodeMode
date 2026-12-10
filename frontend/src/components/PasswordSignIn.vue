<script setup lang="ts">
import { nextTick, onUnmounted, shallowRef, useId, useTemplateRef, watch } from "vue";
import { useRouter } from "vue-router";
import { useSession } from "../api/session";
import { useMutation } from "../api/useMutation";
import Feedback from "./Feedback.vue";
import UiIcon from "./UiIcon.vue";

const username = shallowRef("");
const password = shallowRef("");
const passwordVisible = shallowRef(false);
const passwordId = useId();
const passwordInput = useTemplateRef<HTMLInputElement>("password");
const router = useRouter();
const { login } = useSession();
const { pending, error, run } = useMutation();

watch(error, async (message) => {
  if (!message) return;
  await nextTick();
  passwordInput.value?.focus();
  passwordInput.value?.select();
});

onUnmounted(() => { password.value = ""; });

/** Validates the credentials, signs in, and redirects away from the home route. */
function signIn() {
  const identifier = username.value.trim();
  void run(() => login(identifier, password.value), async () => {
    password.value = "";
    if (router.currentRoute.value.name !== "home") await router.replace({ name: "connections" });
  });
}
</script>

<template>
  <form class="password-sign-in" @submit.prevent="signIn">
    <Feedback :error="error" />
    <label>Login
      <input
        v-model="username"
        class="sign-in-input"
        name="username"
        autocomplete="username"
        maxlength="64"
        autocapitalize="none"
        spellcheck="false"
        required
      >
    </label>
    <div class="password-field">
      <label :for="passwordId">Password</label>
      <div class="password-control">
        <input
          :id="passwordId"
          ref="password"
          v-model="password"
          class="sign-in-input password-input"
          name="password"
          :type="passwordVisible ? 'text' : 'password'"
          autocomplete="current-password"
          maxlength="1024"
          required
        >
        <button
          class="password-toggle"
          type="button"
          :aria-label="passwordVisible ? 'Hide password' : 'Show password'"
          :aria-controls="passwordId"
          @click="passwordVisible = !passwordVisible"
        >
          {{ passwordVisible ? "Hide" : "Show" }}
        </button>
      </div>
    </div>
    <button class="button button-primary password-submit" type="submit" :disabled="pending">
      <UiIcon name="key" />
      {{ pending ? "Signing in…" : "Sign in" }}
    </button>
  </form>
</template>

<style scoped>
.password-sign-in {
  display: grid;
  gap: .8rem;
  justify-self: stretch;
}
.sign-in-input {
  min-height: 3rem;
  padding-inline: .8rem;
  border-radius: 10px;
}
.password-field { display: grid; gap: .32rem; }
.password-control { position: relative; }
.password-input { padding-inline-end: 4.1rem; }
.password-toggle {
  position: absolute;
  inset: 2px 2px 2px auto;
  min-width: 3.6rem;
  border: 0;
  border-radius: 8px;
  color: var(--green);
  background: transparent;
  font-size: .83rem;
  font-weight: 650;
}
.password-toggle:hover { background: var(--soft); }
.password-toggle:focus-visible { outline-offset: -2px; }
.password-submit {
  justify-self: stretch;
  min-height: 3rem;
  margin-block-start: .2rem;
  border-radius: 10px;
}
</style>
