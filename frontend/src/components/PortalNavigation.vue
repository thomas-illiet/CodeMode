<script setup lang="ts">
import { computed } from "vue";
import { RouterLink, useRoute } from "vue-router";
import type { User } from "../api/client";
import PortalGrid from "./PortalGrid.vue";
import UiIcon from "./UiIcon.vue";

const props = defineProps<{ user: User | null; signingOut: boolean }>();
const emit = defineEmits<{ signOut: [] }>();
const route = useRoute();

const links = [
  { label: "Connections", name: "connections", icon: "connections" },
  { label: "MCP tokens", name: "tokens", icon: "key" },
  { label: "My usage", name: "usage", icon: "activity" },
  { label: "Administration", name: "admin", icon: "shield" },
] as const;
const visibleLinks = computed(() => links.filter(({ name }) => name !== "admin" || props.user?.role === "admin"));
const serviceAccountLogin = computed(() => props.user?.account_type === "service_account" ? props.user.login : null);
const accountName = computed(() => props.user?.display_name || serviceAccountLogin.value || props.user?.email || "My account");
const initials = computed(() => accountName.value.trim().split(/\s+/).slice(0, 2)
  .map((word) => Array.from(word)[0]?.toLocaleUpperCase() ?? "").join(""));

/** Determines the navigation section selected by the current route. */
function currentSection(name: string) {
  return route.name === name || (name === "connections" && route.name === "tools");
}
</script>

<template>
  <header class="portal-navigation" :class="{ 'portal-navigation--guest': !user }">
    <PortalGrid v-if="user" variant="navigation" />
    <RouterLink class="brand" :to="{ name: user ? 'connections' : 'home' }" aria-label="CodeMode home">
      <span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span>
      <span>Code<span class="brand-accent">Mode</span></span>
    </RouterLink>
    <template v-if="user">
      <nav class="main-navigation" aria-label="Main navigation">
        <RouterLink v-for="item in visibleLinks" :key="item.name" :to="{ name: item.name }"
                    custom v-slot="{ href, navigate }">
          <a :href="href" :class="{ 'nav-current': currentSection(item.name) }"
             :aria-current="currentSection(item.name) ? (route.name === item.name ? 'page' : 'location') : undefined"
             @click="navigate">
            <UiIcon :name="item.icon" />
            <span>{{ item.label }}</span>
          </a>
        </RouterLink>
      </nav>
      <div class="sidebar-account">
        <span class="account-avatar" aria-hidden="true">{{ initials }}</span>
        <span class="account-identity" :title="serviceAccountLogin ? `${accountName} · Service account · ${serviceAccountLogin}` : accountName">
          <span class="account-name">{{ accountName }}</span>
          <span v-if="serviceAccountLogin" class="account-login">Service account · {{ serviceAccountLogin }}</span>
        </span>
        <button class="sign-out" type="button" aria-label="Sign out" title="Sign out" :disabled="signingOut" @click="emit('signOut')">
          <UiIcon name="logout" />
        </button>
      </div>
    </template>
  </header>
</template>

<style scoped>
.portal-navigation {
  position: sticky;
  isolation: isolate;
  inset-block-start: 0;
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100dvh;
  padding: 1.65rem 1rem 1rem;
  color: #f3fcf7;
  background:
    radial-gradient(ellipse at 5% 0, #205145, transparent 32rem),
    linear-gradient(155deg, #102720, #112c37);
}

.brand {
  display: inline-flex;
  align-items: center;
  align-self: start;
  gap: .65rem;
  padding-inline: .5rem;
  color: inherit;
  font-size: 1.22rem;
  font-weight: 720;
  letter-spacing: -.04em;
  text-decoration: none;
}

.brand-accent { color: var(--highlight); }
.brand-mark {
  display: grid;
  flex: none;
  place-content: center;
  gap: 3px;
  width: 35px;
  height: 35px;
  border-radius: 10px;
  background: var(--highlight);
  color: #124437;
}
.brand-mark i {
  width: 14px;
  height: 2px;
  border-radius: 3px;
  background: currentColor;
  transform: rotate(-24deg);
}
.brand-mark i:nth-child(2) { width: 10px; }
.brand-mark i:nth-child(3) { width: 6px; justify-self: end; }

.main-navigation {
  display: grid;
  gap: .32rem;
  margin-block-start: 2rem;
}
.main-navigation a {
  display: flex;
  align-items: center;
  gap: .7rem;
  min-width: 0;
  min-height: 2.85rem;
  padding: .68rem .76rem;
  border: 1px solid transparent;
  border-radius: 9px;
  color: #c9ded4;
  font-size: .89rem;
  font-weight: 550;
  line-height: 1.2;
  text-decoration: none;
}
.main-navigation a:hover { background: #ffffff10; color: white; }
.main-navigation a.nav-current {
  border-color: #b6e5c453;
  background: #d4f8e422;
  box-shadow: inset 0 1px #e7fff815;
  color: #fff;
  font-weight: 675;
}
.main-navigation a.nav-current svg { color: #c3edce; }
.portal-navigation :focus-visible { outline-color: #d0f6da; }

.sidebar-account {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: .55rem;
  margin-block-start: auto;
  padding: .85rem .3rem .1rem;
  border-top: 1px solid #ffffff27;
}
.account-avatar {
  display: grid;
  place-items: center;
  width: 2.2rem;
  height: 2.2rem;
  border-radius: 50%;
  background: #deffea25;
  color: #e5f8ec;
  font-size: .76rem;
  font-weight: 650;
}
.account-identity {
  display: grid;
  min-width: 0;
}
.account-name, .account-login {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.account-name { color: #e4f0e9; font-size: .82rem; font-weight: 570; }
.account-login { color: #bcd1c7; font-size: .7rem; }
.sign-out {
  display: grid;
  place-items: center;
  width: 2.25rem;
  height: 2.25rem;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 8px;
  color: #e5f8ec;
  background: transparent;
}
.sign-out:hover { background: #ffffff16; }

.portal-navigation--guest {
  position: static;
  height: auto;
  padding: 1.25rem max(1.25rem, calc((100% - 1150px) / 2));
  border-bottom: 1px solid var(--guest-nav-border, var(--border));
  color: var(--guest-nav-text, var(--ink));
  background: var(--guest-nav-surface, var(--surface));
}
.portal-navigation--guest .brand-accent { color: var(--guest-nav-accent, var(--green)); }
.portal-navigation--guest .brand-mark {
  color: var(--guest-nav-mark-text, #e3f7ea);
  background: var(--guest-nav-mark, var(--green));
}
.portal-navigation--guest :focus-visible { outline-color: var(--guest-nav-accent, var(--green)); }

@media (max-width: 760px), (max-height: 360px) {
  .portal-navigation {
    position: relative;
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-template-areas: "brand account" "nav nav";
    align-items: center;
    row-gap: .3rem;
    height: auto;
    padding: .65rem 1rem .7rem;
  }
  .portal-navigation--guest { grid-template-areas: "brand account"; padding-block: .9rem; }
  .brand { grid-area: brand; padding-inline: 0; align-self: center; }
  .brand-mark { width: 31px; height: 31px; }
  .main-navigation {
    grid-area: nav;
    grid-auto-flow: column;
    grid-auto-columns: minmax(0, 1fr);
    gap: .4rem;
    margin-block-start: .25rem;
  }
  .main-navigation a {
    justify-content: center;
    min-height: 2.6rem;
    padding: .45rem .3rem;
    text-align: center;
    font-size: .79rem;
    gap: .36rem;
  }
  .sidebar-account { grid-area: account; padding: 0; border-top: 0; margin: 0; }
  .account-identity { max-width: 13ch; }
}
@media (max-width: 450px) {
  .account-avatar, .account-identity { display: none; }
  .sidebar-account { grid-template-columns: auto; }
  .main-navigation { grid-auto-flow: row; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .main-navigation a svg { display: none; }
}
</style>
