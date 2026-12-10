<script setup lang="ts">
import { computed, defineAsyncComponent } from "vue";
import { RouterLink } from "vue-router";
import UiIcon from "../components/UiIcon.vue";
import AdminCatalog from "./AdminCatalog.vue";
import AdminServiceAccounts from "./AdminServiceAccounts.vue";
import AdminUsers from "./AdminUsers.vue";

const props = withDefaults(defineProps<{ section?: string }>(), { section: "" });
const showCatalog = computed(() => props.section === "" || props.section === "connectors");
const UsageDashboard = defineAsyncComponent(() => import("../usage/UsageDashboard.vue"));

const sections = [
  { section: "", label: "MCP catalog", icon: "link" },
  { section: "users", label: "Users", icon: "users" },
  { section: "service-accounts", label: "Service accounts", icon: "key" },
  { section: "usage", label: "Usage", icon: "activity" },
] as const;
</script>

<template>
  <header class="page-heading">
    <h1>Administration</h1>
  </header>
  <nav class="admin-tabs" aria-label="Administration sections">
    <RouterLink
      v-for="tab in sections"
      :key="tab.section"
      class="admin-tab"
      :class="{ 'admin-tab-selected': tab.section === '' ? showCatalog : section === tab.section }"
      :to="{ name: 'admin', params: { section: tab.section } }"
    >
      <UiIcon :name="tab.icon" />
      {{ tab.label }}
    </RouterLink>
  </nav>
  <AdminCatalog v-if="showCatalog" />
  <AdminUsers v-else-if="section === 'users'" />
  <AdminServiceAccounts v-else-if="section === 'service-accounts'" />
  <UsageDashboard v-else-if="section === 'usage'" scope="global" />
  <section v-else class="panel">
    <h2>Section not found</h2>
    <RouterLink :to="{ name: 'admin' }">Back to MCP catalog</RouterLink>
  </section>
</template>

<style scoped>
.admin-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: .35rem;
  width: fit-content;
  max-width: 100%;
  margin-bottom: 1.4rem;
  padding: .3rem;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface);
}

.admin-tab {
  display: inline-flex;
  align-items: center;
  gap: .45rem;
  min-height: 2.75rem;
  padding: .6rem .85rem;
  border: 1px solid transparent;
  border-radius: 8px;
  color: var(--muted);
  text-decoration: none;
  font-size: .9rem;
  font-weight: 650;
}

.admin-tab:hover { color: var(--green); background: var(--surface-muted); }

.admin-tab-selected, .admin-tab-selected:hover {
  border-color: var(--border);
  color: var(--green);
  background: var(--soft);
}
</style>
