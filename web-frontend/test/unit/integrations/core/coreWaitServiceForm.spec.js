import { defineComponent } from 'vue'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'

import moment from '@baserow/modules/core/moment'
import CoreWaitServiceForm from '@baserow/modules/integrations/core/components/services/CoreWaitServiceForm'

const FormGroupStub = defineComponent({
  name: 'FormGroup',
  props: {
    label: { type: String, required: false, default: null },
    helperText: { type: String, required: false, default: null },
  },
  template: '<div><slot /></div>',
})

const InjectedFormulaInputStub = defineComponent({
  name: 'InjectedFormulaInput',
  props: {
    modelValue: {
      required: false,
      default: null,
    },
    placeholder: {
      type: String,
      required: false,
      default: '',
    },
  },
  emits: ['update:modelValue'],
  template: '<div />',
})

const RadioGroupStub = defineComponent({
  name: 'RadioGroup',
  props: {
    modelValue: {
      required: false,
      default: null,
    },
    options: {
      type: Array,
      required: false,
      default: () => [],
    },
  },
  emits: ['update:modelValue'],
  template: '<div />',
})

const TimezoneDropdownStub = defineComponent({
  name: 'TimezoneDropdown',
  props: {
    modelValue: {
      type: String,
      required: false,
      default: null,
    },
  },
  emits: ['update:modelValue'],
  template: '<div />',
})

async function mountForm({ defaultValues = {}, maxSeconds = 21600 } = {}) {
  return await mountSuspended(CoreWaitServiceForm, {
    props: { defaultValues },
    global: {
      stubs: {
        FormGroup: FormGroupStub,
        InjectedFormulaInput: InjectedFormulaInputStub,
        RadioGroup: RadioGroupStub,
        TimezoneDropdown: TimezoneDropdownStub,
      },
      mocks: {
        // Echoes the parameters so the assertions see which bound is shown.
        $t: (key, params) =>
          params ? `${key}:${JSON.stringify(params)}` : key,
        $config: { public: { automationWaitMaxSeconds: maxSeconds } },
      },
    },
  })
}

const findFormulaInput = (wrapper, placeholderKey) =>
  wrapper
    .findAllComponents({ name: 'InjectedFormulaInput' })
    .find((input) => input.props('placeholder') === placeholderKey)

const findSecondsInput = (wrapper) =>
  findFormulaInput(wrapper, 'coreWaitServiceForm.secondsPlaceholder')

const findUntilInput = (wrapper) =>
  findFormulaInput(wrapper, 'coreWaitServiceForm.untilPlaceholder')

const lastValuesChanged = (wrapper) =>
  wrapper.emitted('values-changed').at(-1)[0]

const chooseMode = async (wrapper, mode) => {
  wrapper
    .findComponent({ name: 'RadioGroup' })
    .vm.$emit('update:modelValue', mode)
  await flushPromises()
}

describe('CoreWaitServiceForm', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  test('tells the designer the longest wait the instance allows', async () => {
    const wrapper = await mountForm({ maxSeconds: 3600 })
    await flushPromises()

    expect(wrapper.find('p').text()).toBe(
      'coreWaitServiceForm.secondsDescription:{"max":3600,"duration":"coreWaitServiceForm.maxHours:{\\"count\\":1}"}'
    )
  })

  test.each([
    [1209600, 'coreWaitServiceForm.maxDays', 14],
    [21600, 'coreWaitServiceForm.maxHours', 6],
    [90, 'coreWaitServiceForm.maxSeconds', 90],
  ])(
    'states a maximum of %s seconds in the largest exact unit',
    async (maxSeconds, key, count) => {
      const wrapper = await mountForm({ maxSeconds })
      await flushPromises()

      expect(wrapper.vm.maxDuration).toBe(`${key}:${JSON.stringify({ count })}`)
    }
  )

  test('states a maximum that is not a whole number of minutes once', async () => {
    const wrapper = await mountForm({ maxSeconds: 90 })
    await flushPromises()

    expect(wrapper.find('p').text()).toBe(
      'coreWaitServiceForm.secondsDescriptionInSeconds:{"duration":"coreWaitServiceForm.maxSeconds:{\\"count\\":90}"}'
    )
  })

  test('warns below the until input that a row it cannot wait for fails the run', async () => {
    const wrapper = await mountForm({
      defaultValues: { mode: 'until', until: {}, timezone: 'UTC' },
      maxSeconds: 1209600,
    })
    await flushPromises()

    const untilGroup = wrapper
      .findAllComponents(FormGroupStub)
      .find(
        (group) => group.props('label') === 'coreWaitServiceForm.untilLabel'
      )
    expect(untilGroup.props('helperText')).toBe(
      'coreWaitServiceForm.untilFailureHint:{"duration":"coreWaitServiceForm.maxDays:{\\"count\\":14}"}'
    )
  })

  test('seeds the seconds formula from the saved service', async () => {
    const seconds = { formula: '60', mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: { id: 1, seconds, schema: {} },
    })
    await flushPromises()

    expect(
      wrapper
        .findComponent({ name: 'InjectedFormulaInput' })
        .props('modelValue')
    ).toEqual(seconds)
  })

  test('emits the service values when the seconds formula changes', async () => {
    const wrapper = await mountForm({
      defaultValues: { id: 1, seconds: {}, schema: {} },
    })
    await flushPromises()
    const seconds = { formula: '60', mode: 'simple' }

    findSecondsInput(wrapper).vm.$emit('update:modelValue', seconds)
    await flushPromises()

    expect(lastValuesChanged(wrapper)).toEqual({
      seconds,
      mode: 'duration',
      until: {},
      timezone: 'UTC',
    })
  })

  test('a node without a mode shows the seconds input only', async () => {
    const seconds = { formula: '60', mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: { id: 1, seconds, schema: {} },
    })
    await flushPromises()

    expect(findSecondsInput(wrapper).props('modelValue')).toEqual(seconds)
    expect(findUntilInput(wrapper)).toBeUndefined()
    expect(wrapper.findComponent({ name: 'TimezoneDropdown' }).exists()).toBe(
      false
    )
    expect(
      wrapper.findComponent({ name: 'RadioGroup' }).props('modelValue')
    ).toBe('duration')
  })

  test('a saved until node shows its date formula and zone', async () => {
    const until = { formula: "'2026-12-25 09:00'", mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: {
        id: 1,
        seconds: { formula: '60', mode: 'simple' },
        mode: 'until',
        until,
        timezone: 'Europe/Amsterdam',
        schema: {},
      },
    })
    await flushPromises()

    expect(findUntilInput(wrapper).props('modelValue')).toEqual(until)
    expect(
      wrapper.findComponent({ name: 'TimezoneDropdown' }).props('modelValue')
    ).toBe('Europe/Amsterdam')
    expect(findSecondsInput(wrapper)).toBeUndefined()
    expect(
      wrapper.findComponent({ name: 'RadioGroup' }).props('modelValue')
    ).toBe('until')
  })

  test('switching to until without a date formula uses the browser zone', async () => {
    vi.spyOn(moment.tz, 'guess').mockReturnValue('Asia/Tokyo')
    const seconds = { formula: '60', mode: 'simple' }
    const until = { formula: '', mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: {
        id: 1,
        seconds,
        mode: 'duration',
        until,
        timezone: 'UTC',
        schema: {},
      },
    })
    await flushPromises()

    await chooseMode(wrapper, 'until')

    expect(lastValuesChanged(wrapper)).toEqual({
      seconds,
      mode: 'until',
      until,
      timezone: 'Asia/Tokyo',
    })
  })

  test('switching to until with a date formula keeps the saved zone', async () => {
    const guess = vi.spyOn(moment.tz, 'guess').mockReturnValue('Asia/Tokyo')
    const seconds = { formula: '60', mode: 'simple' }
    const until = { formula: "'2026-12-25 09:00'", mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: {
        id: 1,
        seconds,
        mode: 'duration',
        until,
        timezone: 'Europe/Amsterdam',
        schema: {},
      },
    })
    await flushPromises()

    await chooseMode(wrapper, 'until')

    expect(lastValuesChanged(wrapper)).toEqual({
      seconds,
      mode: 'until',
      until,
      timezone: 'Europe/Amsterdam',
    })
    expect(guess).not.toHaveBeenCalled()
  })

  test('switching back to until keeps a zone the designer chose', async () => {
    const guess = vi.spyOn(moment.tz, 'guess').mockReturnValue('Asia/Tokyo')
    const until = { formula: '', mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: {
        id: 1,
        seconds: { formula: '60', mode: 'simple' },
        mode: 'duration',
        until,
        timezone: 'UTC',
        schema: {},
      },
    })
    await flushPromises()

    for (const zone of ['America/New_York', 'UTC']) {
      await chooseMode(wrapper, 'until')
      wrapper
        .findComponent({ name: 'TimezoneDropdown' })
        .vm.$emit('update:modelValue', zone)
      await flushPromises()
      await chooseMode(wrapper, 'duration')
      await chooseMode(wrapper, 'until')

      expect(lastValuesChanged(wrapper).timezone).toBe(zone)
    }
    expect(guess).toHaveBeenCalledTimes(1)
  })

  test('switching to until uses the browser zone again after the form is reset', async () => {
    const guess = vi.spyOn(moment.tz, 'guess').mockReturnValue('Asia/Tokyo')
    const seconds = { formula: '60', mode: 'simple' }
    const until = { formula: '', mode: 'simple' }
    const defaultValues = {
      id: 1,
      seconds,
      mode: 'duration',
      until,
      timezone: 'UTC',
      schema: {},
    }
    const wrapper = await mountForm({ defaultValues })
    await flushPromises()

    await chooseMode(wrapper, 'until')
    expect(lastValuesChanged(wrapper).timezone).toBe('Asia/Tokyo')

    // What the node side panel does after an undo or another user's change:
    // the form is reset to the node as it is saved.
    await wrapper.setProps({ defaultValues: { ...defaultValues } })
    await wrapper.vm.reset(true)
    await flushPromises()
    expect(lastValuesChanged(wrapper)).toEqual({
      seconds,
      mode: 'duration',
      until,
      timezone: 'UTC',
    })

    await chooseMode(wrapper, 'until')

    expect(lastValuesChanged(wrapper)).toEqual({
      seconds,
      mode: 'until',
      until,
      timezone: 'Asia/Tokyo',
    })
    expect(guess).toHaveBeenCalledTimes(2)
  })

  test('switching to until keeps a saved zone other than UTC without a date formula', async () => {
    const guess = vi.spyOn(moment.tz, 'guess').mockReturnValue('Asia/Tokyo')
    const wrapper = await mountForm({
      defaultValues: {
        id: 1,
        seconds: { formula: '60', mode: 'simple' },
        mode: 'duration',
        until: { formula: '', mode: 'simple' },
        timezone: 'Europe/Amsterdam',
        schema: {},
      },
    })
    await flushPromises()

    await chooseMode(wrapper, 'until')

    expect(lastValuesChanged(wrapper).timezone).toBe('Europe/Amsterdam')
    expect(guess).not.toHaveBeenCalled()
  })

  test('switching an until node back to duration keeps both formulas', async () => {
    const seconds = { formula: '60', mode: 'simple' }
    const until = { formula: "'2026-12-25 09:00'", mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: {
        id: 1,
        seconds,
        mode: 'until',
        until,
        timezone: 'Europe/Amsterdam',
        schema: {},
      },
    })
    await flushPromises()

    await chooseMode(wrapper, 'duration')

    expect(lastValuesChanged(wrapper)).toEqual({
      seconds,
      mode: 'duration',
      until,
      timezone: 'Europe/Amsterdam',
    })
    expect(findSecondsInput(wrapper).props('modelValue')).toEqual(seconds)
  })

  test('emits the service values when the date formula changes', async () => {
    const seconds = { formula: '60', mode: 'simple' }
    const wrapper = await mountForm({
      defaultValues: {
        id: 1,
        seconds,
        mode: 'until',
        until: { formula: "'2026-12-25 09:00'", mode: 'simple' },
        timezone: 'Europe/Amsterdam',
        schema: {},
      },
    })
    await flushPromises()
    const until = { formula: "'2026-12-31 18:00'", mode: 'simple' }

    findUntilInput(wrapper).vm.$emit('update:modelValue', until)
    await flushPromises()

    expect(lastValuesChanged(wrapper)).toEqual({
      seconds,
      mode: 'until',
      until,
      timezone: 'Europe/Amsterdam',
    })
  })
})
