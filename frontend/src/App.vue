<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, useTemplateRef, watch } from "vue";
import { RouterLink, RouterView, useRoute, useRouter } from "vue-router";
import { provideSession } from "./api/session";
import { useMutation } from "./api/useMutation";
import Feedback from "./components/Feedback.vue";
import LoadingStatus from "./components/LoadingStatus.vue";
import PortalGrid from "./components/PortalGrid.vue";
import PortalNavigation from "./components/PortalNavigation.vue";
import SignIn from "./components/SignIn.vue";
import SignInBackdrop from "./components/SignInBackdrop.vue";
import UiIcon from "./components/UiIcon.vue";

const route = useRoute();
const router = useRouter();
const { user, loading, error, refresh, logout, clear, sessionExpired } = provideSession();
const { pending: signingOut, error: logoutError, run } = useMutation();
const content = useTemplateRef<HTMLElement>("content");
const showingSignIn = computed(() => !user.value && !loading.value && !error.value);

onMounted(() => {
  sessionExpired.addEventListener("expired", clear);
  void refresh();
});
onUnmounted(() => sessionExpired.removeEventListener("expired", clear));

watch([user, () => route.name], ([current]) => {
  if (current && route.name === "home") void router.replace({ name: "connections" });
}, { immediate: true });

watch(() => route.path, async () => {
  await nextTick();
  content.value?.focus({ preventScroll: true });
});

/** Signs the current account out and returns the router to the sign-in page. */
function signOut() {
  void run(logout, async () => { await router.replace({ name: "home" }); });
}
</script>

<template>
  <a class="skip-link" href="#content">Skip to content</a>
  <div class="portal-shell" :class="{ 'portal-shell--signed-in': user, 'portal-shell--sign-in': showingSignIn }">
    <PortalGrid v-if="user" variant="workspace" />
    <PortalNavigation :user="user" :signing-out="signingOut" @sign-out="signOut" />
    <SignInBackdrop v-if="showingSignIn" />
    <main id="content" ref="content" class="layout" tabindex="-1">
      <Feedback :error="logoutError || error" />
      <LoadingStatus v-if="loading" label="Loading your account…" />
      <button v-else-if="error" class="button" @click="refresh()"><UiIcon name="refresh" /> Retry</button>
      <SignIn v-else-if="!user" />
      <section v-else-if="route.meta.admin && user.role !== 'admin'" class="panel access-message">
        <span class="feature-mark"><UiIcon name="shield" /></span>
        <h1>Administration access required</h1>
        <RouterLink class="button" :to="{ name: 'connections' }"><UiIcon name="arrow-left" /> Back to connections</RouterLink>
      </section>
      <RouterView v-else-if="route.name !== 'home'" />
    </main>
  </div>
</template>

<style scoped>
.portal-shell--sign-in {
  position: relative;
  isolation: isolate;
  display: flex;
  flex-direction: column;
  background: #102720;
  --guest-nav-surface: transparent;
  --guest-nav-border: #b9e8d837;
  --guest-nav-text: #f3fcf7;
  --guest-nav-accent: var(--highlight);
  --guest-nav-mark: #b6e5c4;
  --guest-nav-mark-text: #10382d;
}

.portal-shell--sign-in > .layout {
  flex: 1;
  display: grid;
  align-content: center;
  justify-items: center;
  padding: clamp(1.25rem, 4vh, 3.5rem) clamp(1rem, 4vw, 3.6rem);
}
</style>
