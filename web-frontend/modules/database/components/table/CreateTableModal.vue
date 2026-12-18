<template>
  <Modal
    ref="modal"
    :can-close="!uploadingBeforeJobCreated"
    @show="onShow"
    @hidden="$refs.createComponent?.hide()"
  >
    <template #content>
      <div class="import-modal__header">
        <h2 class="import-modal__title">
          {{ $t('createTableModal.title') }}
        </h2>
      </div>

      <CreationForm
        :model-value="chosenType"
        kind="table"
        :workspace="database.workspace"
        :database="database"
        :disabled="importInProgress"
        :extra-options="importOptions"
        :manual-label="$t('createTableModal.newTable')"
        @update:model-value="setChosenType"
        @close="hide()"
      >
        <template #choices>
          <DataSyncTypeChoice
            v-for="instance in dataSyncTypes"
            :key="instance.type"
            :active="chosenType === instance.type"
            :data-sync-type="instance"
            :database="database"
            :disabled="importInProgress"
            @selected="!importInProgress && setChosenType(instance.type)"
          ></DataSyncTypeChoice>
        </template>
        <CreateTable
          v-if="isImporter"
          ref="createComponent"
          :chosen-type="chosenType"
          :database="database"
          @hide="hide()"
          @import-in-progress="importInProgress = $event"
          @uploading-before-job-created="uploadingBeforeJobCreated = $event"
        ></CreateTable>
        <CreateDataSync
          v-else
          ref="createComponent"
          :chosen-type="chosenType"
          :database="database"
          @hide="hide()"
          @import-in-progress="importInProgress = $event"
          @uploading-before-job-created="uploadingBeforeJobCreated = $event"
        ></CreateDataSync>
      </CreationForm>
    </template>
  </Modal>
</template>

<script>
import CreationForm from '@baserow/modules/core/components/application/CreationForm'
import modal from '@baserow/modules/core/mixins/modal'
import CreateTable from '@baserow/modules/database/components/table/CreateTable'
import CreateDataSync from '@baserow/modules/database/components/table/CreateDataSync'
import DataSyncTypeChoice from '@baserow/modules/database/components/dataSync/DataSyncTypeChoice.vue'
import {
  FileImportJobType,
  SyncDataSyncTableJobType,
} from '@baserow/modules/database/jobTypes'

export default {
  name: 'CreateTableModal',
  components: { CreationForm, DataSyncTypeChoice, CreateTable, CreateDataSync },
  mixins: [modal],
  props: {
    database: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      chosenType: '',
      importInProgress: false,
      uploadingBeforeJobCreated: false,
    }
  },
  computed: {
    importOptions() {
      return Object.values(this.$registry.getAll('importer')).map((type) => ({
        value: type.type,
        label: type.getName(),
        icon: type.iconClass,
      }))
    },
    dataSyncTypes() {
      return this.$registry.getAll('dataSync')
    },
    isImporter() {
      return (
        this.chosenType === '' ||
        this.$registry.exists('importer', this.chosenType)
      )
    },
  },
  methods: {
    onShow() {
      const runningType = this.getRunningJobType()
      this.setChosenType(runningType || '')
    },
    getRunningJobType() {
      const jobs = this.$store.getters['job/getUnfinishedJobs']
      const databaseId = this.database.id

      // Check for a running file import (new table creation)
      const fileImport = jobs.find(
        (j) =>
          j.type === FileImportJobType.getType() &&
          j.table_id === null &&
          j.database_id === databaseId
      )
      if (fileImport) {
        const type = fileImport.importer_type || ''
        if (type && this.$registry.exists('importer', type)) {
          return type
        }
        return ''
      }

      // Check for a running data sync scoped to this database
      const dataSync = jobs.find(
        (j) =>
          j.type === SyncDataSyncTableJobType.getType() &&
          j.data_sync?.database_id === databaseId
      )
      if (dataSync) {
        const type = dataSync.data_sync?.type || ''
        if (type && this.$registry.exists('dataSync', type)) {
          return type
        }
        return ''
      }

      return null
    },
    setChosenType(type) {
      if (type === this.chosenType && type !== '') {
        return
      }
      this.chosenType = type
      this.$refs.createComponent?.reset()
    },
  },
}
</script>
