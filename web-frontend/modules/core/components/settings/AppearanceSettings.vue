<template>
  <div>
    <h2 class="box__title">{{ $t('appearanceSettings.title') }}</h2>
    <ThemePicker />
  </div>
</template>

<script setup>
import ThemePicker from '@baserow/modules/core/components/settings/ThemePicker'
</script>
