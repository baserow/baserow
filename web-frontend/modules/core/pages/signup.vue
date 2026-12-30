<template>
  <div class="auth__wrapper">
    <EmailNotVerified v-if="displayEmailNotVerified" :email="emailToVerify">
    </EmailNotVerified>
    <template v-if="!displayEmailNotVerified">
      <div class="auth__logo">
        <nuxt-link :to="{ name: 'index' }">
          <Logo />
        </nuxt-link>
      </div>

      <h1 class="auth__head-title">{{ $t('signup.headTitle') }}</h1>
      <div class="auth__head">
        <span class="auth__head-text">
          {{ $t('signup.loginText') }}
          <nuxt-link :to="loginRoute">
            {{ $t('action.login') }}
          </nuxt-link></span
        >
        <LangPicker />
      </div>
      <template v-if="shouldShowAdminSignupPage">
        <Alert>
          <template #title>{{ $t('signup.requireFirstUser') }}</template>
          <p>{{ $t('signup.requireFirstUserMessage') }}</p></Alert
        >
      </template>
      <template v-if="!isSignupEnabled">
        <Alert type="error">
          <template #title>{{ $t('signup.disabled') }}</template>
          <p>{{ $t('signup.disabledMessage') }}</p></Alert
        >
        <Button tag="nuxt-link" :to="loginRoute" full-width>
          {{ $t('action.backToLogin') }}</Button
        >
      </template>
      <template v-else>
        <template v-if="loginButtons.length">
          <LoginButtons
            :invitation="invitation"
            :original="invitationLinkPath"
            :hide-if-no-buttons="true"
          />

          <div class="auth__separator">
            {{ $t('common.or') }}
          </div>
        </template>

        <PasswordRegister
          v-if="passwordLoginEnabled"
          :invitation="invitation"
          :invitation-link="invitationLink"
          :invitation-link-token="invitationLinkToken"
          @success="next"
        >
        </PasswordRegister>

        <LoginActions
          v-if="!shouldShowAdminSignupPage"
          :invitation="invitation"
          :original="invitationLinkPath"
        ></LoginActions>
      </template>
    </template>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useStore } from 'vuex'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import PasswordRegister from '@baserow/modules/core/components/auth/PasswordRegister'
import LangPicker from '@baserow/modules/core/components/LangPicker'
import LoginButtons from '@baserow/modules/core/components/auth/LoginButtons'
import LoginActions from '@baserow/modules/core/components/auth/LoginActions'
import EmailNotVerified from '@baserow/modules/core/components/auth/EmailNotVerified.vue'
import WorkspaceService from '@baserow/modules/core/services/workspace'
import {
  getInvitationLinkToken,
  unsetInvitationLinkToken,
} from '@baserow/modules/core/utils/invitationLink'
import { EMAIL_VERIFICATION_OPTIONS } from '@baserow/modules/core/enums'
import { isRelativeUrl } from '@baserow/modules/core/utils/url'

definePageMeta({
  layout: 'login',
  middleware: ['settings'],
})

const store = useStore()
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const config = useRuntimeConfig()
const nuxtApp = useNuxtApp()
const { $client } = nuxtApp

// Reactive data
const displayEmailNotVerified = ref(false)
const emailToVerify = ref(null)

// Fetch invitation data based on token
const invitationToken = route.query.workspaceInvitationToken
const { data: invitation } = await useAsyncData(
  `signup-invitation-${invitationToken || 'none'}`,
  async () => {
    // Redirect if already authenticated
    if (store.getters['auth/isAuthenticated']) {
      await navigateTo({ name: 'all-workspaces' })
      return null
    }

    // Fetch login options
    await store.dispatch('authProvider/fetchLoginOptions')

    // Fetch workspace invitation if token exists
    if (invitationToken) {
      try {
        const { data } =
          await WorkspaceService($client).fetchInvitationByToken(
            invitationToken
          )
        return data
      } catch {
        return null
      }
    }

    return null
  }
)

// Fetch the invitation link the visitor came from, if any.
const invitationLinkSlug = route.query.invitationLinkSlug
// A password protected link was unlocked on its own page, which remembered the
// token for the signup.
const invitationLinkToken = invitationLinkSlug
  ? await getInvitationLinkToken(nuxtApp, invitationLinkSlug)
  : null
const { data: invitationLink } = await useAsyncData(
  `signup-invitation-link-${invitationLinkSlug || 'none'}`,
  async () => {
    if (!invitationLinkSlug || store.getters['auth/isAuthenticated']) {
      return null
    }

    try {
      const { data } = await WorkspaceService(
        $client
      ).fetchInvitationLinkBySlug(invitationLinkSlug, invitationLinkToken)
      return data
    } catch {
      return null
    }
  }
)

// Computed properties
const settings = computed(() => store.getters['settings/get'])
// Someone who already has an account comes back to the link after logging in,
// also through single sign-on, which signs new people up through the link.
const invitationLinkPath = computed(() =>
  invitationLink.value
    ? router.resolve({
        name: 'invitation-link',
        params: { slug: invitationLink.value.slug },
      }).href
    : null
)
const loginRoute = computed(() => {
  const original = invitationLinkPath.value ?? route.query.original
  return original ? { name: 'login', query: { original } } : { name: 'login' }
})
const loginActions = computed(
  () => store.getters['authProvider/getAllLoginActions']
)
const loginButtons = computed(
  () => store.getters['authProvider/getAllLoginButtons']
)
const passwordLoginEnabled = computed(
  () => store.getters['authProvider/getPasswordLoginEnabled']
)

const isSignupEnabled = computed(() => {
  return (
    settings.value.allow_new_signups ||
    (settings.value.allow_signups_via_workspace_invitations &&
      (invitation.value?.id || invitationLink.value?.slug))
  )
})

const shouldShowAdminSignupPage = computed(() => {
  return settings.value.show_admin_signup_page
})

// Methods
const next = (params) => {
  if (params?.email) {
    emailToVerify.value = params.email
  }

  // The new account joined through the link, so its token did its job.
  if (invitationLink.value) {
    unsetInvitationLinkToken(nuxtApp, invitationLink.value.slug)
  }

  if (
    emailToVerify.value &&
    settings.value.email_verification === EMAIL_VERIFICATION_OPTIONS.ENFORCED &&
    !route.query.workspaceInvitationToken
  ) {
    displayEmailNotVerified.value = true
  } else {
    const original = route.query.original
    const workspaceId =
      invitation.value?.workspace_id ?? invitationLink.value?.workspace_id
    let to = { name: 'all-workspaces' }
    if (typeof original === 'string' && original && isRelativeUrl(original)) {
      to = original
    } else if (workspaceId) {
      to = { name: 'workspace', params: { workspaceId } }
    }
    router.push(to).then(() => {
      store.dispatch('settings/hideAdminSignupPage')
    })
  }
}

// Head metadata
useHead({
  title: () => t('signup.headTitle'),
  link: [
    {
      rel: 'canonical',
      href:
        config.public.publicWebFrontendUrl +
        router.resolve({ name: 'signup' }).href,
    },
  ],
})
</script>
