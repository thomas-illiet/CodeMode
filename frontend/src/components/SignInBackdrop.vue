<script setup lang="ts">
import { shallowRef } from "vue";
import PortalGrid from "./PortalGrid.vue";

const paused = shallowRef(false);
</script>

<template>
  <div class="sign-in-backdrop" :class="{ 'sign-in-backdrop--paused': paused }" aria-hidden="true">
    <span class="aurora aurora--mint"></span>
    <span class="aurora aurora--blue"></span>
    <PortalGrid variant="sign-in" />
    <span class="backdrop-contours"></span>
  </div>
  <button class="motion-control" type="button" @click="paused = !paused">
    {{ paused ? "Resume animation" : "Pause animation" }}
  </button>
</template>

<style scoped>
.sign-in-backdrop {
  position: absolute;
  inset: 0;
  z-index: -1;
  overflow: hidden;
  pointer-events: none;
  background:
    radial-gradient(ellipse at 8% 32%, #16463c, transparent 54%),
    radial-gradient(ellipse at 98% 90%, #253d56, transparent 53%),
    linear-gradient(145deg, #102720, #081c1d 60%, #12293b);
}

.aurora {
  position: absolute;
  width: max(58rem, 95vw);
  height: clamp(19rem, 39vw, 37rem);
  border-radius: 50%;
}

.aurora--mint {
  inset: 3% auto auto -31%;
  background: radial-gradient(ellipse at center, #5cd7a675, #149e8059 34%, transparent 70%);
  transform: rotate(-24deg);
  animation: mint-drift 16s ease-in-out infinite alternate;
}

.aurora--blue {
  inset: auto -31% -9% auto;
  background: radial-gradient(ellipse at center, #80b7e864, #3878c24d 34%, transparent 70%);
  transform: rotate(-28deg);
  animation: blue-drift 19s ease-in-out infinite alternate;
}

.backdrop-contours {
  position: absolute;
  inset: auto -21% -44% auto;
  width: max(42rem, 70vw);
  height: max(38rem, 59vw);
  border: 1px solid #b6e1e449;
  border-radius: 45%;
  box-shadow: 0 0 0 28px #b6e1e424, 0 0 0 56px #b6e1e419, 0 0 0 84px #b6e1e410;
  transform: rotate(-32deg);
}

.motion-control {
  position: absolute;
  inset-block-start: .9rem;
  inset-inline-end: max(1.25rem, calc((100% - 1150px) / 2));
  z-index: 1;
  min-height: 2.75rem;
  padding: .35rem .7rem;
  border: 1px solid #b9e8d855;
  border-radius: 9px;
  color: #e6f5ee;
  background: #102a25;
  font-size: .79rem;
  font-weight: 580;
}
.motion-control:hover { background: #204139; }
.motion-control:focus-visible { outline-color: #b6e5c4; }
.sign-in-backdrop--paused .aurora { animation-play-state: paused; }

@keyframes mint-drift {
  from { transform: translate(-6%, -6%) rotate(-24deg) scale(.96); }
  to { transform: translate(17%, 19%) rotate(-13deg) scale(1.19); }
}

@keyframes blue-drift {
  from { transform: translate(9%, 4%) rotate(-28deg) scale(.94); }
  to { transform: translate(-17%, -15%) rotate(-43deg) scale(1.12); }
}

@media (max-width: 760px), (max-height: 360px) {
  .motion-control { inset-block-start: .45rem; }
  .aurora--mint { inset-inline-start: -100%; }
  .aurora--blue { inset-inline-end: -105%; }
}

@media (prefers-reduced-motion: reduce) {
  .aurora { animation: none; }
  .motion-control { display: none; }
}

@media (forced-colors: active) {
  .sign-in-backdrop, .motion-control { display: none; }
}
</style>
