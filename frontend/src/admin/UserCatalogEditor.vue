<script setup lang="ts">
import { onMounted, useTemplateRef } from "vue";
import { adminApi } from "../api/client";
import { useResource } from "../api/useResource";
import CatalogEditor from "../catalog/CatalogEditor.vue";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import ModalDialog from "../components/ModalDialog.vue";

const props = defineProps<{ connectorId: string; label: string }>();
const emit = defineEmits<{ close: []; saved: [message: string] }>();
const dialog = useTemplateRef("loading-dialog");
const { data: connector, error, refresh } = useResource((signal) => adminApi.userConnector(props.connectorId, signal));

onMounted(() => { void refresh(); });
</script>

<template>
  <CatalogEditor
    v-if="connector"
    :draft="connector"
    :update-private="adminApi.updateUserConnector"
    @close="emit('close')"
    @saved="emit('saved', $event)"
  />
  <ModalDialog v-else ref="loading-dialog" :title="`Edit ${label}`" wide @close="emit('close')">
    <div v-if="error" class="stack compact">
      <Feedback :error="error" />
      <button class="button" type="button" @click="refresh()">Retry</button>
    </div>
    <LoadingStatus v-else label="Loading private MCP…" />
    <template #footer>
      <button type="button" class="button" @click="dialog?.close()">Cancel</button>
    </template>
  </ModalDialog>
</template>
