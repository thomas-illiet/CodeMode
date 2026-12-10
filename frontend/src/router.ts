import { createRouter, createWebHistory } from "vue-router";
import SignIn from "./components/SignIn.vue";

export const router = createRouter({
  history: createWebHistory(),
  /** Restores the saved position or scrolls a navigation to the page start. */
  scrollBehavior(to, from, savedPosition) {
    if (to.path === from.path) return savedPosition ?? false;
    return savedPosition ?? { top: 0 };
  },
  routes: [
    { path: "/", name: "home", component: SignIn },
    {
      path: "/connexions",
      name: "connections",
      /** Loads the connections workspace on demand. */
      component: () => import("./connections/ConnectionsPage.vue"),
    },
    {
      path: "/connexions/:connectorId/outils",
      name: "tools",
      /** Loads the connector tool catalog on demand. */
      component: () => import("./tools/ToolsPage.vue"),
      props: true,
    },
    {
      path: "/acces-mcp",
      name: "tokens",
      /** Loads the MCP token workspace on demand. */
      component: () => import("./tokens/TokensPage.vue"),
    },
    {
      path: "/usage",
      name: "usage",
      /** Loads the personal usage dashboard on demand. */
      component: () => import("./usage/UsageDashboard.vue"),
    },
    {
      path: "/administration/:section?",
      name: "admin",
      /** Loads the administration workspace on demand. */
      component: () => import("./admin/AdminPage.vue"),
      props: true,
      meta: { admin: true },
    },
    {
      path: "/:pathMatch(.*)*",
      name: "not-found",
      /** Loads the not-found page on demand. */
      component: () => import("./components/NotFound.vue"),
    },
  ],
});
