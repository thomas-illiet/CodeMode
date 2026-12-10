<script setup lang="ts">
import { useSession } from "../api/session";
import PasswordSignIn from "./PasswordSignIn.vue";
import SignInProduct from "./SignInProduct.vue";
import UiIcon from "./UiIcon.vue";

const { loginUrl, serviceAccountLoginEnabled } = useSession();
</script>

<template>
  <div class="sign-in-card">
    <section class="sign-in-form" aria-labelledby="sign-in-title">
      <header class="sign-in-header">
        <span class="feature-mark sign-in-mark"><UiIcon name="lock" /></span>
        <h1 id="sign-in-title" class="sign-in-title">Sign in to <span>Code Mode</span></h1>
      </header>
      <PasswordSignIn v-if="serviceAccountLoginEnabled" />
      <div v-if="serviceAccountLoginEnabled" class="sign-in-divider" aria-hidden="true">or</div>
      <a class="button oidc-button" :class="{ 'button-primary': !serviceAccountLoginEnabled }" :href="loginUrl">
        Sign in with OIDC <UiIcon name="arrow-right" />
      </a>
    </section>
    <SignInProduct />
  </div>
</template>

<style scoped>
.sign-in-card {
  --sign-in-panel-padding: clamp(1.5rem, 3.8vw, 2.65rem);
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  width: min(100%, 56rem);
  overflow: hidden;
  border: 1px solid #c5f9e052;
  border-radius: 24px;
  box-shadow: 0 30px 85px #0006, 0 0 0 7px #c5f9e019;
}
.sign-in-form {
  display: grid;
  align-content: center;
  gap: 1rem;
  min-width: 0;
  padding: var(--sign-in-panel-padding);
  background: linear-gradient(180deg, #f8fcf9, var(--surface) 44%);
}
.sign-in-header {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: .8rem;
  margin-block-end: .15rem;
}
.sign-in-mark {
  width: 2.65rem;
  height: 2.65rem;
  color: #15664f;
  background: linear-gradient(155deg, #e6f7ee, #d2eadf);
  border-color: #cce5d8;
}
.sign-in-title {
  color: #132d24;
  font-size: clamp(1.35rem, 3vw, 1.95rem);
  letter-spacing: -.035em;
}
.sign-in-title span { white-space: nowrap; }
.sign-in-divider {
  display: flex;
  align-items: center;
  gap: .75rem;
  justify-self: stretch;
  color: var(--muted);
  font-size: .84rem;
}
.sign-in-divider::before, .sign-in-divider::after {
  content: "";
  flex: 1;
  border-top: 1px solid var(--border);
}
.oidc-button {
  justify-self: stretch;
  min-height: 2.9rem;
  border-radius: 10px;
}

@media (max-width: 720px) {
  .sign-in-card {
    --sign-in-panel-padding: clamp(1.15rem, 5vw, 1.9rem);
    grid-template-columns: minmax(0, 1fr);
    max-width: 30rem;
  }
}
</style>
