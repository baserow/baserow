import { lazyComponent } from '@baserow/modules/core/utils/lazyComponent'
import {
  ElementType,
  FormElementType,
} from '@baserow/modules/builder/elementTypes'
import AuthFormElement from '@baserow_enterprise/builder/components/elements/AuthFormElement'
import FileInputElement from '@baserow_enterprise/builder/components/elements/FileInputElement'
import HTMLElementComponent from '@baserow_enterprise/builder/components/elements/HTMLElement'
import htmlElementImage from '@baserow_enterprise/assets/images/builder/element-html.svg?url'
import { uuid } from '@baserow/modules/core/utils/string'
import {
  ensureArray,
  ensureString,
} from '@baserow/modules/core/utils/validator'
import PaidFeaturesModal from '@baserow_premium/components/PaidFeaturesModal'
import {
  BuilderFileInputElementPaidFeature,
  BuilderGraphElementPaidFeature,
  BuilderHTMLElementPaidFeature,
} from '@baserow_enterprise/paidFeatures'

import { AfterLoginEvent } from '@baserow/modules/builder/eventTypes'

import elementImageAuthForm from '@baserow_enterprise/assets/images/builder/element-auth_form.svg?url'
import elementImageFileInput from '@baserow_enterprise/assets/images/builder/element-file_input.svg?url'
import ChartBarWidgetSvg from '@baserow_premium/assets/images/chart_bar.svg?url'

import EnterpriseFeaturesObject from '@baserow_enterprise/features'

// Charts are an optional public feature; simple sites should not load Chart.js.
const GraphElement = lazyComponent(
  () =>
    import('@baserow_enterprise/builder/components/elements/GraphElement.vue')
)

// Stable wrappers share one editor-only import, including on direct dialog entry.
const AuthFormElementForm = lazyComponent(() =>
  import('@baserow_enterprise/builder/components/elementEditorBundle').then(
    (bundle) => bundle.AuthFormElementForm
  )
)
const FileInputElementForm = lazyComponent(() =>
  import('@baserow_enterprise/builder/components/elementEditorBundle').then(
    (bundle) => bundle.FileInputElementForm
  )
)
const HTMLElementForm = lazyComponent(() =>
  import('@baserow_enterprise/builder/components/elementEditorBundle').then(
    (bundle) => bundle.elementTypesHTMLElementForm
  )
)
const GraphElementForm = lazyComponent(() =>
  import('@baserow_enterprise/builder/components/elementEditorBundle').then(
    (bundle) => bundle.GraphElementForm
  )
)

export class AuthFormElementType extends ElementType {
  static getType() {
    return 'auth_form'
  }

  get name() {
    return this.app.$i18n.t('elementType.authForm')
  }

  get description() {
    return this.app.$i18n.t('elementType.authFormDescription')
  }

  get iconClass() {
    return 'iconoir-log-in'
  }

  get image() {
    return elementImageAuthForm
  }

  get component() {
    return AuthFormElement
  }

  get generalFormComponent() {
    return AuthFormElementForm
  }

  getEvents(element) {
    return [new AfterLoginEvent({ app: this.app })]
  }

  getErrorMessage(element, applicationContext) {
    const { builder } = applicationContext

    if (!element.user_source_id) {
      return this.$t('elementType.errorUserSourceMissing')
    }
    const userSource = this.app.$store.getters['userSource/getUserSourceById'](
      builder,
      element.user_source_id
    )
    if (!userSource) {
      return this.$t('elementType.errorUserSourceMissing')
    }
    const userSourceType = this.app.$registry.get('userSource', userSource.type)
    const loginOptions = userSourceType.getLoginOptions(userSource)

    const hasLoginOptions = Object.keys(loginOptions).length !== 0
    const hasConfiguredProvider = userSource.auth_providers.some(
      (authProvider) => {
        const authProviderType = this.app.$registry.get(
          'appAuthProvider',
          authProvider.type
        )

        return authProviderType.isConfigured(authProvider, applicationContext)
      }
    )

    if (!hasLoginOptions || !hasConfiguredProvider) {
      return this.app.$i18n.t('elementType.errorUserSourceHasNoLoginOption')
    }

    return super.getErrorMessage(element, applicationContext)
  }
}

export class FileInputElementType extends FormElementType {
  static getType() {
    return 'input_file'
  }

  static getError(element, value, applicationContext) {
    const arrayValue = element.multiple
      ? Array.isArray(value)
        ? value
        : []
      : value
        ? [value]
        : []

    if (element.required && arrayValue.length === 0) {
      return 'required'
    }

    if (
      arrayValue.some(({ size }) => {
        return (
          typeof size === 'number' &&
          size / (1024 * 1024) >= element.max_filesize
        )
      })
    ) {
      return 'fileSize'
    }

    return null
  }

  isValid(element, value, applicationContext) {
    return (
      FileInputElementType.getError(element, value, applicationContext) === null
    )
  }

  get name() {
    return this.app.$i18n.t('elementType.fileInput')
  }

  get description() {
    return this.app.$i18n.t('elementType.fileInputDescription')
  }

  get iconClass() {
    return 'iconoir-input-field'
  }

  get image() {
    return elementImageFileInput
  }

  get component() {
    return FileInputElement
  }

  get generalFormComponent() {
    return FileInputElementForm
  }

  formDataType(element) {
    if (element.multiple) {
      return 'array'
    }
    return 'file'
  }

  getDataSchema(element) {
    const type = this.formDataType(element)
    if (type === 'file') {
      return {
        type: 'file',
      }
    } else if (type === 'array') {
      return {
        type: 'array',
        items: {
          type: 'file',
        },
      }
    }
  }

  /**
   * We extract the files from the file input element to the context.
   * @param {*} element
   * @param {*} value
   * @param {*} files
   * @returns
   */
  beforeActionDispatchContext(element, value, files) {
    // A file input that isn't rendered, e.g. hidden by its visibility rules,
    // registers no form data, so its value can be undefined here.
    const values = element.multiple ? value || [] : [value]
    const withoutFiles = values.map((v) => {
      if (v?.__file__) {
        // Only register an uploadable file when there's actual file data. An
        // unchanged, pre-existing file is referenced by its `url` and has no
        // `data`, so we must not inject a `file` placeholder for it.
        if (v.data) {
          const uid = uuid()
          // Add file to context
          files[uid] = v.data
          return { ...v, file: uid, data: undefined }
        }
        return { ...v, data: undefined }
      } else {
        return v
      }
    })

    return element.multiple ? withoutFiles : withoutFiles[0]
  }

  _getName(name, url) {
    if (!name) {
      try {
        const parsedUrl = new URL(url)
        const segments = parsedUrl.pathname.split('/').filter(Boolean) // Remove empty segments
        return segments.at(-1)
      } catch {
        return name
      }
    } else {
      return name
    }
  }

  getInitialFormDataValue(element, applicationContext) {
    try {
      const resolvedNames = this.resolveFormula(element.default_name, {
        element,
        ...applicationContext,
      })
      const resolvedUrls = this.resolveFormula(element.default_url, {
        element,
        ...applicationContext,
      })
      if (element.multiple) {
        const names = ensureArray(resolvedNames).map(ensureString)
        const urls = ensureArray(resolvedUrls).map(ensureString)
        return urls.map((url, index) => {
          return { __file__: true, name: this._getName(names[index], url), url }
        })
      } else {
        const name = ensureString(resolvedNames)
        const url = ensureString(resolvedUrls)
        if (url) {
          return { __file__: true, name: this._getName(name, url), url }
        }
      }
    } catch {
      return element.multiple ? [] : null
    }
  }

  isDeactivatedReason({ workspace }) {
    if (!workspace) {
      return null
    }
    if (
      !this.app.$hasFeature(
        EnterpriseFeaturesObject.BUILDER_FILE_INPUT,
        workspace.id
      )
    ) {
      return this.app.$i18n.t('enterprise.deactivated')
    }
    return super.isDeactivatedReason({ workspace })
  }

  getDeactivatedClickModal({ workspace }) {
    if (
      workspace &&
      !this.app.$hasFeature(
        EnterpriseFeaturesObject.BUILDER_FILE_INPUT,
        workspace.id
      )
    ) {
      return [
        PaidFeaturesModal,
        {
          'initial-selected-type': BuilderFileInputElementPaidFeature.getType(),
        },
      ]
    }
    return null
  }
}

export class GraphElementType extends ElementType {
  static getType() {
    return 'graph'
  }

  category() {
    return 'layoutElement'
  }

  get name() {
    return this.app.$i18n.t('elementType.graph')
  }

  get description() {
    return this.app.$i18n.t('elementType.graphDescription')
  }

  get iconClass() {
    return 'iconoir-graph-up'
  }

  get image() {
    return ChartBarWidgetSvg
  }

  get component() {
    return GraphElement
  }

  get generalFormComponent() {
    return GraphElementForm
  }

  getDefaultValues(page, values) {
    const superValues = super.getDefaultValues(page, values)
    return {
      ...superValues,
      labels: "'label 1,label 2,label 3'",
      series: [
        {
          uid: uuid(),
          label: "'Series 1'",
          values: "'10,20,30'",
          color: 'primary',
          chart_type: 'BAR',
        },
      ],
    }
  }

  isDeactivatedReason({ workspace }) {
    if (!workspace) {
      return null
    }
    if (
      !this.app.$hasFeature(
        EnterpriseFeaturesObject.BUILDER_GRAPH_ELEMENT,
        workspace.id
      )
    ) {
      return this.app.$i18n.t('enterprise.deactivated')
    }
    return super.isDeactivatedReason({ workspace })
  }

  getDeactivatedClickModal({ workspace }) {
    if (
      workspace &&
      !this.app.$hasFeature(
        EnterpriseFeaturesObject.BUILDER_GRAPH_ELEMENT,
        workspace.id
      )
    ) {
      return [
        PaidFeaturesModal,
        {
          'initial-selected-type': BuilderGraphElementPaidFeature.getType(),
        },
      ]
    }
    return null
  }
}

export class HTMLElementType extends ElementType {
  static getType() {
    return 'html'
  }

  get name() {
    return this.app.$i18n.t('elementType.html')
  }

  get description() {
    return this.app.$i18n.t('elementType.htmlDescription')
  }

  get iconClass() {
    return 'iconoir-code-brackets'
  }

  get image() {
    return htmlElementImage
  }

  get component() {
    return HTMLElementComponent
  }

  get generalFormComponent() {
    return HTMLElementForm
  }

  hasAuthorCode() {
    return true
  }

  getErrorMessage(element, applicationContext) {
    if (!element.html?.formula?.trim()) {
      return this.app.$i18n.t('elementType.errorHtmlContentMissing')
    }
    return super.getErrorMessage(element, applicationContext)
  }

  isDeactivatedReason({ workspace }) {
    if (!workspace) {
      return null
    }
    if (
      !this.app.$hasFeature(
        EnterpriseFeaturesObject.BUILDER_HTML_ELEMENT,
        workspace.id
      )
    ) {
      return this.app.$i18n.t('enterprise.deactivated')
    }
    return super.isDeactivatedReason({ workspace })
  }

  getDeactivatedClickModal({ workspace }) {
    if (
      workspace &&
      !this.app.$hasFeature(
        EnterpriseFeaturesObject.BUILDER_HTML_ELEMENT,
        workspace.id
      )
    ) {
      return [
        PaidFeaturesModal,
        {
          'initial-selected-type': BuilderHTMLElementPaidFeature.getType(),
        },
      ]
    }
    return null
  }
}
