<template>
  <TemplatesAdminTable />
</template>

<script setup>
import { useHead } from '#imports'
import TemplatesAdminTable from '@baserow/modules/core/components/admin/templates/TemplatesAdminTable'

definePageMeta({
  layout: 'app',
  middleware: 'staff',
})

const { $i18n } = useNuxtApp()
useHead({ title: $i18n.t('templatesAdmin.title') })
</script>
