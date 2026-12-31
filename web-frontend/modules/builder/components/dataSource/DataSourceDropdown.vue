<template>
  <div>
    <p v-show="modelValue === null" class="margin-bottom-1">
      <slot name="chooseValueState"></slot>
    </p>
    <Dropdown
      ref="dropdown"
      :value="modelValue"
      fixed-items
      :show-footer="!hasSections"
      class="data-source-dropdown"
      @input="$emit('update:modelValue', $event)"
    >
      <template v-if="hasSections">
        <DropdownSection :title="$t('dataSourceDropdown.thisPage')">
          <DropdownItem
            v-for="dataSource in localDataSources"
            :key="dataSource.id"
            :name="getDataSourceLabel(dataSource)"
            :value="dataSource.id"
            :image="getDataSourceImage(dataSource)"
          />
          <!--
            Adding belongs to this page's data sources. It isn't an item, so a
            search doesn't hide it: the section shows while nothing is searched,
            and during a search only when one of this page's data sources
            matches, like the shared ones.
          -->
          <li
            class="select__item select__item--no-options"
            :class="{ visible: !searchQuery }"
          >
            <button
              type="button"
              class="select__item-link data-source-dropdown__add"
              @click="openDataSourceModal"
            >
              <span class="select__item-name">
                <i
                  class="select__item-icon iconoir-plus"
                  aria-hidden="true"
                ></i>
                {{ $t('dataSourceDropdown.addNew') }}
              </span>
            </button>
          </li>
        </DropdownSection>
        <DropdownSection :title="$t('dataSourceDropdown.sharedDataSources')">
          <DropdownItem
            v-for="dataSource in sharedDataSources"
            :key="dataSource.id"
            :name="getDataSourceLabel(dataSource)"
            :value="dataSource.id"
            :image="getDataSourceImage(dataSource)"
          />
        </DropdownSection>
      </template>
      <template v-else>
        <DropdownItem
          v-for="dataSource in [
            ...(localDataSources || []),
            ...sharedDataSources,
          ]"
          :key="dataSource.id"
          :name="getDataSourceLabel(dataSource)"
          :value="dataSource.id"
          :image="getDataSourceImage(dataSource)"
        />
      </template>
      <template #emptyState>
        <slot name="emptyState">
          {{
            isOnSharedPage
              ? $t('dataSourceDropdown.noSharedDataSources')
              : $t('dataSourceDropdown.noDataSources')
          }}
        </slot>
      </template>
      <template #footer>
        <a class="select__footer-button" @click="openDataSourceModal">
          <i class="iconoir-plus"></i>
          {{ $t('dataSourceDropdown.addNew') }}
        </a>
      </template>
    </Dropdown>
    <DataSourceCreateEditModal
      :key="modalKey"
      ref="dataSourceCreateEditModal"
      :data-source-id="currentDataSourceId"
      @data-source-created="currentDataSourceId = $event.id"
      @updated="onDataSourceUpdated"
      @hidden="currentDataSourceId = null"
    />
  </div>
</template>

<script>
import DataSourceCreateEditModal from '@baserow/modules/builder/components/dataSource/DataSourceCreateEditModal'

export default {
  name: 'DataSourceDropdown',
  components: { DataSourceCreateEditModal },
  props: {
    modelValue: {
      type: Number,
      required: false,
      default: null,
    },
    sharedDataSources: {
      type: Array,
      required: true,
    },
    localDataSources: {
      type: Array,
      required: false,
      default: null,
    },
    small: {
      type: Boolean,
      required: false,
      default: false,
    },
  },
  emits: ['update:modelValue'],
  data() {
    return {
      modalKey: 0,
      currentDataSourceId: null,
      searchQuery: '',
    }
  },
  computed: {
    isOnSharedPage() {
      return this.localDataSources === null
    },
    /**
     * This page's data sources and the shared ones are listed in two sections
     * when there are shared ones to list, like the integrations of the
     * application and of the workspace. Adding then belongs to this page's.
     */
    hasSections() {
      return !this.isOnSharedPage && this.sharedDataSources.length > 0
    },
  },
  mounted() {
    this.$watch(
      () => this.$refs.dropdown?.localSearchQuery,
      (query) => {
        this.searchQuery = query || ''
      }
    )
  },
  methods: {
    /**
     * Responsible for taking a data source object, and returning a
     * label for our data source dropdowns to use in their items. The
     * data source name is used, along with a suffix that indicates
     * whether the data source returns a single row or multiple rows.
     * @param dataSource - The data source object to generate a label for.
     * @returns {string} - The label to use in the dropdown.
     */
    getDataSourceLabel(dataSource) {
      if (dataSource.type === null) {
        // If the data source doesn't yet have a service type,
        // we just return the data source name, for now.
        return dataSource.name
      }
      const service = this.$registry.get('service', dataSource.type)
      const suffix = service.returnsList(dataSource)
        ? this.$t('integrationsCommon.multipleRows')
        : this.$t('integrationsCommon.singleRow')
      return `${dataSource.name} (${suffix})`
    },
    /**
     * The image a data source is shown with, as in the data source list: its
     * integration's image, e.g. the PostgreSQL logo, or its own when it has no
     * integration or it's optional. It tells data sources of different
     * services apart.
     * @param dataSource - The data source object.
     * @returns {string|null} - The image, or null without one.
     */
    getDataSourceImage(dataSource) {
      if (dataSource.type === null) {
        return null
      }
      const serviceType = this.$registry.get('service', dataSource.type)
      const integrationType = serviceType.integrationType
      if (!integrationType || serviceType.integrationIsOptional) {
        return serviceType.image || null
      }
      return integrationType.image || null
    },
    async openDataSourceModal() {
      this.$refs.dropdown?.hide()
      this.currentDataSourceId = null
      this.modalKey++
      await this.$nextTick()
      this.$refs.dataSourceCreateEditModal?.show()
    },
    /**
     * When a data source is updated (i.e. the user has created the record,
     * *and* updated it), we want to check if it has a valid schema. If it does,
     * we emit the input event so that the dropdown updates to select the newly
     * created data source.
     * @param dataSource - The updated data source.
     */
    onDataSourceUpdated(dataSource) {
      const serviceType =
        dataSource.type && this.$registry.get('service', dataSource.type)
      if (serviceType?.getDataSchema(dataSource)) {
        this.modalKey++
        this.$emit('update:modelValue', dataSource.id)
      }
    },
  },
}
</script>
