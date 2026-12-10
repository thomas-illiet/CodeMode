<script setup lang="ts">
import { computed, nextTick, shallowRef, useId, useTemplateRef, watch } from "vue";
import type { CatalogCreate } from "../api/client";
import UiIcon from "../components/UiIcon.vue";

type ConnectorIcon = NonNullable<CatalogCreate["icon"]>;

const icon = defineModel<ConnectorIcon | null>({ required: true });
const labelId = useId();
const selectionId = useId();
const dropdownId = useId();
const picker = useTemplateRef<HTMLFieldSetElement>("picker");
const trigger = useTemplateRef<HTMLButtonElement>("trigger");
const search = useTemplateRef<HTMLInputElement>("search");
const options = useTemplateRef<HTMLDivElement>("options");
const expanded = shallowRef(false);
const query = shallowRef("");
const details = {
  activity: { label: "Activity", keywords: "monitoring metrics pulse status health" },
  clock: { label: "Clock", keywords: "time history schedule calendar heure" },
  cloud: { label: "Cloud", keywords: "hosting infrastructure cloud storage" },
  code: { label: "Code", keywords: "development programming API brackets" },
  database: { label: "Database", keywords: "data storage SQL PostgreSQL MySQL base de données" },
  "file-text": { label: "File", keywords: "document text report wiki fichier" },
  folder: { label: "Folder", keywords: "directory files storage dossier" },
  "git-branch": { label: "Git branch", keywords: "repository dépôt branche GitHub GitLab Bitbucket version" },
  globe: { label: "Globe", keywords: "web internet network world public réseau" },
  grid: { label: "Grid", keywords: "apps catalog dashboard tiles" },
  key: { label: "Key", keywords: "token credentials password login clé" },
  layers: { label: "Layers", keywords: "stack platform packages architecture" },
  link: { label: "Link", keywords: "connection URL integration lien" },
  lock: { label: "Lock", keywords: "private encryption security verrou" },
  mail: { label: "Mail", keywords: "email envelope inbox messages courrier" },
  plug: { label: "Plug", keywords: "connector connection integration power prise" },
  server: { label: "Server", keywords: "host remote infrastructure machine serveur" },
  shield: { label: "Shield", keywords: "security protected compliance TLS sécurité" },
  terminal: { label: "Terminal", keywords: "command CLI shell console ligne de commande" },
  users: { label: "Users", keywords: "team people group accounts utilisateurs" },
} satisfies Record<ConnectorIcon, { label: string; keywords: string }>;
const automatic = { value: null, label: "Automatic", keywords: "default auto défaut" };

/** Normalizes icon search text for accent-insensitive matching. */
function normalize(value: string) {
  return value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
}

const choices = [
  automatic,
  ...(Object.keys(details) as ConnectorIcon[]).map((value) => ({ value, ...details[value] })),
].map((choice) => ({
  ...choice,
  searchText: normalize(`${choice.label} ${choice.value ?? ""} ${choice.keywords}`),
}));
const visibleChoices = computed(() => {
  const terms = normalize(query.value).split(/\s+/).filter(Boolean);
  return choices.filter((choice) => terms.every((term) => choice.searchText.includes(term)));
});
const selectedLabel = computed(() => icon.value === null ? automatic.label : details[icon.value].label);

/** Collapses the icon choices and clears their search query. */
function closeDropdown() {
  expanded.value = false;
  query.value = "";
}

/** Toggles the icon choices and focuses search when opening them. */
async function toggleDropdown() {
  if (expanded.value) {
    closeDropdown();
    return;
  }
  expanded.value = true;
  await nextTick();
  search.value?.focus();
}

/** Selects an icon, closes the choices, and restores trigger focus. */
function selectIcon(value: ConnectorIcon | null) {
  icon.value = value;
  closeDropdown();
  trigger.value?.focus();
}

/** Handles Escape by closing the icon choices and restoring trigger focus. */
function dismissDropdown(event: KeyboardEvent) {
  if (!expanded.value || event.isComposing) return;
  event.preventDefault();
  event.stopPropagation();
  closeDropdown();
  trigger.value?.focus();
}

/** Closes the icon choices when focus or a pointer moves outside the picker. */
function closeOutside(target: EventTarget | null) {
  if (expanded.value && target instanceof Node && !picker.value?.contains(target)) {
    closeDropdown();
  }
}

watch(expanded, (open, _previous, onCleanup) => {
  if (!open) return;
  /** Forwards an outside pointer target to the picker dismissal logic. */
  const outsideClick = (event: PointerEvent) => closeOutside(event.target);
  document.addEventListener("pointerdown", outsideClick);
  onCleanup(() => document.removeEventListener("pointerdown", outsideClick));
});

/** Focuses the first or last visible icon choice. */
function focusOption(edge: "first" | "last") {
  options.value?.querySelector<HTMLButtonElement>(`button:${edge}-child`)?.focus();
}

/** Moves keyboard focus to the adjacent icon choice with edge wrapping. */
function moveOption(event: KeyboardEvent, direction: "next" | "previous") {
  const node = event.currentTarget as HTMLButtonElement;
  const sibling = direction === "next" ? node.nextElementSibling : node.previousElementSibling;
  if (sibling instanceof HTMLButtonElement) sibling.focus();
  else focusOption(direction === "next" ? "first" : "last");
}

/** Prevents navigation keys from closing search while text composition is inactive. */
function keepSearchOpen(event: KeyboardEvent) {
  if (!event.isComposing) event.preventDefault();
}
</script>

<template>
  <fieldset ref="picker" class="icon-picker" @keydown.esc="dismissDropdown" @focusout="closeOutside($event.relatedTarget)">
    <legend :id="labelId">MCP icon</legend>
    <button
      ref="trigger"
      class="button icon-trigger"
      type="button"
      :aria-expanded="expanded"
      :aria-controls="expanded ? dropdownId : undefined"
      :aria-labelledby="`${labelId} ${selectionId}`"
      @click="toggleDropdown"
    >
      <UiIcon :name="icon ?? 'sliders'" />
      <span :id="selectionId">{{ selectedLabel }}</span>
      <UiIcon class="icon-chevron" name="chevron-down" />
    </button>
    <div v-if="expanded" :id="dropdownId" class="icon-dropdown">
      <label class="icon-search">
        <span class="sr-only">Search icons</span>
        <UiIcon name="search" />
        <input
          ref="search"
          v-model="query"
          type="search"
          placeholder="Search icons"
          maxlength="120"
          autocomplete="off"
          @keydown.enter="keepSearchOpen"
          @keydown.down.prevent="focusOption('first')"
          @keydown.up.prevent="focusOption('last')"
        >
      </label>
      <div v-if="visibleChoices.length" ref="options" class="icon-choices">
        <button
          v-for="(choice, index) in visibleChoices"
          :key="choice.label"
          type="button"
          class="icon-option"
          :aria-pressed="icon === choice.value"
          :tabindex="index === 0 ? 0 : -1"
          @click="selectIcon(choice.value)"
          @keydown.down.prevent="moveOption($event, 'next')"
          @keydown.up.prevent="moveOption($event, 'previous')"
          @keydown.home.prevent="focusOption('first')"
          @keydown.end.prevent="focusOption('last')"
        >
          <UiIcon :name="choice.value ?? 'sliders'" />
          <span>{{ choice.label }}</span>
          <UiIcon v-if="icon === choice.value" class="icon-check" name="check" />
        </button>
      </div>
      <p v-else class="icon-empty small" role="status">No icons match your search.</p>
    </div>
  </fieldset>
</template>

<style scoped>
.icon-picker { min-width: 0; margin: 0; padding: 0; border: 0; }
.icon-picker legend { padding: 0; margin-bottom: .35rem; font-size: .85rem; font-weight: 630; }
.icon-trigger { width: 100%; justify-content: flex-start; color: var(--ink); }
.icon-trigger .ui-icon { color: var(--green); }
.icon-chevron { margin-inline-start: auto; }
.icon-trigger[aria-expanded="true"] .icon-chevron { rotate: 180deg; }
.icon-dropdown {
  margin-block-start: .35rem;
  padding: .5rem;
  border: 1px solid var(--border);
  border-radius: .65rem;
  background: var(--surface);
  box-shadow: 0 .4rem 1rem #13282014;
}
.icon-search { position: relative; }
.icon-search input { padding-inline-start: 2rem; }
.icon-search .ui-icon { position: absolute; inset-inline-start: .7rem; inset-block-start: 50%; translate: 0 -50%; color: var(--muted); pointer-events: none; }
.icon-choices {
  display: grid;
  gap: .15rem;
  max-block-size: 12.5rem;
  overflow: auto;
  margin-block-start: .35rem;
  padding: .2rem;
}
.icon-empty { padding: .65rem .25rem .25rem; }
.icon-option {
  display: flex;
  align-items: center;
  gap: .65rem;
  min-height: 2.45rem;
  padding: .45rem .65rem;
  border: 0;
  border-radius: .55rem;
  background: var(--surface);
  color: var(--ink);
  text-align: start;
  font-size: .88rem;
}
.icon-option:hover { background: var(--surface-muted); }
.icon-option[aria-pressed="true"] { color: var(--green); background: var(--soft); }
.icon-option:focus-visible { outline-offset: -2px; }
.icon-check { margin-inline-start: auto; }
</style>
