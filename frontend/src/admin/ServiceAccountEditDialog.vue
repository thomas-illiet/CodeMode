<script setup lang="ts">
import { shallowRef, useTemplateRef } from "vue";
import type { AdminServiceAccount } from "../api/client";
import Feedback from "../components/Feedback.vue";
import ModalDialog from "../components/ModalDialog.vue";

const props = defineProps<{ account: AdminServiceAccount; pending: boolean; error?: string }>();
const emit = defineEmits<{ close: []; save: [displayName: string] }>();
const dialog = useTemplateRef<InstanceType<typeof ModalDialog>>("dialog");
const displayName = shallowRef(props.account.display_name);

/** Emits the trimmed display name entered for the service account. */
function save() {
  emit("save", displayName.value.trim());
}
</script>

<template>
  <ModalDialog
    ref="dialog"
    :title="`Edit ${account.display_name || account.login}`"
    :description="`Login: ${account.login}`"
    :pending="pending"
    @close="emit('close')"
  >
    <Feedback :error="error" />
    <form id="service-account-edit-form" class="grid-form" @submit.prevent="save">
      <label>Display name
        <input v-model="displayName" maxlength="80" autocomplete="off" required autofocus>
      </label>
    </form>
    <template #footer>
      <button class="button" type="button" :disabled="pending" @click="dialog?.close()">Cancel</button>
      <button class="button button-primary" type="submit" form="service-account-edit-form" :disabled="pending">
        {{ pending ? "Saving…" : "Save display name" }}
      </button>
    </template>
  </ModalDialog>
</template>
