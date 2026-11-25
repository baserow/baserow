import { Registerable } from '@baserow/modules/core/registry'
import { getCoreGroup } from '@baserow/modules/core/serviceTypes'

export class WorkflowActionType extends Registerable {
  /** Whether the type is offered for new actions; saved actions stay registered. */
  isEnabled() {
    return true
  }

  get form() {
    return null
  }

  get label() {
    return null
  }

  get description() {
    return null
  }

  get icon() {
    return null
  }

  get iconColor() {
    return this.group.iconColor
  }

  get group() {
    return getCoreGroup(this.app)
  }

  /**
   * Whether the type is offered when adding an action, e.g. false while a
   * feature flag hides what the action needs. Existing actions are still shown.
   *
   * @returns {boolean}
   */
  isEnabled() {
    return true
  }

  /**
   * This function executes the action. This can happen in the frontend but also in the
   * backend, depending on what your action does.
   *
   * @param context {object} - Any additional information the action needs to execute
   * @returns {Promise<any> | void}
   */
  async execute(context) {
    return await Promise.resolve()
  }

  /**
   * Should return a JSON schema of the data returned by this workflow action.
   */
  getDataSchema(applicationContext, workflowAction) {
    throw new Error('Must be set on the type.')
  }

  /**
   * Allow to customize way data are accessed from workflow action
   */
  prepareValuePath(workflowAction, path) {
    return path
  }

  returnsList(workflowAction) {
    return false
  }

  /**
   * Returns a message if the workflow action configuration is invalid.
   * @param {object} workflowAction - The workflow action to validate.
   * @param {object} params An object containing application context data.
   * @returns The error message or null if everything is good
   */
  getErrorMessage(workflowAction, applicationContext) {
    const deactivatedReason =
      applicationContext?.workspace &&
      this.isDeactivatedReason({ workspace: applicationContext.workspace })
    if (deactivatedReason) {
      return deactivatedReason
    }

    return null
  }

  /**
   * Returns whether the workflow action configuration is valid or not.
   * @param {object} workflowAction - The workflow action to validate.
   * @param {object} param An object containing application context data.
   * @returns true if the workflow action is in error
   */
  isInError(workflowAction, applicationContext) {
    return Boolean(this.getErrorMessage(workflowAction, applicationContext))
  }

  isDeactivatedReason({ workspace }) {
    return null
  }

  isDeactivated({ workspace }) {
    return !!this.isDeactivatedReason({ workspace })
  }

  getDeactivatedClickModal({ workspace }) {
    return null
  }
}
