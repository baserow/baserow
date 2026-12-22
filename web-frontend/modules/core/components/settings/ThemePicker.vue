<template>
  <FormGroup :label="$t('themePicker.label')" small-label required>
    <div class="theme-picker" role="radiogroup">
      <div
        v-for="option in options"
        :key="option.value"
        class="theme-picker__option"
        :class="{ 'theme-picker__option--selected': theme === option.value }"
        @click="select(option.value)"
      >
        <div class="theme-picker__preview">
          <img
            v-if="option.value !== 'dark'"
            class="theme-picker__image"
            :src="lightImage"
            alt=""
          />
          <img
            v-if="option.value === 'dark'"
            class="theme-picker__image"
            :src="darkImage"
            alt=""
          />
          <div v-if="option.value === 'system'" class="theme-picker__half">
            <img class="theme-picker__image" :src="darkImage" alt="" />
          </div>
        </div>
        <div class="theme-picker__label">
          <Radio
            :value="option.value"
            :model-value="theme"
            @update:model-value="select"
            >{{ option.label }}</Radio
          >
        </div>
      </div>
    </div>
  </FormGroup>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import lightImage from '@baserow/modules/core/assets/images/theme-light.svg?url'
import darkImage from '@baserow/modules/core/assets/images/theme-dark.svg?url'
import { DEFAULT_THEME, getTheme, setTheme } from '@baserow/modules/core/theme'

/**
 * Picks the light, dark or system theme. The choice belongs to this browser, not
 * to the account, so it applies at once, with nothing to save.
 */
const { t } = useI18n()
const theme = ref(DEFAULT_THEME)

const options = computed(() => [
  { value: 'system', label: t('themePicker.system') },
  { value: 'light', label: t('themePicker.light') },
  { value: 'dark', label: t('themePicker.dark') },
])

onMounted(() => {
  theme.value = getTheme()
})

function select(value) {
  theme.value = value
  setTheme(value)
}
</script>
