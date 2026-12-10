<script setup lang="ts">
import PortalGrid from "./PortalGrid.vue";
import UiIcon from "./UiIcon.vue";

const features = [
  {
    icon: "connections",
    title: "Connect your services",
    description: "Set up credentials and enable the MCP servers you need.",
  },
  {
    icon: "sliders",
    title: "Choose your tools",
    description: "Decide which tools your clients can discover and use.",
  },
  {
    icon: "key",
    title: "Manage client access",
    description: "Create and revoke MCP tokens from the portal.",
  },
] as const;
</script>

<template>
  <aside class="sign-in-product" aria-labelledby="sign-in-product-title">
    <PortalGrid variant="product" />
    <header class="product-intro">
      <h2 id="sign-in-product-title" class="product-title">Your tools, one place.</h2>
      <p>Code Mode connects your tools to compatible clients through the Model Context Protocol.</p>
    </header>
    <ul class="product-features" role="list">
      <li v-for="feature in features" :key="feature.title" class="product-feature">
        <span class="product-icon"><UiIcon :name="feature.icon" /></span>
        <div>
          <h3>{{ feature.title }}</h3>
          <p>{{ feature.description }}</p>
        </div>
      </li>
    </ul>
  </aside>
</template>

<style scoped>
.sign-in-product {
  position: relative;
  isolation: isolate;
  display: grid;
  align-content: center;
  gap: 1.6rem;
  min-width: 0;
  overflow: hidden;
  padding: var(--sign-in-panel-padding);
  color: #f0fff8;
  background:
    radial-gradient(ellipse at 2% 1%, #245e4a, transparent 70%),
    radial-gradient(ellipse at 100% 100%, #254e64, transparent 68%),
    #102923;
}

.sign-in-product::after {
  content: "";
  position: absolute;
  inset: auto -65% -78% auto;
  z-index: -1;
  width: 130%;
  aspect-ratio: 1;
  border: 1px solid #a7e4dc31;
  border-radius: 45%;
  box-shadow: 0 0 0 24px #a7e4dc12, 0 0 0 48px #a7e4dc0b;
  pointer-events: none;
  transform: rotate(-24deg);
}

.product-intro { display: grid; gap: .75rem; }
.product-title {
  font-size: clamp(1.3rem, 3.4vw, 2.25rem);
  line-height: 1.12;
  letter-spacing: -.042em;
}
.product-intro p { max-width: 34ch; color: #d3ebe1; }
.product-features { display: grid; gap: .95rem; padding: 0; list-style: none; }
.product-feature {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: start;
  gap: .72rem;
}
.product-icon {
  display: grid;
  place-items: center;
  width: 2.4rem;
  aspect-ratio: 1;
  border: 1px solid #a7e4ce40;
  border-radius: 10px;
  color: #c1f0d8;
  background: #e3fff014;
}
.product-feature h3 { font-size: .95rem; letter-spacing: 0; }
.product-feature p { margin-block-start: .22rem; color: #d3ebe1; font-size: .85rem; }

@media (max-width: 720px) {
  .sign-in-product { gap: 1.2rem; }
}
</style>
