<template>
  <div>
    <ApplicationUntrustedContentAlert
      :content-owner="builder"
      :compact="false"
      :can-trust="
        $hasPermission('application.update', builder, builder.workspace.id)
      "
      :trust-content="trustContent"
      :message="$t('builderUntrustedContent.warning')"
    />
    <CustomCodeSettingForm
      ref="settingsForm"
      :default-values="initialSettings"
      @values-changed="onValuesChanged"
    >
      <template #head-html>
        <FormGroup class="margin-bottom-2" :error="htmlState.error" small-label>
          <template #label>
            {{ $t('customCodeSettingForm.customHtml') }}
          </template>
          <CodeEditor
            :model-value="htmlState.draft ?? builder.head_html"
            language="html"
            :placeholder="$t('customCodeSettingForm.customHtmlPlaceholder')"
            :modal-title="$t('customCodeSettingForm.customHtml')"
            :error-message="htmlErrorMessage"
            @update:model-value="onHtmlChanged"
            @blur="autosaveHtml.flush()"
          />
          <template v-if="headHtmlHiddenInPreview" #helper>
            {{ $t('customCodeSettingForm.customHtmlNotInPreview') }}
          </template>
          <template #error>
            <span role="alert">{{ htmlErrorMessage }}</span>
          </template>
        </FormGroup>
      </template>
    </CustomCodeSettingForm>
  </div>
</template>

<script>
import { reactive } from 'vue'
import _ from 'lodash'
import ApplicationUntrustedContentAlert from '@baserow/modules/core/components/application/ApplicationUntrustedContentAlert'
import CodeEditor from '@baserow/modules/core/components/CodeEditor.vue'
import { clone, isSubObject } from '@baserow/modules/core/utils/object'
import CustomCodeSettingForm from '@baserow_enterprise/components/builder/CustomCodeSettingForm.vue'

const htmlDrafts = new WeakMap()
const pendingSettings = new WeakMap()
const AUTOSAVE_DELAY = 500

export default {
  name: 'CustomCodeSetting',
  components: {
    CustomCodeSettingForm,
    ApplicationUntrustedContentAlert,
    CodeEditor,
  },
  provide() {
    return {
      builder: this.builder,
      mode: null,
    }
  },
  props: {
    builder: {
      type: Object,
      required: true,
    },
  },
  data() {
    // Keep unsaved HTML when the settings modal closes.
    let htmlState = htmlDrafts.get(this.builder)
    if (!htmlState) {
      htmlState = reactive({
        draft: null,
        error: false,
        pending: Promise.resolve(),
      })
      htmlDrafts.set(this.builder, htmlState)
    }
    // The form copies its defaults on mount. A quick reopen can happen
    // before the previous save has updated the builder in the store.
    const initialSettings =
      pendingSettings.get(this.builder)?.values ?? this.builder
    return { htmlState, initialSettings }
  },
  computed: {
    headHtmlHiddenInPreview() {
      return this.$previewRestrictsAuthorCode()
    },
    htmlErrorMessage() {
      return this.htmlState.error
        ? this.$t('customCodeSettingForm.customHtmlSaveError')
        : ''
    },
  },
  created() {
    this.autosaveSettings = _.debounce(this.updateApplication, AUTOSAVE_DELAY)
    this.autosaveHtml = _.debounce(this.saveHtml, AUTOSAVE_DELAY)
  },
  beforeUnmount() {
    this.autosaveSettings.flush()
    this.autosaveHtml.flush()
  },
  methods: {
    trustContent() {
      return this.$store.dispatch('application/update', {
        application: this.builder,
        values: { untrusted_content: false },
      })
    },
    async updateApplication(values) {
      const form = this.$refs.settingsForm
      const builder = this.builder
      const previous = pendingSettings.get(builder)
      if (
        !form?.isFormValid(true) ||
        isSubObject(previous?.values ?? builder, values)
      ) {
        return
      }

      // CSS and JavaScript are saved together, including edits made while
      // the previous request is still in flight.
      const saved = this.saveSettings(form, values, previous?.saved)
      pendingSettings.set(builder, { values, saved })
      await saved
      if (pendingSettings.get(builder)?.saved === saved) {
        pendingSettings.delete(builder)
      }
    },
    async saveSettings(form, values, previous) {
      const builder = this.builder
      if (previous) await previous
      try {
        await this.$store.dispatch('application/update', {
          application: builder,
          values,
        })
      } catch {
        const title = this.$t('generalSettings.cantUpdateApplicationTitle')
        const message = this.$t(
          'generalSettings.cantUpdateApplicationDescription'
        )
        this.$store.dispatch('toast/error', { title, message })
        if (
          this.$refs.settingsForm === form &&
          isSubObject(form.values, values)
        ) {
          form.reset()
        }
      }
    },
    onValuesChanged(values) {
      this.autosaveSettings(clone(values))
    },
    onHtmlChanged(html) {
      this.htmlState.draft = html
      this.htmlState.error = false
      this.autosaveHtml(html)
    },
    saveHtml(html) {
      const state = this.htmlState
      const builder = this.builder
      state.pending = state.pending.then(async () => {
        if (state.draft !== html) return
        try {
          if (builder.head_html !== html) {
            await this.$store.dispatch('application/update', {
              application: builder,
              values: { head_html: html },
            })
          }
          if (state.draft === html) {
            state.error = builder.head_html !== html
            if (!state.error) {
              state.draft = null
            }
          }
        } catch (error) {
          if (state.draft === html) state.error = true
          error.handler?.handled?.()
        }
      })
      return state.pending
    },
  },
}
</script>
