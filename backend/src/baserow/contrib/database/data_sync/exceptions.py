class PropertyNotFound(Exception):
    """Raised when the property is not found in the data sync."""

    def __init__(self, property, *args, **kwargs):
        self.property = property
        super().__init__(*args, **kwargs)


class UniquePrimaryPropertyNotFound(Exception):
    """
    Raised when the data sync didn't return a property with `unique_primary=True`. At
    least one is required.
    """


class SyncError(Exception):
    """
    This exception can be raised when something goes wrong during the data sync,
    and it doesn't have to fail hard. The provided error will be stored in the
    database, exposed via the API, and readable to the user. It should always be in
    English.
    """


class UnreadableDataSyncSecret(SyncError):
    """
    Raised when a stored secret of the data sync can't be decrypted. It works again
    once the encryption key is back, so it doesn't count as a failure of the sync.
    """


class UnconfirmedWriteError(SyncError):
    """
    Raised when a write was sent to the data sync source, but the source never
    confirmed it, so it may or may not have been applied.
    """


class DataSyncDoesNotExist(Exception):
    """
    Raised when the data sync does not exist.
    """


class SyncDataSyncTableAlreadyRunning(Exception):
    """
    Raised when the table is sync is initiated, but it's already running. Only one sync
    can be running concurrently.
    """


class TwoWayDataSyncNotSupported(Exception):
    """
    Raised when two-way sync is being enabled for a data sync type that doesn't support
    it.
    """


class DataSyncCredentialRequired(Exception):
    """
    Raised when an update changes the connection target or syncs more properties
    without re-supplying the credential.
    """
