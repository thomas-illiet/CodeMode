<script setup lang="ts">
import { computed, onMounted, onUnmounted, shallowRef, useId, watch } from "vue";
import { usageApi } from "../api/client";
import type { UsagePeriod, UsageReport, UsageScope } from "../api/client";
import { useResource } from "../api/useResource";
import Feedback from "../components/Feedback.vue";
import LoadingStatus from "../components/LoadingStatus.vue";
import UiIcon from "../components/UiIcon.vue";
import UsageTrend from "./UsageTrend.vue";

type UsageLoader = (days: UsagePeriod, signal: AbortSignal) => Promise<UsageReport>;

const props = withDefaults(defineProps<{
  scope?: UsageScope;
  load?: UsageLoader;
  embedded?: boolean;
}>(), { scope: "self", load: undefined, embedded: false });
const periodId = useId();
const days = shallowRef<UsagePeriod>(30);
const clock = shallowRef(Date.now());
const { data, error, loading, refresh } = useResource((signal) =>
  props.load ? props.load(days.value, signal) : usageApi.get(props.scope, days.value, signal),
);
const integer = new Intl.NumberFormat("en");
const percentage = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
const utcTime = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" });
const updated = computed(() => data.value?.updated_at ? new Date(data.value.updated_at) : undefined);
const delayed = computed(() => updated.value !== undefined && clock.value - updated.value.getTime() > 150_000);
const cards = computed(() => {
  const totals = data.value?.totals;
  if (!totals) return [];
  return [
    { label: "Upstream calls", value: integer.format(totals.calls) },
    {
      label: "Success rate",
      value: totals.success_rate === null ? "—" : percentage.format(totals.success_rate),
      detail: `${integer.format(totals.successes)} successful calls`,
    },
    {
      label: "Average duration",
      value: totals.average_duration_ms === null ? "—" : `${integer.format(totals.average_duration_ms)} ms`,
    },
    { label: "Errors", value: integer.format(totals.errors) },
    { label: "Timeouts", value: integer.format(totals.timeouts) },
    { label: "Cancellations", value: integer.format(totals.cancellations) },
  ];
});

watch([() => props.scope, () => props.load, days], () => { void refresh(true); }, { immediate: true });

let timer: number | undefined;
onMounted(() => {
  timer = window.setInterval(() => {
    clock.value = Date.now();
    if (!document.hidden && !loading.value) void refresh();
  }, 30_000);
});
onUnmounted(() => window.clearInterval(timer));
</script>

<template>
  <section class="usage-dashboard">
    <header class="usage-header" :class="{ 'usage-header-embedded': embedded, 'workspace-heading': !embedded && scope !== 'global' }">
      <div v-if="!embedded">
        <component :is="scope === 'global' ? 'h2' : 'h1'">
          {{ scope === "global" ? "Global usage" : "My usage" }}
        </component>
        <p>Daily activity across MCP tools · UTC</p>
      </div>
      <div class="period">
        <label :for="periodId">Period</label>
        <select :id="periodId" v-model="days">
          <option :value="7">Last 7 days</option>
          <option :value="30">Last 30 days</option>
          <option :value="90">Last 90 days</option>
        </select>
      </div>
    </header>

    <div v-if="error" class="usage-feedback">
      <Feedback :error="error" />
      <button class="button" type="button" @click="refresh()"><UiIcon name="refresh" /> Retry</button>
    </div>
    <LoadingStatus v-if="loading && !data" label="Loading usage…" />

    <template v-if="data">
      <dl class="usage-overview" aria-label="Period totals">
        <div v-for="card in cards" :key="card.label" class="panel usage-card">
          <dt>{{ card.label }}</dt>
          <dd>{{ card.value }}</dd>
          <dd v-if="card.detail" class="small card-detail">{{ card.detail }}</dd>
        </div>
      </dl>
      <UsageTrend :series="data.series" />
      <footer class="usage-freshness small">
        <span v-if="data.totals.pending_admissions">
          Admissions awaiting an outcome · {{ integer.format(data.totals.pending_admissions) }}
        </span>
        <span v-if="updated" :class="{ delayed }">
          {{ delayed ? "Ingestion delayed · " : "" }}Updated {{ utcTime.format(updated) }} UTC
        </span>
        <span v-else>Waiting for the first ingestion update</span>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.usage-dashboard { display: grid; gap: 1.15rem; min-width: 0; }
.usage-header { display: flex; flex-wrap: wrap; align-items: end; justify-content: space-between; gap: .75rem; }
.usage-header-embedded { justify-content: flex-end; }
.usage-header p { color: var(--muted); margin-top: .25rem; }
.period { display: grid; gap: .35rem; min-width: 9.5rem; }
.usage-feedback { display: flex; flex-wrap: wrap; align-items: center; gap: .65rem; }
.usage-overview { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .65rem; margin: 0; }
.usage-card { display: grid; align-content: start; gap: .3rem; padding: 1rem; }
.usage-card dt { color: var(--muted); font-weight: 600; font-size: .86rem; }
.usage-card dd { margin: 0; font-size: clamp(1.2rem, 3vw, 1.8rem); font-variant-numeric: tabular-nums; font-weight: 680; overflow-wrap: anywhere; }
.usage-card .card-detail { font-size: .82rem; font-weight: 400; }
.usage-freshness { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .55rem; }
.delayed { color: var(--danger); }
@media (max-width: 580px) {
  .usage-overview { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .usage-card { padding: .8rem; }
}
</style>
