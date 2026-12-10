<script setup lang="ts">
import { onMounted, onUnmounted, useTemplateRef } from "vue";
import UiIcon from "../components/UiIcon.vue";

defineProps<{ label: string }>();

const menu = useTemplateRef<HTMLDetailsElement>("menu");
const trigger = useTemplateRef<HTMLElement>("trigger");

/** Closes the row action menu and optionally restores trigger focus. */
function close(restoreFocus: boolean) {
  if (!menu.value?.open) return;
  menu.value.open = false;
  if (restoreFocus) trigger.value?.focus();
}

/** Stops Escape propagation and closes an open row action menu. */
function escape(event: KeyboardEvent) {
  if (!menu.value?.open) return;
  event.preventDefault();
  event.stopPropagation();
  close(true);
}

/** Closes the menu after an enabled action button is selected. */
function action(event: MouseEvent) {
  if (event.target instanceof Element && event.target.closest("button:not(:disabled)")) {
    close(true);
  }
}

/** Closes the menu after a pointer press outside its details element. */
function outside(event: PointerEvent) {
  if (event.target instanceof Node && !menu.value?.contains(event.target)) close(false);
}

/** Closes the menu when keyboard focus leaves its details element. */
function focusOutside(event: FocusEvent) {
  if (event.relatedTarget instanceof Node && !menu.value?.contains(event.relatedTarget)) {
    close(false);
  }
}

onMounted(() => document.addEventListener("pointerdown", outside));
onUnmounted(() => document.removeEventListener("pointerdown", outside));
</script>

<template>
  <details
    ref="menu"
    class="admin-actions"
    name="admin-row-actions"
    @keydown.esc="escape"
    @focusout="focusOutside"
  >
    <summary ref="trigger" class="button button-quiet admin-actions-trigger" :aria-label="label">
      <UiIcon name="more" />
    </summary>
    <div class="admin-actions-menu" @click.capture="action">
      <slot />
    </div>
  </details>
</template>

<style scoped>
.admin-actions { position: relative; }

.admin-actions-trigger {
  display: grid;
  place-items: center;
  width: 2.5rem;
  padding: 0;
  list-style: none;
  border-color: var(--border);
}

.admin-actions-trigger .ui-icon { width: 1.15rem; height: 1.15rem; }
.admin-actions-trigger::-webkit-details-marker { display: none; }
.admin-actions[open] .admin-actions-trigger { background-color: var(--soft); }

.admin-actions-menu {
  position: absolute;
  z-index: 3;
  inset: calc(100% + .35rem) 0 auto auto;
  display: grid;
  gap: .12rem;
  min-width: max-content;
  max-width: min(16rem, calc(100vw - 3rem));
  padding: .3rem;
  border: 1px solid var(--border);
  border-radius: .75rem;
  background-color: var(--surface);
  box-shadow: 0 .4rem 1.65rem #12282019;
}

.admin-actions-menu :slotted(button) {
  display: flex;
  align-items: center;
  gap: .5rem;
  min-height: 2.35rem;
  padding: .375rem .625rem;
  border: 0;
  border-radius: .4rem;
  background: transparent;
  color: var(--ink);
  font-size: .86rem;
  text-align: start;
}

.admin-actions-menu :slotted(button:hover:enabled) { background-color: var(--soft); }
.admin-actions-menu :slotted(.admin-menu-danger) { color: var(--danger); }
.admin-actions-menu :slotted(.admin-menu-danger:hover:enabled) { background-color: var(--danger-soft); }
</style>
