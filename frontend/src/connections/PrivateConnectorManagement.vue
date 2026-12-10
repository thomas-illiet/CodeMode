<script setup lang="ts">
import { onMounted } from "vue";
import { privateConnectorsApi } from "../api/client";
import { useMutation } from "../api/useMutation";
import { useResource } from "../api/useResource";
import CatalogEditor from "../catalog/CatalogEditor.vue";
import DeleteConfirmation from "../components/DeleteConfirmation.vue";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import ModalDialog from "../components/ModalDialog.vue";

const props = defineProps<{ connectorId: string; label: string; action: "edit" | "delete" }>();
const emit = defineEmits<{ close: []; saved: [message: string] }>();
const { data: connector, error, loading, refresh } = useResource((signal) => privateConnectorsApi.get(props.connectorId, signal));
const { pending, error: deleteError, run } = useMutation();
onMounted(() => { void refresh(); });

/** Deletes the loaded private connector at its current revision and closes the flow. */
function deleteConnector() {
  const draft = connector.value;
  if (!draft) return;
  void run(() => privateConnectorsApi.delete(draft.id, draft.revision), () => {
    emit("saved", "Private MCP deleted.");
    emit("close");
  });
}
</script>

<template>
  <ModalDialog v-if="!connector" :title="label" @close="emit('close')">
    <LoadingStatus v-if="loading" label="Loading private MCP…" />
    <div v-if="error" class="stack compact">
      <Feedback :error="error" />
      <button class="button" type="button" @click="refresh()">Retry</button>
    </div>
  </ModalDialog>
  <CatalogEditor v-else-if="action === 'edit'" :draft="connector" private-mode @close="emit('close')" @saved="emit('saved', $event)" />
  <DeleteConfirmation
    v-else
    :title="`Delete ${connector.label}?`"
    description="The private MCP, its credentials, and its connection will be removed."
    action="Delete private MCP"
    :pending="pending"
    :error="deleteError"
    @close="emit('close')"
    @confirm="deleteConnector"
  />
</template>
