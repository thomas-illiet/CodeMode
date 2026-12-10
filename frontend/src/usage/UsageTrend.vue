<script setup lang="ts">
import { computed } from "vue";
import type { UsageReport } from "../api/client";

const props = defineProps<{ series: UsageReport["series"] }>();
const dayLabels = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", timeZone: "UTC" });
const numbers = new Intl.NumberFormat("en");
const maximum = computed(() => Math.max(1, ...props.series.map(({ calls }) => calls)));
const hasCalls = computed(() => props.series.some(({ calls }) => calls > 0));
const bars = computed(() => props.series.map((point) => ({
  day: point.day,
  label: dayLabels.format(new Date(point.day)),
  height: `${100 * point.calls / maximum.value}%`,
})));
const chartLabel = computed(() =>
  `Daily calls from ${bars.value[0]?.label} to ${bars.value.at(-1)?.label}. Peak ${numbers.format(maximum.value)} calls.`,
);
</script>

<template>
  <section class="panel trend">
    <h3>Daily calls</h3>
    <template v-if="hasCalls">
      <div class="plot" role="img" :aria-label="chartLabel">
        <span class="scale small" aria-hidden="true">{{ numbers.format(maximum) }}</span>
        <div class="bars" aria-hidden="true">
          <span
            v-for="bar in bars"
            :key="bar.day"
            class="bar"
            :style="{ height: bar.height }"
          />
        </div>
      </div>
      <div class="dates small" aria-hidden="true">
        <span>{{ bars[0]?.label }}</span>
        <span>{{ bars.at(-1)?.label }}</span>
      </div>
    </template>
    <p v-else class="small">No upstream calls in this period.</p>
  </section>
</template>

<style scoped>
.trend { display: grid; gap: .65rem; padding: 1rem; }
.plot { display: grid; grid-template-columns: 2.8rem minmax(0, 1fr); align-items: start; min-height: 9rem; }
.bars {
  display: flex;
  align-items: end;
  justify-content: stretch;
  gap: clamp(1px, .35vw, 5px);
  height: 9rem;
  padding-inline: .2rem;
  border-bottom: 1px solid var(--border);
  background: repeating-linear-gradient(to top, transparent 0 calc(25% - 1px), var(--border) calc(25% - 1px) 25%);
}
.bar { min-height: 1px; min-width: 0; flex: 1; background: var(--green); opacity: .7; border-radius: .2rem .2rem 0 0; }
.dates { display: flex; justify-content: space-between; margin-inline-start: 2.8rem; }
</style>
