<template>
  <div class="layout__col-2-scroll">
    <div class="admin-settings">
      <h1>{{ $t('settings.settingsTitle') }}</h1>
      <div class="admin-settings__group">
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <div class="admin-settings__name">
              {{ $t('settings.baserowInstanceId') }}
            </div>
            <div class="admin-settings__description">
              {{ $t('settings.instanceIdDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SkeletonBlock
              v-if="instanceIdLoading"
              width="240px"
              height="14px"
            ></SkeletonBlock>
            <template v-else>
              {{ instanceId }}
              <a
                class="licenses__instance-id-copy"
                @click.prevent="handleCopy()"
              >
                {{ $t('action.copy') }}
                <Copied ref="instanceIdCopied" />
              </a>
            </template>
          </div>
        </div>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <div class="admin-settings__name">
              {{ $t('settings.baserowVersion') }}
            </div>
            <div class="admin-settings__description">
              {{ $t('settings.baserowVersionDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            {{ baserowVersion }}
          </div>
        </div>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-verify-import-signature"
              class="admin-settings__name"
            >
              {{ $t('settings.settingsVerifyImportSignature') }}
            </label>
            <div class="admin-settings__description">
              {{ $t('settings.settingsVerifyImportSignatureDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-verify-import-signature"
              :value="settings.verify_import_signature"
              @input="updateSettings({ verify_import_signature: $event })"
              >{{ $t('settings.enabled') }}</SwitchInput
            >
          </div>
        </div>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-allow-reporting-abuse"
              class="admin-settings__name"
            >
              {{ $t('settings.settingAllowReportingAbuseName') }}
            </label>
            <div class="admin-settings__description">
              {{ $t('settings.settingAllowReportingAbuseDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-allow-reporting-abuse"
              :value="settings.allow_reporting_abuse"
              @input="updateSettings({ allow_reporting_abuse: $event })"
              >{{ $t('settings.enabled') }}</SwitchInput
            >
          </div>
        </div>
      </div>
      <div class="admin-settings__group">
        <h2 class="admin-settings__group-title">
          {{ $t('settings.userTemplates') }}
        </h2>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-allow-user-templates"
              class="admin-settings__name"
            >
              {{ $t('settings.settingAllowUserTemplatesName') }}
            </label>
            <div class="admin-settings__description">
              {{ $t('settings.settingAllowUserTemplatesDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-allow-user-templates"
              :value="settings.allow_user_templates"
              @input="setAllowUserTemplates"
              >{{ $t('settings.enabled') }}</SwitchInput
            >
          </div>
          <ConfirmModal
            ref="allowUserTemplatesOffModal"
            :title="$t('settings.settingAllowUserTemplatesOffTitle')"
            :message="$t('settings.settingAllowUserTemplatesOffMessage')"
            :confirm-label="$t('settings.settingAllowUserTemplatesOff')"
            :loading="allowUserTemplatesOffLoading"
            @confirm="turnOffUserTemplates"
          />
        </div>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-user-templates-require-approval"
              class="admin-settings__name"
            >
              {{ $t('settings.settingUserTemplatesRequireApprovalName') }}
            </label>
            <div class="admin-settings__description">
              {{
                $t('settings.settingUserTemplatesRequireApprovalDescription')
              }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-user-templates-require-approval"
              :value="settings.user_templates_require_approval"
              :disabled="!settings.allow_user_templates"
              @input="setUserTemplatesRequireApproval"
              >{{ $t('settings.enabled') }}</SwitchInput
            >
          </div>
          <ConfirmModal
            ref="approvalOffModal"
            :title="$t('settings.settingUserTemplatesRequireApprovalOffTitle')"
            :message="
              $t('settings.settingUserTemplatesRequireApprovalOffMessage')
            "
            :confirm-label="
              $t('settings.settingUserTemplatesRequireApprovalOff')
            "
            :loading="approvalOffLoading"
            @confirm="turnOffApproval"
          />
        </div>
      </div>
      <div class="admin-settings__group">
        <h2 class="admin-settings__group-title">
          {{ $t('settings.accountRestrictions') }}
        </h2>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label for="admin-allow-new-signups" class="admin-settings__name">
              {{ $t('settings.settingAllowNewAccountsName') }}
            </label>
            <div class="admin-settings__description">
              {{ $t('settings.settingAllowNewAccountsDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-allow-new-signups"
              :value="settings.allow_new_signups"
              @input="updateSettings({ allow_new_signups: $event })"
              >{{ $t('settings.enabled') }}</SwitchInput
            >
          </div>
        </div>
        <div v-if="!settings.allow_new_signups" class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-allow-signups-via-workspace-invitations"
              class="admin-settings__name"
            >
              {{
                $t('settings.settingAllowSignupsViaWorkspaceInvitationsName')
              }}
            </label>
            <div class="admin-settings__description">
              {{
                $t(
                  'settings.settingAllowSignupsViaWorkspaceInvitationOrLinkDescription'
                )
              }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-allow-signups-via-workspace-invitations"
              :value="settings.allow_signups_via_workspace_invitations"
              @input="
                updateSettings({
                  allow_signups_via_workspace_invitations: $event,
                })
              "
              >{{ $t('settings.enabled') }}</SwitchInput
            >
          </div>
        </div>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-allow-reset-password"
              class="admin-settings__name"
            >
              {{ $t('settings.settingAllowResetPasswordName') }}
            </label>
            <div class="admin-settings__description">
              {{ $t('settings.settingAllowResetPasswordDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-allow-reset-password"
              :value="settings.allow_reset_password"
              @input="updateSettings({ allow_reset_password: $event })"
            >
              {{ $t('settings.enabled') }}
            </SwitchInput>
            <div v-show="!settings.allow_reset_password" class="warning">
              {{ $t('settings.settingAllowResetPasswordWarning') }}
            </div>
          </div>
        </div>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-allow-global-workspace-creation"
              class="admin-settings__name"
            >
              {{ $t('settings.settingAllowNonStaffCreateWorkspaceOperation') }}
            </label>
            <div class="admin-settings__description">
              {{
                $t(
                  'settings.settingAllowNonStaffCreateWorkspaceOperationDescription'
                )
              }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-allow-global-workspace-creation"
              :value="settings.allow_global_workspace_creation"
              @input="
                updateSettings({ allow_global_workspace_creation: $event })
              "
              >{{ $t('settings.enabled') }}</SwitchInput
            >
            <div
              v-show="settings.allow_global_workspace_creation"
              class="warning"
            >
              {{
                $t(
                  'settings.settingAllowNonStaffCreateWorkspaceOperationWarning'
                )
              }}
            </div>
          </div>
        </div>
      </div>
      <div class="admin-settings__group">
        <h2 class="admin-settings__group-title">
          {{ $t('settings.userSettings') }}
        </h2>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <div class="admin-settings__name">
              {{ $t('settings.emailVerification') }}
            </div>
            <div class="admin-settings__description">
              {{ $t('settings.emailVerificationDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <RadioGroup
              :model-value="settings.email_verification"
              :options="emailVerificationOptions"
              @input="updateSettings({ email_verification: $event })"
            ></RadioGroup>
          </div>
        </div>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <div class="admin-settings__name">
              {{ $t('settings.settingUserDeletionGraceDelay') }}
            </div>
            <div class="admin-settings__description">
              {{ $t('settings.settingUserDeletionGraceDelayDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <FormGroup :error="v$.values.account_deletion_grace_delay.$error">
              <FormInput
                :value="v$.values.account_deletion_grace_delay.$model"
                :error="v$.values.account_deletion_grace_delay.$error"
                type="number"
                size="large"
                @input="handleAccountDeletionGraceDelayInput($event)"
              ></FormInput>

              <template #error>
                {{
                  v$.values.account_deletion_grace_delay.$errors[0]?.$message
                }}
              </template>
            </FormGroup>
          </div>
        </div>
      </div>
      <div class="admin-settings__group">
        <h2 class="admin-settings__group-title">
          {{ $t('settings.maintenance') }}
        </h2>
        <div class="admin-settings__item">
          <div class="admin-settings__label">
            <label
              for="admin-track-workspace-usage"
              class="admin-settings__name"
            >
              {{ $t('settings.settingTrackWorkspaceUsage') }}
            </label>
            <div class="admin-settings__description">
              {{ $t('settings.settingTrackWorkspaceUsageDescription') }}
            </div>
          </div>
          <div class="admin-settings__control">
            <SwitchInput
              id="admin-track-workspace-usage"
              :value="settings.track_workspace_usage"
              @input="updateSettings({ track_workspace_usage: $event })"
              >{{ $t('settings.enabled') }}</SwitchInput
            >
          </div>
        </div>
      </div>
      <component
        :is="component"
        v-for="(component, index) in additionalSettingsComponents"
        :key="index"
      ></component>
    </div>
  </div>
</template>
<script setup>
import {
  ref,
  reactive,
  computed,
  watch,
  getCurrentInstance,
  onMounted,
} from 'vue'
import { useNuxtApp, useHead } from '#app'
import { usePageAsyncData } from '@baserow/modules/core/composables/usePageAsyncData'
import { useStore } from 'vuex'
import { useVuelidate } from '@vuelidate/core'
import { required, integer, between, helpers } from '@vuelidate/validators'

import { notifyIf } from '@baserow/modules/core/utils/error'
import SettingsService from '@baserow/modules/core/services/settings'
import ConfirmModal from '@baserow/modules/core/components/modals/ConfirmModal'
import { copyToClipboard } from '@baserow/modules/database/utils/clipboard'
import { EMAIL_VERIFICATION_OPTIONS } from '@baserow/modules/core/enums'

definePageMeta({
  layout: 'app',
  middleware: 'staff',
})

const { $registry, $client, $baserowVersion, $i18n } = useNuxtApp()
const { t: $t } = useI18n()
const store = useStore()

useHead({ title: $i18n.t('settings.settingsTitle') })

const instanceIdCopied = ref(null)
const allowUserTemplatesOffModal = ref(null)
const allowUserTemplatesOffLoading = ref(false)
const approvalOffModal = ref(null)
const approvalOffLoading = ref(false)

const values = reactive({
  account_deletion_grace_delay: null,
})

const settings = computed(() => store.getters['settings/get'])

const emailVerificationOptions = computed(() => [
  {
    label: $t('settings.emailVerificationNoVerification'),
    value: EMAIL_VERIFICATION_OPTIONS.NO_VERIFICATION,
  },
  {
    label: $t('settings.emailVerificationRecommended'),
    value: EMAIL_VERIFICATION_OPTIONS.RECOMMENDED,
  },
  {
    label: $t('settings.emailVerificationEnforced'),
    value: EMAIL_VERIFICATION_OPTIONS.ENFORCED,
  },
])

const rules = computed(() => {
  return {
    values: {
      account_deletion_grace_delay: {
        required: helpers.withMessage($t('error.requiredField'), required),
        between: helpers.withMessage(
          $t('settings.invalidAccountDeletionGraceDelay'),
          between(0, 32000)
        ),
        integer: helpers.withMessage(
          $t('settings.invalidAccountDeletionGraceDelay'),
          integer
        ),
      },
    },
  }
})

const v$ = useVuelidate(rules, { values }, { $lazy: true })

// The instance id is the only thing on this page that has to be fetched.
const { data: instanceData, loading: instanceIdLoading } =
  await usePageAsyncData('instance-id', async () => {
    const { data } = await SettingsService($client).getInstanceID()
    return data
  })

const instanceId = computed(() => instanceData.value?.instance_id ?? '')

const additionalSettingsComponents = computed(() => {
  return Object.values($registry.getAll('plugin'))
    .reduce(
      (components, plugin) =>
        components.concat(plugin.getSettingsPageComponents()),
      []
    )
    .filter((component) => component !== null)
})

const baserowVersion = computed(() => $baserowVersion)

function handleCopy() {
  copyToClipboard(instanceId.value)
  instanceIdCopied.value?.show()
}

async function updateSettings(payload) {
  v$.value.$touch()
  if (v$.value.$invalid) return false
  try {
    await store.dispatch('settings/update', payload)
    return true
  } catch (error) {
    notifyIf(error, 'settings')
    return false
  }
}

function setAllowUserTemplates(value) {
  if (value) {
    updateSettings({ allow_user_templates: true })
  } else {
    allowUserTemplatesOffModal.value.show()
  }
}

async function turnOffUserTemplates() {
  allowUserTemplatesOffLoading.value = true
  const saved = await updateSettings({ allow_user_templates: false })
  allowUserTemplatesOffLoading.value = false
  if (saved) {
    allowUserTemplatesOffModal.value.hide()
  }
}

function setUserTemplatesRequireApproval(value) {
  if (value) {
    updateSettings({ user_templates_require_approval: true })
  } else {
    approvalOffModal.value.show()
  }
}

async function turnOffApproval() {
  approvalOffLoading.value = true
  const saved = await updateSettings({ user_templates_require_approval: false })
  approvalOffLoading.value = false
  if (saved) {
    approvalOffModal.value.hide()
  }
}

function updateAccountDeletionGraceDelay() {
  const existing = settings.value.account_deletion_grace_delay
  const parsed = parseInt(v$.value.values.account_deletion_grace_delay.$model)
  if (
    !v$.value.values.account_deletion_grace_delay.$error &&
    existing !== parsed
  ) {
    updateSettings({ account_deletion_grace_delay: parsed })
  }
}

function handleAccountDeletionGraceDelayInput(event) {
  v$.value.values.account_deletion_grace_delay.$model = event
  updateAccountDeletionGraceDelay()
}

watch(
  () => settings.value.account_deletion_grace_delay,
  (val) => {
    v$.value.values.account_deletion_grace_delay.$model = val
  }
)

onMounted(() => {
  v$.value.values.account_deletion_grace_delay.$model =
    settings.value.account_deletion_grace_delay
})
</script>
