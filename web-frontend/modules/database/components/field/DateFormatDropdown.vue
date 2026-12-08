<template>
  <Dropdown v-model="dateFormat" fixed-items>
    <DropdownItem
      :name="$t('fieldDateSubForm.dateFormatEuropean') + ' (20/02/2020)'"
      value="EU"
    />
    <DropdownItem
      :name="$t('fieldDateSubForm.dateFormatUS') + ' (02/20/2020)'"
      value="US"
    />
    <DropdownItem
      :name="$t('fieldDateSubForm.dateFormatISO') + ' (2020-02-20)'"
      value="ISO"
    />
  </Dropdown>
</template>

<script setup>
const dateFormat = defineModel({ type: String, required: true })
</script>
