<script setup lang="ts">
import { nextTick, onBeforeUnmount, shallowRef, useId, useTemplateRef } from "vue";
import { connectionsApi } from "../api/client";
import { useMutation } from "../api/useMutation";
import Feedback from "../components/Feedback.vue";
import ModalDialog from "../components/ModalDialog.vue";
import SetupSteps from "../components/SetupSteps.vue";
import CredentialFields from "../credentials/CredentialFields.vue";
import { authenticationLabel, blankCredentials, serializeCredentials } from "../credentials/credentialInput";
import type { AuthenticationMethod } from "../credentials/credentialInput";

const props = defineProps<{ connectorId: string; label: string; action: string; method: AuthenticationMethod }>();
const emit = defineEmits<{ close: []; saved: [] }>();
const dialog = useTemplateRef("dialog");
const fieldsTitle = useTemplateRef<HTMLHeadingElement>("fieldsTitle");
const reviewTitle = useTemplateRef<HTMLHeadingElement>("reviewTitle");
const formId = useId();
const steps = ["Credentials", "Review"] as const;
const step = shallowRef(0);
const credentials = shallowRef(blankCredentials());
const { pending, error, run } = useMutation();

onBeforeUnmount(() => { credentials.value = blankCredentials(); });

/** Activates and focuses the requested credential review step. */
async function showStep(index: number) {
  step.value = index;
  error.value = "";
  await nextTick();
  (index === 0 ? fieldsTitle.value : reviewTitle.value)?.focus();
}

/** Advances to review or serializes, verifies, and saves the credentials. */
function submit() {
  if (step.value === 0) {
    void showStep(1);
    return;
  }
  void run(async () => {
    const body = await serializeCredentials(props.method, credentials.value);
    await connectionsApi.saveCredentials(props.connectorId, body);
  }, () => {
    emit("saved");
    dialog.value?.close();
  });
}
</script>

<template>
  <ModalDialog ref="dialog" :title="`${action} for ${label}`" :pending="pending" @close="emit('close')">
    <SetupSteps :steps="steps" :active="step" />
    <form :id="formId" class="stack compact" @submit.prevent="submit">
      <Feedback :error="error" />
      <fieldset v-show="step === 0" class="credential-step" :disabled="pending || step !== 0">
        <h3 ref="fieldsTitle" tabindex="-1">{{ authenticationLabel(method) }}</h3>
        <CredentialFields v-model="credentials" :method="method" />
      </fieldset>
      <div v-show="step === 1" class="credential-review">
        <h3 ref="reviewTitle" tabindex="-1">Review your access</h3>
        <p>{{ authenticationLabel(method) }} for {{ label }}.</p>
        <p class="small">The portal checks your credentials before saving them. You can enable the connection separately from My connections.</p>
      </div>
    </form>
    <template #footer>
      <button type="button" class="button" :disabled="pending" @click="dialog?.close()">Cancel</button>
      <button v-if="step === 1" type="button" class="button" :disabled="pending" @click="showStep(0)">Back</button>
      <button type="submit" class="button button-primary" :form="formId" :disabled="pending">{{ step === 0 ? "Continue" : (pending ? "Checking…" : "Verify and save") }}</button>
    </template>
  </ModalDialog>
</template>

<style scoped>
.credential-step, .credential-review { display: grid; gap: .75rem; min-width: 0; margin: 0; padding: 0; border: 0; }
.credential-step h3:focus, .credential-review h3:focus { outline: none; }
</style>
