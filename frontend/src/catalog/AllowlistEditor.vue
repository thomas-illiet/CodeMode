<script setup lang="ts">
import { reactive } from "vue";
import type { CatalogCreate } from "../api/client";

type Selector = CatalogCreate["allowed_tools"][number];
type SelectorType = "name" | "names" | "regex";
type Row = { id: number; type: SelectorType; value: string };

const selectors = defineModel<Selector[]>({ required: true });
let nextId = 0;

/** Normalizes an allowlist selector into an editable row. */
function toRow(selector: Selector): Row {
  const id = nextId++;
  if ("names" in selector && selector.names) return { id, type: "names", value: selector.names.join(", ") };
  if ("regex" in selector && selector.regex !== null && selector.regex !== undefined) return { id, type: "regex", value: selector.regex };
  return { id, type: "name", value: "name" in selector ? (selector.name ?? "") : "" };
}

const rows = reactive(selectors.value.map(toRow));

/** Serializes every editable selector row into the strict manifest object shape. */
function apply() {
  selectors.value = rows.map(({ type, value }) => {
    if (type === "names") return { names: value.split(",").map((name) => name.trim()) };
    if (type === "regex") return { regex: value };
    return { name: value.trim() };
  });
}

/** Removes one selector row and publishes the remaining selectors. */
function remove(index: number) {
  rows.splice(index, 1);
  apply();
}

/** Appends an empty exact-name selector and publishes the updated list. */
function add() {
  rows.push(toRow({ name: "" }));
  apply();
}

/** Changes a selector kind, resets its value, and publishes the new shape. */
function changeType(row: Row, event: Event) {
  const type = (event.target as HTMLSelectElement).value;
  if (type === "name" || type === "names" || type === "regex") {
    row.type = type;
    row.value = "";
    apply();
  }
}
</script>

<template>
  <fieldset class="allowlist">
    <legend>Allowed tools</legend>
    <p class="small">Use exact tool names, comma-separated groups, or a full-match regular expression.</p>
    <div v-for="(row, index) in rows" :key="row.id" class="grid-form selector-row">
      <label>Selector type
        <select :value="row.type" @change="changeType(row, $event)">
          <option value="name">Exact name</option>
          <option value="names">Group of names</option>
          <option value="regex">Regular expression</option>
        </select>
      </label>
      <label>{{ row.type === "regex" ? "Regular expression" : "Tool name or names" }}
        <input v-model="row.value" :placeholder="row.type === 'regex' ? '^get_[a-z_]+$' : 'get_issue'" :maxlength="row.type === 'regex' ? 512 : row.type === 'name' ? 96 : 9700" required @input="apply">
      </label>
      <button class="button button-danger" type="button" :aria-label="`Remove selector ${index + 1}`" @click="remove(index)">Remove</button>
    </div>
    <button type="button" class="button" :disabled="rows.length >= 100" @click="add">Add selector</button>
  </fieldset>
</template>
