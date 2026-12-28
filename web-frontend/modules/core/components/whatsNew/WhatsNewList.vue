<template>
  <ul class="whats-new-list">
    <li v-for="item in items" :key="item.title" class="whats-new-list__item">
      <span class="whats-new-list__icon" aria-hidden="true">
        <i :class="products[item.product].icon"></i>
      </span>
      <div>
        <div class="whats-new-list__title">{{ $t(item.title) }}</div>
        <p class="whats-new-list__description">{{ $t(item.description) }}</p>
        <ButtonText
          v-if="item.docsUrl"
          tag="a"
          :href="item.docsUrl"
          target="_blank"
          rel="noopener noreferrer"
          icon="iconoir-nav-arrow-right"
          >{{ $t('whatsNew.learnMore') }}</ButtonText
        >
      </div>
    </li>
  </ul>
</template>

<script setup>
import { WHATS_NEW_PRODUCTS as products } from '@baserow/modules/core/whatsNew'

defineProps({
  /** Features or `also` items of `WHATS_NEW_RELEASES`. */
  items: { type: Array, required: true },
})
</script>
