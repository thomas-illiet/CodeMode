<script setup lang="ts">
import { shallowRef, useId, useTemplateRef } from "vue";
import { serviceAccountsApi } from "../api/client";
import type { IssuedServiceAccount } from "../api/client";
import { useMutation } from "../api/useMutation";
import Feedback from "../components/Feedback.vue";
import ModalDialog from "../components/ModalDialog.vue";

const emit = defineEmits<{ close: []; created: [issued: IssuedServiceAccount] }>();
const dialog = useTemplateRef<InstanceType<typeof ModalDialog>>("dialog");
const formId = useId();
const loginHintId = useId();
const accountLogin = shallowRef("");
const displayName = shallowRef("");
const { pending, error, run } = useMutation();

/** Closes the form and hands the issued password to the administrator after creation. */
function create() {
  void run(
    () => serviceAccountsApi.create(accountLogin.value.trim(), displayName.value.trim()),
    (issued) => {
      dialog.value?.close();
      emit("created", issued);
    },
  );
}
</script>

<template>
  <ModalDialog ref="dialog" title="Create service account" :pending="pending" @close="emit('close')">
    <Feedback :error="error" />
    <form :id="formId" class="grid-form" @submit.prevent="create">
      <label>Login
        <input
          v-model="accountLogin"
          minlength="3"
          maxlength="64"
          pattern="[a-z0-9][a-z0-9._\-]{2,63}"
          autocomplete="off"
          autocapitalize="none"
          spellcheck="false"
          :aria-describedby="loginHintId"
          :readonly="pending"
          required
          autofocus
        >
      </label>
      <p :id="loginHintId" class="small">
        Use 3–64 lowercase letters, numbers, dots, underscores, or hyphens. Start with a letter or number.
      </p>
      <label>Display name
        <input v-model="displayName" maxlength="80" autocomplete="off" :readonly="pending" required>
      </label>
    </form>
    <template #footer>
      <button class="button" type="button" :disabled="pending" @click="dialog?.close()">Cancel</button>
      <button class="button button-primary" type="submit" :form="formId" :disabled="pending">
        {{ pending ? "Creating…" : "Create service account" }}
      </button>
    </template>
  </ModalDialog>
</template>
