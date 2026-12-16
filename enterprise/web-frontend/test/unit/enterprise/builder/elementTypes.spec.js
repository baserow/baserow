import EnterpriseFeaturesObject from '@baserow_enterprise/features'
import ABChart from '@baserow_enterprise/builder/components/elements/ABChart'
import GraphElement from '@baserow_enterprise/builder/components/elements/GraphElement'
import GraphElementForm from '@baserow_enterprise/builder/components/elements/GraphElementForm'
import { FileInputElementType } from '@baserow_enterprise/builder/elementTypes'

describe('Enterprise builder element types', () => {
  describe('HTML source error message', () => {
    test.each([
      ['', 'elementType.errorHtmlContentMissing'],
      [' \n\t ', 'elementType.errorHtmlContentMissing'],
      ["'<h1>Hello</h1>'", null],
      ["get('form_data.1')", null],
    ])('reports missing content for source %j', (html, expectedError) => {
      const elementType = useNuxtApp().$registry.get('element', 'html')
      expect(elementType.getErrorMessage({ html: { formula: html } }, {})).toBe(
        expectedError
      )
    })
  })

  describe('Auth form error message', () => {
    const getAuthFormErrorMessage = (
      authProviders,
      applicationContext = {}
    ) => {
      const testApp = useNuxtApp()
      const elementType = testApp.$registry.get('element', 'auth_form')
      const builder = {
        id: 1,
        pages: [{ id: 1, workflowActions: [] }],
        user_sources: [
          {
            id: 1,
            type: 'local_baserow',
            email_field_id: 1,
            name_field_id: 2,
            auth_providers: authProviders,
          },
        ],
      }

      return elementType.getErrorMessage(
        { id: 1, page_id: 1, user_source_id: 1 },
        { builder, ...applicationContext }
      )
    }

    test.each([[null], [undefined]])(
      'reports an error when its only password provider has a %s password field',
      (passwordFieldId) => {
        expect(
          getAuthFormErrorMessage([
            {
              type: 'local_baserow_password',
              password_field_id: passwordFieldId,
            },
          ])
        ).toBe('elementType.errorUserSourceHasNoLoginOption')
      }
    )

    test('accepts a configured local password provider', () => {
      expect(
        getAuthFormErrorMessage([
          {
            type: 'local_baserow_password',
            password_field_id: 3,
          },
        ])
      ).toBeNull()
    })

    test('accepts a configured password provider with a redacted field publicly', () => {
      expect(
        getAuthFormErrorMessage(
          [
            {
              type: 'local_baserow_password',
              password_field_id: undefined,
              is_configured: true,
            },
          ],
          { mode: 'public' }
        )
      ).toBeNull()
    })

    test('reports an error for an unconfigured password provider publicly', () => {
      expect(
        getAuthFormErrorMessage(
          [
            {
              type: 'local_baserow_password',
              password_field_id: undefined,
              is_configured: false,
            },
          ],
          { mode: 'public' }
        )
      ).toBe('elementType.errorUserSourceHasNoLoginOption')
    })

    test.each([
      ['SAML', { type: 'saml', metadata: '<EntityDescriptor />' }],
      [
        'OpenID Connect',
        { type: 'openid_connect', base_url: 'https://idp.example' },
      ],
    ])('accepts a configured %s provider', (_providerName, authProvider) => {
      expect(getAuthFormErrorMessage([authProvider])).toBeNull()
    })

    test('accepts a configured SAML provider alongside an invalid password provider', () => {
      expect(
        getAuthFormErrorMessage([
          {
            type: 'local_baserow_password',
            password_field_id: null,
          },
          {
            type: 'saml',
            metadata: '<EntityDescriptor />',
          },
        ])
      ).toBeNull()
    })

    test('reports an error when the user source has no providers', () => {
      expect(getAuthFormErrorMessage([])).toBe(
        'elementType.errorUserSourceHasNoLoginOption'
      )
    })

    test('uses the public configuration state when its password field is redacted', () => {
      const appAuthProviderType = useNuxtApp().$registry.get(
        'appAuthProvider',
        'local_baserow_password'
      )

      expect(
        appAuthProviderType.isConfigured({ password_field_id: null })
      ).toBe(false)
      expect(
        appAuthProviderType.isConfigured({ password_field_id: undefined })
      ).toBe(false)
      expect(appAuthProviderType.isConfigured({ password_field_id: 3 })).toBe(
        true
      )
      expect(
        appAuthProviderType.isConfigured({
          password_field_id: undefined,
          is_configured: true,
        })
      ).toBe(true)
      expect(
        appAuthProviderType.isConfigured({
          password_field_id: undefined,
          is_configured: false,
        })
      ).toBe(false)
      expect(
        appAuthProviderType.getLoginOptions({
          password_field_id: undefined,
          is_configured: true,
        })
      ).toEqual({})
      expect(
        appAuthProviderType.getLoginOptions({
          password_field_id: undefined,
          is_configured: false,
        })
      ).toBeNull()
    })
  })

  test('file input deactivation checks tolerate a missing workspace', () => {
    const testApp = useNuxtApp()
    const elementType = testApp.$registry.get('element', 'input_file')

    expect(elementType.isDeactivatedReason({ workspace: undefined })).toBeNull()
    expect(elementType.getDeactivatedClickModal({ workspace: undefined })).toBe(
      null
    )
  })

  describe('File input validation', () => {
    test('required multiple input rejects an undefined value', () => {
      const element = { required: true, multiple: true }

      expect(FileInputElementType.getError(element, undefined, {})).toBe(
        'required'
      )
    })

    test('optional multiple input accepts an undefined value', () => {
      const element = { required: false, multiple: true }

      expect(FileInputElementType.getError(element, undefined, {})).toBeNull()
    })

    test('multiple input treats a non-array value as empty', () => {
      const element = { required: true, multiple: true }

      expect(FileInputElementType.getError(element, {}, {})).toBe('required')
    })

    test.each([
      ['single', false, { size: 2 * 1024 * 1024 }],
      ['multiple', true, [{ size: 2 * 1024 * 1024 }]],
    ])('%s input validates file size', (_name, multiple, value) => {
      const element = { required: false, multiple, max_filesize: 1 }

      expect(FileInputElementType.getError(element, value, {})).toBe('fileSize')
    })
  })

  describe('File input action dispatch context', () => {
    const getElementType = () =>
      useNuxtApp().$registry.get('element', 'input_file')

    test('multiple input without form data sends an empty list', () => {
      const files = {}
      const element = { id: 1, multiple: true }

      expect(
        getElementType().beforeActionDispatchContext(element, undefined, files)
      ).toEqual([])
      expect(files).toEqual({})
    })

    test('single input without form data sends no value', () => {
      const files = {}
      const element = { id: 1, multiple: false }

      expect(
        getElementType().beforeActionDispatchContext(element, undefined, files)
      ).toBeUndefined()
      expect(files).toEqual({})
    })

    test('multiple input registers only the files that carry data', () => {
      const files = {}
      const element = { id: 1, multiple: true }
      const value = [
        { __file__: true, name: 'new.txt', data: 'blob' },
        { __file__: true, name: 'old.txt', url: 'https://example.com/old.txt' },
      ]

      const result = getElementType().beforeActionDispatchContext(
        element,
        value,
        files
      )

      expect(Object.values(files)).toEqual(['blob'])
      expect(result[0].file).toBe(Object.keys(files)[0])
      expect(result[0].data).toBeUndefined()
      expect(result[1]).toEqual({ ...value[1], data: undefined })
    })
  })

  test('graph element is an advanced paid feature', () => {
    const testApp = useNuxtApp()

    for (const licenseType of [
      testApp.$registry.get('license', 'advanced'),
      testApp.$registry.get('license', 'enterprise_without_support'),
      testApp.$registry.get('license', 'enterprise'),
    ]) {
      expect(licenseType.getFeatures()).toContain(
        EnterpriseFeaturesObject.BUILDER_GRAPH_ELEMENT
      )
    }

    expect(
      testApp.$registry.get('paidFeature', 'builder_graph_element').getPlan()
    ).toBe('Advanced')
  })

  test('HTML element is an advanced paid feature', () => {
    const testApp = useNuxtApp()

    for (const licenseType of [
      testApp.$registry.get('license', 'advanced'),
      testApp.$registry.get('license', 'enterprise_without_support'),
      testApp.$registry.get('license', 'enterprise'),
    ]) {
      expect(licenseType.getFeatures()).toContain(
        EnterpriseFeaturesObject.BUILDER_HTML_ELEMENT
      )
    }

    expect(
      testApp.$registry.get('paidFeature', 'builder_html_element').getPlan()
    ).toBe('Advanced')
  })

  test('graph element defaults use formula series', () => {
    const testApp = useNuxtApp()
    const elementType = testApp.$registry.get('element', 'graph')

    expect(elementType.getDefaultValues({}, {})).toStrictEqual({
      labels: "'label 1,label 2,label 3'",
      series: [
        {
          uid: expect.any(String),
          label: "'Series 1'",
          values: "'10,20,30'",
          color: 'primary',
          chart_type: 'BAR',
        },
      ],
    })
  })

  test('graph element form uses generic series headers', () => {
    expect(
      GraphElementForm.methods.getSeriesTitle.call(
        {
          $t(key, values) {
            return `${key} ${values.number}`
          },
        },
        1
      )
    ).toBe('graphElementForm.series 2')
  })

  test('graph element form accepts theme overrides', () => {
    const data = GraphElementForm.data()

    expect(data.allowedValues).toContain('styles')
    expect(data.values.styles).toStrictEqual({})
  })

  test('graph chart reads its visual theme from computed styles', () => {
    const chartElement = {}
    const axisColorElement = {}
    const chart = {
      $refs: { chart: chartElement, axisColor: axisColorElement },
      themeValues: ABChart.data().themeValues,
    }
    const originalGetComputedStyle = globalThis.getComputedStyle
    globalThis.getComputedStyle = vi.fn((element) =>
      element === axisColorElement
        ? { color: 'rgb(217, 219, 222)' }
        : { color: 'rgb(32, 33, 40)', fontSize: '14px' }
    )

    try {
      ABChart.methods.updateThemeColors.call(chart)
    } finally {
      globalThis.getComputedStyle = originalGetComputedStyle
    }

    expect(chart.themeValues).toStrictEqual({
      axis: 'rgb(217, 219, 222)',
      label: 'rgb(32, 33, 40)',
      fontSize: 14,
    })
  })

  test('graph chart preserves blank values as gaps while retaining zeroes', () => {
    const context = {
      element: {
        labels: ['Blank', 'Undefined', 'Empty', 'Zero', 'String zero'],
        series: [
          {
            values: [null, undefined, '', 0, '0', '2', 'invalid'],
            label: 'Series',
            color: null,
            chart_type: 'LINE',
          },
        ],
      },
      colorVariables: {},
      resolveFormula: (value) => value,
      convertChartJsType: GraphElement.methods.convertChartJsType,
      $t: (key) => key,
    }

    const chartData = GraphElement.computed.chartData.call(context)

    expect(chartData.datasets[0].data).toStrictEqual([
      null,
      null,
      null,
      0,
      0,
      2,
      null,
    ])
  })

  test('graph element form keeps series identity after delete, undo, and reorder', () => {
    const originalSeries = [
      {
        uid: 'first',
        label: "'First'",
        values: "'1'",
        color: 'primary',
        chart_type: 'BAR',
      },
      {
        uid: 'second',
        label: "'Second'",
        values: "'2'",
        color: 'warning',
        chart_type: 'LINE',
      },
      {
        uid: 'third',
        label: "'Third'",
        values: "'3'",
        color: 'error',
        chart_type: 'BAR',
      },
    ]
    const form = {
      values: {
        series: [...originalSeries],
      },
    }

    GraphElementForm.methods.removeSeries.call(form, 1)
    GraphElementForm.methods.removeSeries.call(form, 1)
    form.values.series = [...originalSeries]
    GraphElementForm.methods.orderSeries.call(form, [
      undefined,
      'third',
      'second',
      'first',
    ])

    expect(form.values.series.map(({ uid }) => uid)).toStrictEqual([
      'third',
      'second',
      'first',
    ])
    expect(form.values.series.map(({ label }) => label)).toStrictEqual([
      "'Third'",
      "'Second'",
      "'First'",
    ])
  })
})

test('the HTML element holds author code', () => {
  const elementType = useNuxtApp().$registry.get('element', 'html')

  expect(elementType.hasAuthorCode({})).toBe(true)
})

describe('Enterprise automation and workflow action types', () => {
  test('code and xls deactivation modal checks tolerate a missing workspace', () => {
    const testApp = useNuxtApp()
    const codeNodeType = testApp.$registry.get('node', 'code')
    const xlsNodeType = testApp.$registry.get('node', 'xls_file_reader')
    const codeWorkflowActionType = testApp.$registry.get(
      'workflowAction',
      'code'
    )
    const xlsWorkflowActionType = testApp.$registry.get(
      'workflowAction',
      'xls_file_reader'
    )

    for (const type of [
      codeNodeType,
      xlsNodeType,
      codeWorkflowActionType,
      xlsWorkflowActionType,
    ]) {
      expect(type.isDeactivatedReason({ workspace: undefined })).toBeNull()
      expect(type.getDeactivatedClickModal({ workspace: undefined })).toBeNull()
    }
  })
})
