import PasswordSettings from '@baserow/modules/core/components/settings/PasswordSettings'
import PasswordInput from '@baserow/modules/core/components/helpers/PasswordInput'
import { useVuelidate } from '@vuelidate/core'
import { reactive, computed } from 'vue'
import { passwordValidation } from '@baserow/modules/core/validators'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('Password Input Tests', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(() => {
    testApp.afterEach()
  })

  function mountPasswordInputWithParentState() {
    const parent = {
      data() {
        return { v$: null }
      },
      created() {
        const values = reactive({
          password: '',
        })

        const rules = computed(() => ({
          password: passwordValidation,
        }))
        this.v$ = useVuelidate(rules, values, { $lazy: true })
        this.values = values
      },
      template:
        '<div> <password-input v-model="v$.password.$model" :validation-state="v$.password"></password-input> </div>',
      components: { 'password-input': PasswordInput },
    }
    return testApp.mount(parent)
  }

  async function changePassword(wrapper, passwordValue) {
    const passwordInputComponent = wrapper.findComponent(PasswordInput)
    const passwordInputs = passwordInputComponent.findAll('input')

    passwordInputs.at(0).element.value = passwordValue
    await passwordInputs.at(0).trigger('input')
  }

  test('Correct password does not render error div', async () => {
    const password = 'thisIsAValidPassword'
    const wrapper = await mountPasswordInputWithParentState()
    await changePassword(wrapper, password)
    await wrapper.vm.v$.password.$touch()
    const inputInvalid = wrapper.vm.v$.$invalid
    expect(inputInvalid).toBeFalsy()
  })

  test('Password must be minimum of 8 characters', async () => {
    const password = 'short'
    const wrapper = await mountPasswordInputWithParentState()
    await changePassword(wrapper, password)

    await wrapper.vm.v$.password.$touch()
    const inputInvalid = wrapper.vm.v$.$invalid
    expect(inputInvalid).toBeTruthy()
  })

  test('Password cannot be empty', async () => {
    const password = ''
    const wrapper = await mountPasswordInputWithParentState()
    await changePassword(wrapper, password)

    await wrapper.vm.v$.password.$touch()
    const inputInvalid = wrapper.vm.v$.$invalid
    expect(inputInvalid).toBeTruthy()
  })

  test('Password cannot be more than 256 characters', async () => {
    const password = 't'.repeat(257)
    const wrapper = await mountPasswordInputWithParentState()
    await changePassword(wrapper, password)

    await wrapper.vm.v$.password.$touch()
    const inputInvalid = wrapper.vm.v$.$invalid
    expect(inputInvalid).toBeTruthy()
  })

  test('Password can be exactly 256 characters', async () => {
    const password = 't'.repeat(256)
    const wrapper = await mountPasswordInputWithParentState()
    await changePassword(wrapper, password)

    await wrapper.vm.v$.password.$touch()
    const inputInvalid = wrapper.vm.v$.$invalid
    expect(inputInvalid).toBeFalsy()
  })

  test('Password can be exactly 8 characters', async () => {
    const password = 't'.repeat(8)
    const wrapper = await mountPasswordInputWithParentState()
    await changePassword(wrapper, password)

    await wrapper.vm.v$.password.$touch()
    const inputInvalid = wrapper.vm.v$.$invalid
    expect(inputInvalid).toBeFalsy()
  })

  test('each password field describes only its own error until corrected', async () => {
    const wrapper = await testApp.mount(PasswordSettings)
    const [current, password, confirm] = wrapper.findAll('input')
    await current.setValue('current')
    await password.setValue('short')
    await confirm.setValue('different')
    const label = (input) =>
      wrapper.get('#' + input.attributes('aria-labelledby')).text()
    const message = (input) =>
      wrapper.get('#' + input.attributes('aria-describedby')).text()
    expect(label(password)).toBe('passwordSettings.newPasswordLabel')
    expect(label(confirm)).toBe('passwordSettings.repeatNewPasswordLabel')
    expect(current.attributes('aria-invalid')).toBeUndefined()
    expect(password.attributes('aria-invalid')).toBe('true')
    expect(message(password)).toBe('error.minLength')
    expect(confirm.attributes('aria-invalid')).toBe('true')
    expect(message(confirm)).toBe(
      'passwordSettings.repeatNewPasswordMatchError'
    )
    expect(wrapper.find('[aria-live], [role="alert"]').exists()).toBe(false)
    await password.setValue('long enough')
    expect(password.attributes('aria-invalid')).toBeUndefined()
    expect(password.attributes('aria-describedby')).toBeUndefined()
    expect(message(confirm)).toBe(
      'passwordSettings.repeatNewPasswordMatchError'
    )
    await confirm.setValue('long enough')
    expect(confirm.attributes('aria-invalid')).toBeUndefined()
    expect(confirm.attributes('aria-describedby')).toBeUndefined()
  })
})
