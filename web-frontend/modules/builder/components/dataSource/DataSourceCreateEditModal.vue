<template>
  <Modal ref="modal" wide @show="onShow" @hidden="onClosed">
    <h2 class="box__title">
      {{
        create
          ? $t('dataSourceCreateEditModal.createTitle')
          : $t('dataSourceCreateEditModal.editTitle')
      }}
    </h2>
    <div>
      <Error :error="error"></Error>

      <Alert v-if="isShared">
        {{ $t('dataSourceCreateEditModal.sharedWarning') }}
      </Alert>

      <DataSourceForm
        ref="dataSourceForm"
        :data-source="dataSource"
        :builder="builder"
        :page="dataSourcePage"
        :default-values="currentDefaultValues"
        :integrations="integrations"
        :create="create"
        :application-context-additions="{
          page: dataSourcePage,
          dataSource: dataSource,
        }"
        @values-changed="onValuesChanged"
        @submitted="onFormSubmit($event)"
        @saved="elementsOutdated = true"
      />

      <div class="actions">
        <ButtonText
          type="secondary"
          icon="iconoir-nav-arrow-left"
          @click.prevent="hide()"
        >
          {{ $t('action.back') }}
        </ButtonText>
        <Button
          size="large"
          :loading="loading"
          :disabled="submitIsDisabled"
          @click.prevent="$refs.dataSourceForm.submit()"
        >
          {{ create ? $t('action.create') : $t('action.save') }}
        </Button>
      </div>
    </div>

    <Modal ref="orderModal">
      <h2 class="box__title">{{ $t('dataRestrictions.reorderSources') }}</h2>
      <div v-auto-overflow-scroll class="data-source-context__order">
        <DataSourceList
          :page="dataSourcePage"
          :highlighted-id="highlightedId"
        />
      </div>
      <div class="actions">
        <ButtonText
          type="secondary"
          icon="iconoir-nav-arrow-left"
          button-type="button"
          @click="$refs.orderModal.hide()"
        >
          {{ $t('action.back') }}
        </ButtonText>
      </div>
    </Modal>
  </Modal>
</template>

<script>
import DataSourceForm from '@baserow/modules/builder/components/dataSource/DataSourceForm'
import DataSourceList from '@baserow/modules/builder/components/dataSource/DataSourceList'
import { mapActions } from 'vuex'
import _ from 'lodash'
import error from '@baserow/modules/core/mixins/error'
import modal from '@baserow/modules/core/mixins/modal'
import { ELEMENT_EVENTS } from '@baserow/modules/builder/enums'

export default {
  name: 'DataSourceCreateEditModal',
  components: { DataSourceForm, DataSourceList },

  mixins: [modal, error],
  provide() {
    // I know, it's not the page of the element but it's injected into the
    // ApplicationBuilderFormulaInput for data source loading states,
    // and we need the right page which can be in fact the data source page in this
    // case, so it works.
    // May be we could change the name of the elementPage but it would be only for
    // this exception.
    return {
      elementPage: this.dataSourcePage,
      showDataSourceOrder: this.showDataSourceOrder,
    }
  },
  inject: ['builder', 'currentPage'],
  props: {
    dataSourceId: { type: Number, required: false, default: null },
  },
  emits: ['updated', 'data-source-created'],
  data() {
    return {
      loading: false,
      highlightedId: null,
      changed: false,
      currentDefaultValues: {},
      heldPages: [],
      elementsOutdated: false,
    }
  },
  computed: {
    submitIsDisabled() {
      // The form can report a change while it mounts, before its ref is set.
      return (
        this.loading || !this.changed || this.$refs.dataSourceForm?.v$.$anyError
      )
    },
    dataSources() {
      return this.$store.getters['dataSource/getPageDataSources'](
        this.currentPage
      )
    },
    sharedPage() {
      return this.$store.getters['page/getSharedPage'](this.builder)
    },
    sharedDataSources() {
      return this.$store.getters['dataSource/getPageDataSources'](
        this.sharedPage
      )
    },
    allDataSources() {
      return [...this.dataSources, ...this.sharedDataSources]
    },
    create() {
      return !this.dataSourceId
    },
    isShared() {
      return !this.create && this.dataSource?.page_id === this.sharedPage.id
    },
    dataSource() {
      if (this.create) {
        return undefined
      }
      return this.allDataSources.find(({ id }) => id === this.dataSourceId)
    },
    integrations() {
      return this.$store.getters['integration/getUsableIntegrations'](
        this.builder
      )
    },
    // We don't use the provided page here because it depends on the data source being
    // edited. Sometimes it's the shared page.
    dataSourcePage() {
      if (!this.dataSource) {
        return this.currentPage
      }
      return this.$store.getters['page/getById'](
        this.builder,
        this.dataSource.page_id
      )
    },
    elements() {
      // This is used when we want to dispatch the data source update
      return [
        ...this.$store.getters['element/getElementsOrdered'](this.currentPage),
        ...this.$store.getters['element/getElementsOrdered'](this.sharedPage),
      ]
    },
  },
  watch: {
    dataSource(newValue) {
      this.currentDefaultValues = { ...this.dataSource }
    },
  },
  beforeUnmount() {
    this.onClosed()
  },
  methods: {
    ...mapActions({
      actionCreateDataSource: 'dataSource/create',
      actionUpdateDataSource: 'dataSource/update',
    }),
    /**
     * Makes the elements that use this data source fetch its data again.
     * Called right after a normal save. When a test saved the data source,
     * the call is postponed to `onClosed`, so several tests lead to a
     * single refresh once the modal is closed.
     */
    emitDataSourceUpdated() {
      if (!this.dataSource) {
        return
      }
      this.$store.dispatch('element/emitElementEvent', {
        event: ELEMENT_EVENTS.DATA_SOURCE_AFTER_UPDATE,
        elements: this.elements,
        dataSourceId: this.dataSource.id,
        builder: this.builder,
      })
    },
    showDataSourceOrder(id) {
      this.highlightedId = id
      this.$refs.orderModal.show()
    },
    onShow() {
      this.currentDefaultValues = { ...this.dataSource }
      if (!this.heldPages.length) {
        this.heldPages = [this.currentPage, this.sharedPage].filter(Boolean)
        this.heldPages.forEach((page) => {
          this.$store.dispatch(
            'dataSourceContent/holdPageDataSourceContentFetch',
            { page }
          )
        })
      }
    },
    /**
     * Called when the modal hides or unmounts. Safe to call more than once.
     */
    onClosed() {
      if (this.elementsOutdated) {
        this.elementsOutdated = false
        this.emitDataSourceUpdated()
      }
      this.heldPages.forEach((page) => {
        this.$store.dispatch(
          'dataSourceContent/releasePageDataSourceContentFetch',
          { page }
        )
      })
      this.heldPages = []
    },
    onValuesChanged(values) {
      if (!this.dataSourceId) {
        this.changed = true
        return
      }
      const differences = Object.entries(values).filter(
        ([key, value]) => !_.isEqual(value, this.dataSource[key])
      )

      if (differences.length) {
        this.currentDefaultValues = {
          ...this.currentDefaultValues,
          ...Object.fromEntries(differences),
        }
        this.changed = true
      }
    },
    async onFormSubmit(values) {
      this.loading = true
      this.hideError()
      let saved = false
      try {
        if (this.create) {
          const createdDataSource = await this.actionCreateDataSource({
            page: this.currentPage,
            values,
          })
          this.$emit('data-source-created', createdDataSource)
        } else {
          const differences = Object.fromEntries(
            Object.entries(values).filter(
              ([key, value]) => !_.isEqual(value, this.dataSource[key])
            )
          )

          if (Object.keys(differences).length === 0) {
            // Nothing to save, for instance because a test already saved the
            // changes. A refresh owed by that test is sent when the modal closes.
            this.$emit('updated', this.dataSource)
          } else {
            const updatedDataSource = await this.actionUpdateDataSource({
              page: this.dataSourcePage,
              dataSourceId: this.dataSource.id,
              values: differences,
            })
            this.$emit('updated', updatedDataSource)
            this.elementsOutdated = false
            this.emitDataSourceUpdated()
          }
          saved = true
        }
        this.changed = false
      } catch (error) {
        this.handleError(error)
      } finally {
        this.loading = false
        await this.$nextTick()
        this.$refs.dataSourceForm?.reset()
      }
      if (saved) {
        this.hide()
      }
    },
  },
}
</script>
