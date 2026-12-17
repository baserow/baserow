"""Registry base for types that also run outside Django."""


class Instance(object):
    """
    This abstract class represents a custom instance that can be added to the registry.
    It must be extended so properties and methods can be added.
    """

    type: str
    """A unique string that identifies the instance."""

    compat_type: str = ""
    """ If this instance has been renamed, and we want to support
        compatibility of the original `type`, implement it with `compat_type`. """

    def __init__(self):
        if not self.type:
            from django.core.exceptions import ImproperlyConfigured

            raise ImproperlyConfigured("The type of an instance must be set.")

    def after_register(self):
        """
        Hook that is called after an instance is registered in a registry.
        """

    def before_unregister(self):
        """
        Hook that is called before an instance is unregistered from a registry.
        """
