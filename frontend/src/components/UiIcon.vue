<script setup lang="ts">
const icons = {
  connections: "M10 13.5a3 3 0 0 0 4 0l3.5-3.5a3 3 0 0 0-4.25-4.25L11.5 7.5m2.5 3a3 3 0 0 0-4 0L6.5 14a3 3 0 0 0 4.25 4.25l1.75-1.75",
  key: "M15.5 15a4.5 4.5 0 1 0-4.17-6.2L4 16.1V20h3.9l1.6-1.6v-2h2l1.4-1.4m4.1-4.5h.02",
  shield: "M12 22c4-2 7-5 7-10V5l-7-3-7 3v7c0 5 3 8 7 10Zm-3-10 2 2 4-4",
  logout: "M10 17l5-5-5-5m5 5H3m9-8h6a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-6",
  plus: "M12 5v14M5 12h14",
  search: "M10.8 17.3a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13Zm4.7-1.8 4 4",
  sliders: "M4 7h3m4 0h9M4 17h9m4 0h3M7 5v4m4-4v4m2 6v4m4-4v4",
  users: "M16 21v-2a3 3 0 0 0-3-3H7a3 3 0 0 0-3 3v2m6-9a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm10 9v-2a3 3 0 0 0-2-2.8M16 4.3a4 4 0 0 1 0 7.4",
  check: "m5 12 4 4L19 6",
  close: "m6 6 12 12M18 6 6 18",
  more: "M5 12h.02M12 12h.02M19 12h.02",
  edit: "m14 7 3 3m-12 9 4.5-1 9-9a2 2 0 0 0-3-3l-9 9L5 19Z",
  link: "M10 13.5a3 3 0 0 0 4 0l3.5-3.5a3 3 0 0 0-4.25-4.25L11.5 7.5m2.5 3a3 3 0 0 0-4 0L6.5 14a3 3 0 0 0 4.25 4.25l1.75-1.75",
  trash: "M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5",
  "chevron-down": "m6 9 6 6 6-6",
  "chevron-left": "m14 6-6 6 6 6",
  "chevron-right": "m10 6 6 6-6 6",
  "arrow-right": "M4 12h15m-6-6 6 6-6 6",
  "arrow-left": "M20 12H5m6-6-6 6 6 6",
  grid: "M5 5h5v5H5zm9 0h5v5h-5zM5 14h5v5H5zm9 0h5v5h-5z",
  lock: "M6 11h12v10H6zm2 0V7a4 4 0 0 1 8 0v4",
  plug: "M9 4v5m6-5v5M7 9h10v3a5 5 0 0 1-10 0V9Zm5 8v4",
  warning: "M12 9v4m0 4h.02M10.3 4.8 3.2 18A1.5 1.5 0 0 0 4.5 20h15a1.5 1.5 0 0 0 1.3-2L13.7 4.8a2 2 0 0 0-3.4 0Z",
  info: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20Zm0-11v5m0-8h.02",
  copy: "M9 9h11v11H9zM15 5V4H4v11h1",
  terminal: "M4 6h16v12H4zm3.5 4 2.5 2-2.5 2M12 14h4",
  clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20Zm0-15v5l3 2",
  code: "m9 6-6 6 6 6m6-12 6 6-6 6",
  activity: "M3 12h4l3-7 4 14 3-7h4",
  refresh: "M19.5 9a8 8 0 1 0 .4 5m-.4-9v4h-4",
  layers: "m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5",
  cloud: "M7 18a4 4 0 0 1-.7-8A6 6 0 0 1 18 11a3.5 3.5 0 0 1 0 7Z",
  database: "M20 6c0 1.7-3.6 3-8 3S4 7.7 4 6s3.6-3 8-3 8 1.3 8 3ZM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  "file-text": "M6 3h7l5 5v13H6V3Zm7 0v5h5M9 12h6m-6 4h6",
  folder: "M3 6h7l2 2h9v12H3V6Z",
  "git-branch": "M6 7v10M6 13h6a6 6 0 0 0 6-6M6 3a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm0 14a2 2 0 1 0 0 4 2 2 0 0 0 0-4ZM18 3a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z",
  globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM3 12h18M12 3a14 14 0 0 1 0 18m0-18a14 14 0 0 0 0 18",
  mail: "M3 5h18v14H3V5Zm0 1 9 7 9-7",
  server: "M4 4h16v6H4V4Zm0 10h16v6H4v-6ZM7 7h.02M7 17h.02M11 7h6m-6 10h6",
} as const;

defineProps<{ name: keyof typeof icons }>();
</script>

<template>
  <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
       :stroke-width="name === 'more' ? 2.8 : 1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
    <path :d="icons[name]" />
  </svg>
</template>

<style scoped>
.ui-icon {
  width: 1.15em;
  height: 1.15em;
  flex: none;
}
</style>
