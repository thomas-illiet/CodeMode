<script setup lang="ts">
import { shallowRef, useId, useTemplateRef } from "vue";
import { connectionsApi } from "../api/client";
import { useMutation } from "../api/useMutation";
import Feedback from "../components/Feedback.vue";
import ModalDialog from "../components/ModalDialog.vue";
import UiIcon from "../components/UiIcon.vue";

const props = defineProps<{ connectorId: string; label: string; action: string; open: boolean }>();
const emit = defineEmits<{ close: []; saved: [] }>();
const dialog = useTemplateRef("dialog");
const formId = useId();
const token = shallowRef("");
const { pending, error, run } = useMutation();

/** Saves the personal token and closes the dialog after a successful request. */
function submit() {
  void run(() => connectionsApi.save(props.connectorId, token.value), () => {
    emit("saved");
    dialog.value?.close();
  });
}

/** Clears sensitive dialog state before notifying the parent that it closed. */
function close() {
  token.value = "";
  error.value = "";
  emit("close");
}
</script>

<template>
  <ModalDialog v-if="open" ref="dialog" :title="`${action} for ${label}`"
               description="Use a token issued for this service." :pending="pending" @close="close">
    <form :id="formId" class="stack compact" @submit.prevent="submit">
      <Feedback :error="error" />
      <label>Access token
        <input v-model="token" type="password" maxlength="8192" autocomplete="new-password" spellcheck="false" :disabled="pending" autofocus required>
      </label>
    </form>
    <template #footer>
      <button type="button" class="button" :disabled="pending" @click="dialog?.close()">Cancel</button>
      <button type="submit" class="button button-primary" :form="formId" :disabled="pending">
        <UiIcon name="check" /> {{ pending ? "Saving…" : "Save token" }}
      </button>
    </template>
  </ModalDialog>
</template>
