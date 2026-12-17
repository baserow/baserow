from baserow.core.formula.field import FormulaField
from baserow.core.services.models import Service

from .models import GoogleDriveTriggerService


class GoogleDocsCreateDocumentService(Service):
    title = FormulaField()


class GoogleDocsReadDocumentService(Service):
    document_id = FormulaField()


class GoogleDocsAppendTextService(Service):
    document_id = FormulaField()
    tab_id = FormulaField()
    text = FormulaField()


class GoogleDocsReplaceTextService(Service):
    document_id = FormulaField()
    tab_id = FormulaField()
    search_text = FormulaField()
    replacement = FormulaField()


class GoogleDocsCreateFromTemplateService(Service):
    template_id = FormulaField()
    title = FormulaField()
    variables = FormulaField()


class GoogleDocsDocumentCreatedTriggerService(GoogleDriveTriggerService): ...


class GoogleDocsDocumentUpdatedTriggerService(GoogleDriveTriggerService): ...
