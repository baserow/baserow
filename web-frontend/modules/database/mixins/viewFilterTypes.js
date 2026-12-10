import { mapGetters } from 'vuex'

export default {
  inject: { availableViewFilterTypes: { default: null } },
  computed: {
    ...mapGetters({
      isPublic: 'page/view/public/getIsPublic',
    }),
    filterTypes() {
      const filterTypes =
        this.availableViewFilterTypes ?? this.$registry.getAll('viewFilter')
      const allowedTypes = Object.keys(filterTypes)
        .filter(
          (key) => !this.isPublic || filterTypes[key].isAllowedInPublicViews()
        )
        .reduce((obj, key) => {
          return {
            ...obj,
            [key]: filterTypes[key],
          }
        }, {})
      return allowedTypes
    },
  },
}
