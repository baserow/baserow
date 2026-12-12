import { mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { describe, expect, test, vi } from 'vitest'
import UsagePermissionsForm from '@baserow/modules/core/components/settings/UsagePermissionsForm'
import { UsagePermissionsIdentitySettingsType } from '@baserow/modules/core/identitySettingsTypes'
import { Registry } from '@baserow/modules/core/registry'
import { UserSubjectType } from '@baserow/modules/core/subjectTypes'
import { TeamSubjectType } from '@baserow_enterprise/subjectTypes'

const member = {
  subject_type: 'auth.User',
  subject_id: 12,
  subject_name: 'Ada',
}
const team = {
  subject_type: 'baserow_enterprise.Team',
  subject_id: 12,
  subject_name: 'Builders',
}

async function mountForm(
  policy = null,
  responses = [{ count: 2, results: [member, team] }]
) {
  const client = { get: vi.fn() }
  for (const data of responses) client.get.mockResolvedValueOnce({ data })
  const registry = new Registry()
  registry.registerNamespace('subject')
  const context = { app: { $i18n: { t: (key) => key } } }
  registry.register('subject', new UserSubjectType(context))
  registry.register('subject', new TeamSubjectType(context))
  const wrapper = await mountSuspended(UsagePermissionsForm, {
    props: {
      workspace: { id: 3 },
      modelValue: { name: 'Integration', usage_permissions: policy },
    },
    global: {
      mocks: { $client: client, $registry: registry },
      stubs: { FormGroup: { template: '<div><slot /></div>' } },
    },
  })
  await flushPromises()
  return { wrapper, client }
}

async function acceptChange(wrapper) {
  const value = wrapper.emitted('update:modelValue').at(-1)[0]
  await wrapper.setProps({ modelValue: value })
  return value.usage_permissions
}

function chips(wrapper) {
  return wrapper
    .findAll('.invite-input__chip .invite-input__chip-label')
    .map((chip) => chip.text())
}
function row(wrapper, name) {
  return wrapper
    .findAll('.invite-input__item')
    .find((item) => item.find('.invite-input__item-title').text() === name)
}

describe('UsagePermissionsForm', () => {
  test('reuses the invitation picker with registry avatars, type tabs and no invitation action', async () => {
    const { wrapper } = await mountForm()
    expect(chips(wrapper)).toEqual(['usagePermissions.everyone'])
    expect(wrapper.find('.invite-input__field').text()).toContain(
      'usagePermissions.everyone'
    )
    await wrapper.find('.invite-input__input').trigger('focus')
    expect(
      wrapper.findAll('.invite-input__tab').map((tab) => tab.text())
    ).toEqual(['inviteInput.tabAll', 'subjectType.users', 'subjectType.teams'])
    expect(row(wrapper, 'Ada').find('.avatar--rounded').exists()).toBe(true)
    expect(row(wrapper, 'Builders').find('.baserow-icon-team').exists()).toBe(
      true
    )
    expect(wrapper.find('.invite-input__row > button').exists()).toBe(false)
    wrapper.unmount()
  })

  test('replaces Everyone with typed subject grants and keeps tags after closing', async () => {
    const { wrapper } = await mountForm()
    await wrapper.find('.invite-input__input').trigger('focus')
    await row(wrapper, 'Ada').trigger('click')
    expect(await acceptChange(wrapper)).toEqual([member])
    await row(wrapper, 'Builders').trigger('click')
    expect(await acceptChange(wrapper)).toEqual([member, team])
    wrapper.findComponent({ name: 'InviteInput' }).vm.close()
    await flushPromises()
    expect(chips(wrapper)).toEqual(['Ada', 'Builders'])
    expect(
      wrapper
        .findAll('.invite-input__chip')[1]
        .find('.baserow-icon-team')
        .exists()
    ).toBe(true)
    await wrapper.findAll('.invite-input__chip-remove')[0].trigger('click')
    expect(await acceptChange(wrapper)).toEqual([team])
    wrapper.unmount()
  })

  test('removing the last grant restores the Everyone tag', async () => {
    const { wrapper } = await mountForm([member])
    await wrapper.find('.invite-input__chip-remove').trigger('click')
    expect(await acceptChange(wrapper)).toBeNull()
    expect(chips(wrapper)).toEqual(['usagePermissions.everyone'])
    await wrapper.find('.invite-input__input').trigger('focus')
    await row(wrapper, 'usagePermissions.everyone').trigger('click')
    expect(await acceptChange(wrapper)).toBeNull()
    wrapper.unmount()
  })

  test('renders an empty saved policy as an Everyone tag', async () => {
    const { wrapper } = await mountForm([])
    expect(chips(wrapper)).toEqual(['usagePermissions.everyone'])
    expect(wrapper.find('.invite-input__chip-remove').exists()).toBe(false)
    wrapper.unmount()
  })

  test('loads more subject pages and searches without losing selected tags or allowing email invitations', async () => {
    const { wrapper, client } = await mountForm(
      [member],
      [
        { count: 2, results: [member] },
        { count: 2, results: [team] },
        { count: 1, results: [team] },
        { count: 0, results: [] },
      ]
    )
    await wrapper.find('.invite-input__input').trigger('focus')
    const loadMore = wrapper
      .findAll('button')
      .find((button) => button.text() === 'usagePermissions.loadMore')
    await loadMore.trigger('click')
    await flushPromises()
    expect(client.get).toHaveBeenLastCalledWith(
      '/workspaces/3/usage-permissions-subjects/',
      { params: { page: 2, search: '', size: 50 } }
    )
    await wrapper.find('.invite-input__input').setValue('Build')
    await vi.waitFor(() =>
      expect(client.get).toHaveBeenLastCalledWith(
        '/workspaces/3/usage-permissions-subjects/',
        { params: { page: 1, search: 'Build', size: 50 } }
      )
    )
    await flushPromises()
    expect(chips(wrapper)).toEqual(['Ada'])
    expect(row(wrapper, 'Builders').exists()).toBe(true)
    await wrapper.find('.invite-input__input').setValue('outside@example.com')
    await wrapper
      .find('.invite-input__input')
      .trigger('keydown', { key: 'Enter' })
    expect(chips(wrapper)).toEqual(['Ada'])
    expect(
      wrapper.findComponent({ name: 'InviteInput' }).vm.emailOptions
    ).toEqual([])
    wrapper.unmount()
  })

  test('ignores a previous search response arriving after the current one', async () => {
    const { wrapper, client } = await mountForm([])
    let resolveOld
    client.get.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveOld = resolve
        })
    )
    client.get.mockResolvedValueOnce({ data: { count: 1, results: [team] } })
    await wrapper.find('.invite-input__input').trigger('focus')
    await wrapper.find('.invite-input__input').setValue('Ada')
    await vi.waitFor(() => expect(client.get).toHaveBeenCalledTimes(2))
    await wrapper.find('.invite-input__input').setValue('Build')
    await vi.waitFor(() => expect(client.get).toHaveBeenCalledTimes(3))
    await flushPromises()
    resolveOld({ data: { count: 1, results: [member] } })
    await flushPromises()
    expect(row(wrapper, 'Builders').exists()).toBe(true)
    wrapper.unmount()
  })

  test('keeps server matches by email visible without creating an invitation', async () => {
    const { wrapper, client } = await mountForm(
      [],
      [
        { count: 2, results: [member, team] },
        { count: 1, results: [member] },
      ]
    )
    await wrapper.find('.invite-input__input').trigger('focus')
    await wrapper.find('.invite-input__input').setValue('ada@example.com')
    await vi.waitFor(() => expect(client.get).toHaveBeenCalledTimes(2))
    await flushPromises()
    expect(row(wrapper, 'Ada').exists()).toBe(true)
    await row(wrapper, 'Ada').trigger('click')
    expect(await acceptChange(wrapper)).toEqual([member])
    wrapper.unmount()
  })

  test('keeps Everyone selected after backspace or unchecking its global choice', async () => {
    const { wrapper } = await mountForm(null, [
      { count: 2, results: [member, team] },
      { count: 1, results: [member] },
    ])
    const input = wrapper.find('.invite-input__input')
    await input.trigger('focus')
    await input.trigger('keydown', { key: 'Backspace' })
    expect(wrapper.find('.invite-input__field').text()).toContain(
      'usagePermissions.everyone'
    )
    expect(chips(wrapper)).toEqual(['usagePermissions.everyone'])
    await input.setValue('Ada')
    expect(row(wrapper, 'usagePermissions.everyone').classes()).toContain(
      'invite-input__item--exclusive'
    )
    expect(row(wrapper, 'usagePermissions.everyone').text()).toContain(
      'usagePermissions.everyoneDescription'
    )
    await row(wrapper, 'usagePermissions.everyone')
      .find('input[type="checkbox"]')
      .setValue(false)
    expect(await acceptChange(wrapper)).toBeNull()
    expect(chips(wrapper)).toEqual(['usagePermissions.everyone'])
    wrapper.unmount()
  })

  test('identity settings preserve the everyone default and submit the policy', () => {
    const setting = new UsagePermissionsIdentitySettingsType({
      app: { $featureFlagIsEnabled: () => true },
    })
    expect(setting.getInitialValues(null)).toEqual({ usage_permissions: null })
    expect(
      setting.getSubmitValues({ name: 'Identity', usage_permissions: [member] })
    ).toEqual({ usage_permissions: [member] })
  })
})
