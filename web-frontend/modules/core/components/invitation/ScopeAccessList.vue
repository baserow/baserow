<template>
  <div class="invite-list">
    <div v-if="items.length === 0" class="invite-list__empty">
      <div>{{ emptyTitle }}</div>
      <div>{{ emptyDescription }}</div>
    </div>
    <ul v-else class="invite-list__items invite-list__items--scrollable">
      <li v-if="roleHeading" class="invite-list__heading" aria-hidden="true">
        {{ roleHeading }}
      </li>
      <li v-for="item in items" :key="item.key" class="invite-list__item">
        <div class="invite-list__subject">
          <component
            :is="item.avatarComponent"
            v-if="item.avatarComponent"
            :subject="item.subject"
            size="large"
          />
          <Avatar
            v-else
            :initials="item.initials"
            :icon="item.initials ? '' : item.icon"
            :color="item.color"
            rounded
            size="large"
          />
          <div>
            <div class="invite-list__name">
              {{ item.name }}
              <Badge
                v-if="item.badge"
                :color="item.badgeColor"
                size="small"
                class="margin-left-1"
              >
                {{ item.badge }}
              </Badge>
            </div>
            <div
              v-if="item.subtitle"
              v-tooltip:[subtitleTooltipOptions]="item.subtitleTooltip || null"
              class="invite-list__subtitle"
              :class="{
                'invite-list__subtitle--with-tooltip': item.subtitleTooltip,
              }"
              :tabindex="item.subtitleTooltip ? 0 : null"
              :aria-label="item.subtitleTooltip || null"
            >
              {{ item.subtitle }}
            </div>
          </div>
        </div>
        <div class="invite-list__access">
          <HelpIcon
            v-if="item.helpText"
            :tooltip="item.helpText"
            :tooltip-content-classes="[
              'tooltip__content--expandable',
              'tooltip__content--expandable-plain-text',
            ]"
          />
          <ButtonIcon
            v-if="item.removeOnly"
            icon="iconoir-bin"
            :title="$t('scopeAccessList.remove')"
            :disabled="item.disabled"
            @click="$emit('role-updated', item, null)"
          />
          <ScopeRoleSelector
            v-else
            class="invite-list__role"
            :value="getRole(item)"
            :roles="item.roles || roles"
            :disabled="item.disabled"
            :allow-removing-role="item.allowRemovingRole !== false"
            :workspace="workspace"
            @delete="$emit('role-updated', item, null)"
            @input="({ uid }) => $emit('role-updated', item, uid)"
          />
        </div>
      </li>
    </ul>
  </div>
</template>

<script>
import ScopeRoleSelector from '@baserow/modules/core/components/invitation/ScopeRoleSelector'

/**
 * Direct access for existing users, teams and identities, plus pending invitations.
 * Callers provide normalized rows and own the permissions, API calls and
 * meaning of removal. Null roles emitted here request removal, not no access.
 * A row with `removeOnly`, like a member of a team, has no role and only gets
 * a remove button.
 */
export default {
  name: 'ScopeAccessList',
  components: { ScopeRoleSelector },
  props: {
    /**
     * Rows of `{ key, name, subtitle, subtitleTooltip, badge, badgeColor, avatarComponent, subject,
     * initials, icon, color,
     * roleUid, roles, disabled, allowRemovingRole, removeOnly, helpText }`,
     * prepared by the
     * caller. `helpText`, when set, explains the role next to it, and
     * `subtitleTooltip`, when set, is shown on hovering or focusing the subtitle
     * and read out as its label.
     */
    items: {
      type: Array,
      required: true,
    },
    roles: {
      type: Array,
      required: true,
    },
    emptyTitle: {
      type: String,
      required: true,
    },
    emptyDescription: {
      type: String,
      required: true,
    },
    /**
     * An optional heading shown above the roles of the rows, like "Role".
     */
    roleHeading: {
      type: String,
      required: false,
      default: null,
    },
    workspace: {
      type: Object,
      required: true,
    },
  },
  emits: ['role-updated'],
  data() {
    return {
      subtitleTooltipOptions: {
        contentClasses: [
          'tooltip__content--expandable',
          'tooltip__content--expandable-plain-text',
        ],
        showOnFocus: true,
      },
    }
  },
  methods: {
    getRole(item) {
      return (
        (item.roles || this.roles).find((role) => role.uid === item.roleUid) ||
        this.workspace._?.roles?.find((role) => role.uid === item.roleUid) || {
          uid: item.roleUid,
          name: item.roleUid,
        }
      )
    },
  },
}
</script>
